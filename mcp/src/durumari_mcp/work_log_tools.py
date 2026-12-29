"""Explicit, bounded work-log operations; never infer identity or scan transcripts."""

import hashlib
import json
import re
from collections.abc import Callable
from typing import Annotated, Any, Literal
from uuid import uuid4

from mcp.types import CallToolResult
from pydantic import AliasChoices, BaseModel, ConfigDict, Field, WithJsonSchema

from durumari_mcp import work_record
from durumari_mcp.capture import contains_sensitive
from durumari_mcp.credentials import AdapterError
from durumari_mcp.project_gateway import ContextFailure

Key = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_.:-]+$")]
Ref = Annotated[str, Field(min_length=1, max_length=128)]
READS = {"list", "read", "revision", "operation"}
WRITES = {"create", "update", "save", "import"}


# As the server takes them (Live 2026-12: filters.query was refused).
class ListFilters(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    q: str | None = Field(
        default=None,
        max_length=200,
        validation_alias=AliasChoices("q", "query"),
        description="Text to find in titles and summaries.",
    )
    status: Literal["unknown", "in_progress", "waiting", "complete", "stopped"] | None = None
    assignee_id: str | None = Field(default=None, max_length=36)
    last_saved_by: str | None = Field(default=None, max_length=36)
    agent: str | None = Field(default=None, max_length=100)
    updated_days: int | None = Field(default=None, ge=1, le=365, strict=True)
    impact: Literal["open"] | None = Field(
        default=None, description="'open': only records whose basis changed and await review."
    )
    after: str | None = Field(default=None, max_length=64, description="Cursor from next_after.")
    limit: int | None = Field(default=None, ge=1, le=100, strict=True)
    inventory: bool | None = Field(
        default=None, strict=True, description="Legacy work-log Contexts to import; no filters."
    )
MIGRATION_FIELDS = {
    "title",
    "summary",
    "status",
    "completed",
    "remaining",
    "next_action",
    "constraints",
    "waiting_reason",
    "assignee_id",
    "agent",
    "session_ref",
    "evidence",
}


REVIEW_REASONS = frozenset(
    {
        "source_not_current",
        "untagged_title_candidate",
        "unsafe_header",
        "title_mismatch",
    }
)


# English sentence-case titles, the catalog default the operations console edits (867).
WORK_LOG_TITLES = {
    "durumari_work_log_read": "Read or list work logs",
    "durumari_work_log_write": "Save, create, update, or import a work log",
}


def migration_preview(client: Any, after: str = "") -> dict[str, Any]:
    """Enumerate one bounded page without writing or guessing legacy fields."""
    page = client.work_logs("list", {"body": {"after": after, "limit": 20, "inventory": True}})
    if (
        page.get("scope") != "active_project_visible"
        or page.get("consistency") != "live_rescan_required"
    ):
        raise AdapterError("migration_inventory_unavailable")
    candidates = []
    unavailable = 0
    for row in page["items"]:
        if row.get("origin") != "legacy_context":
            continue
        try:
            status = row.get("inventory_status")
            if (
                not isinstance(status, str)
                or status not in {"ready", "already_imported", "source_changed", "requires_review"}
                or type(row.get("source_revision")) is not int
                or row["source_revision"] < 1
                or not isinstance(row.get("id"), str)
                or not isinstance(row.get("title"), str)
                or row.get("identity_basis") not in ("tag", "title_candidate")
            ):
                raise AdapterError("invalid_migration_inventory")
            candidate = {
                "context_id": row["id"],
                "source_revision": row["source_revision"],
                "title": row["title"],
                "identity_basis": row["identity_basis"],
            }
            if status in {"source_changed", "requires_review"}:
                candidate["preview_status"] = status
                if row.get("review_reason") in REVIEW_REASONS:
                    candidate["review_reason"] = row["review_reason"]
                candidates.append(candidate)
                continue
            try:
                detail = client.work_logs(
                    "read",
                    {"work_log_id": row["id"], "body": {"source_revision": row["source_revision"]}},
                )
                status = detail.get("preview_status")
                if (
                    not isinstance(status, str)
                    or status not in {"ready", "already_imported"}
                    or detail.get("context_id") != row["id"]
                    or type(detail.get("source_revision")) is not int
                    or detail["source_revision"] != row["source_revision"]
                ):
                    raise AdapterError("invalid_migration_preview")
                for name in ("copied_fields", "unknown_fields"):
                    fields = detail.get(name)
                    if (
                        not isinstance(fields, list)
                        or len(fields) > len(MIGRATION_FIELDS)
                        or any(
                            not isinstance(field, str) or field not in MIGRATION_FIELDS
                            for field in fields
                        )
                    ):
                        raise AdapterError("invalid_migration_preview")
                    candidate[name] = fields
                copied = candidate["copied_fields"]
                unknown = candidate["unknown_fields"]
                if (
                    len(set(copied)) != len(copied)
                    or len(set(unknown)) != len(unknown)
                    or set(copied) & set(unknown)
                    or (status == "ready" and set(copied) | set(unknown) != MIGRATION_FIELDS)
                    or (status == "already_imported" and (copied or unknown))
                ):
                    raise AdapterError("invalid_migration_preview")
                candidate["preview_status"] = status
            except (ContextFailure, AdapterError, TimeoutError, ConnectionError):
                candidate.pop("copied_fields", None)
                candidate.pop("unknown_fields", None)
                candidate["preview_status"] = "unavailable"
                unavailable += 1
            candidates.append(candidate)
        except (ContextFailure, AdapterError, TimeoutError, ConnectionError):
            unavailable += 1
    return {
        "scanned": len(page["items"]),
        "candidates": candidates,
        "unavailable": unavailable,
        "next_after": page["next_after"],
        "scope": page["scope"],
        "excluded": page["excluded"],
        "consistency": page["consistency"],
    }


def migration_batch(
    client: Any, request_key: str, candidates: list[dict[str, Any]]
) -> dict[str, Any]:
    """Import at most 20 independently retryable source revisions."""
    if not 1 <= len(candidates) <= 20:
        raise AdapterError("invalid_migration_batch")
    ids = set()
    for item in candidates:
        if (
            set(item) != {"context_id", "source_revision"}
            or not isinstance(item["context_id"], str)
            or not re.fullmatch(r"[a-f0-9-]{36}", item["context_id"])
            or type(item["source_revision"]) is not int
            or item["source_revision"] < 1
            or item["context_id"] in ids
        ):
            raise AdapterError("invalid_migration_batch")
        ids.add(item["context_id"])
    results = []
    for item in candidates:
        key = (
            "migration-"
            + hashlib.sha256((request_key + "\0" + item["context_id"]).encode()).hexdigest()
        )
        try:
            receipt = client.work_logs("import", {"request_key": key, "body": item})
            results.append({"context_id": item["context_id"], "request_key": key, **receipt})
        except ContextFailure as error:
            results.append(
                {
                    "context_id": item["context_id"],
                    "request_key": key,
                    "status": "conflict" if error.status == 409 else "failed",
                }
            )
        except (AdapterError, TimeoutError, ConnectionError):
            results.append(
                {"context_id": item["context_id"], "request_key": key, "status": "unknown"}
            )
    return {"results": results, "stored": sum(row["status"] == "stored" for row in results)}


def deliver(
    send: Callable[[dict[str, Any]], dict[str, Any]],
    action: str,
    body: dict[str, Any],
    *,
    project_id: str | None = None,
) -> dict[str, Any]:
    if action not in READS | WRITES or set(body) - {"body", "work_log_id", "request_key"}:
        raise AdapterError("invalid_work_log_operation")
    fields = body.get("body") or {}
    if (
        action == "save"
        or (action == "read" and fields.get("view") == "handoff")
        or (action == "update" and fields.get("accept_handoff"))
    ):
        # Which conversation this is, unless the Agent said so itself.
        body = {**body, "body": {"session_ref": work_record.session_ref(), **fields}}
    if len(json.dumps(body, ensure_ascii=False).encode()) > 64_000:
        raise AdapterError("work_log_request_too_large")
    key = body.get("request_key")
    if action in WRITES | {"operation"} and (
        not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", key)
    ):
        raise AdapterError("invalid_work_log_request_key")
    if action in WRITES and contains_sensitive(body):
        raise AdapterError("sensitive_context_rejected")
    try:
        result = send(body)
    except ContextFailure:
        raise
    except (AdapterError, TimeoutError, ConnectionError) as error:
        if action not in WRITES or (
            isinstance(error, AdapterError) and str(error) != "project_delivery_unknown"
        ):
            raise
        return {
            "status": "unknown",
            "request_key": key,
            "next_action": "read_operation_or_retry_same_key_and_payload",
        }
    if action in WRITES and (
        result.get("status") != "stored"
        or result.get("request_key") != key
        or not isinstance(result.get("work_log_id"), str)
        or not isinstance(result.get("project_id"), str)
        or (project_id is not None and result["project_id"] != project_id)
    ):
        raise AdapterError("invalid_work_log_receipt")
    return result


def _typed(kind: str, *names: str) -> dict[str, Any]:
    return {name: {"type": kind} for name in names}


def _rows(description: str) -> dict[str, Any]:
    return {"type": "array", "items": {"type": "object"}, "description": description}


# Written out, not a model: some hosts do not follow its $ref.
BASIS = {
    "type": "array",
    "items": {
        "type": "object",
        "properties": {
            **_typed("string", "context_id", "section_id", "sha256"),
            **_typed("integer", "revision"),
        },
        "required": ["context_id", "section_id", "revision", "sha256"],
    },
}
# The body by hand and short, since every conversation pays for it: the server checks the body
# and names what is wrong with it.
BODY = {
    "type": "object",
    "additionalProperties": True,
    "properties": {
        "base_revision": {"type": "integer", "description": "update: required, as read."},
        **_typed("string", "title", "summary", "completed", "remaining", "next_action"),
        "constraints": {"type": "string", "description": "What save calls decisions."},
        "status": {
            "type": "string",
            "enum": ["unknown", "in_progress", "waiting", "complete", "stopped"],
        },
        "evidence": {"type": "array", "items": {"type": "string"}},
        "event": {
            "type": "object",
            "properties": _typed("string", "text"),
            "required": ["text"],
            "description": "A line of the progress log.",
        },
        "basis": _rows("create: as the basis argument."),
        "add_basis": _rows("update: more of the same."),
        "results": _rows("create: where the result is, {context_id, revision, section_id?}."),
        "add_results": _rows("update: more of the same."),
        "accept_handoff": {
            "type": "boolean",
            "description": "update: take the record over, with agent.",
        },
        "review": {
            "type": "object",
            "description": "update, when a basis changed: {verdict: "
            "unaffected|needs_fix|deferred, reason, links: [{link_id, change, sha256}]} of "
            "impact.items[], its current.sha256.",
        },
        "resolution": {
            "type": "object",
            "description": "update, after needs_fix: {link_ids, result: {context_id, revision}, "
            "verification: how it was checked}.",
        },
    },
}
# What the flat arguments of a save are called in the body of a create or an update.
BODY_NAMES = {
    "create": {"decisions": "constraints"},
    "update": {"decisions": "constraints", "basis": "add_basis"},
}
SAVE_HELP = (
    "Save a work record: where a task stands, for whoever continues it. Use it when the "
    "person asks to keep the work, or when the rules of the folder or space call for it.\n\n"
    "action=save when you finish or stop, and at most once before that, when all decisions "
    "are made (status=in_progress): title, decisions, completed, remaining and next_action from "
    "what this conversation holds, and basis when it relied on Context sections it read; do not "
    "search, read or check code first. Name people instead of writing \"the user\": a "
    "teammate's AI may read it next. To save again, "
    "send only the fields that changed, with the receipt's work_log_id and its revision as "
    "base_revision. Without them the server updates the record this conversation saved under "
    "that title, else creates one. It refuses a record changed since: details say what to "
    "send. create, update and import take a stable request_key."
)

# Teammate handoff requests (#225), file/branch claims (#226) and raw material (#230): the
# former durumari_work_log_collab, folded into the read and write tools by action.
COLLAB_READS = ("raw_read", "request_list", "claim_list", "claim_check_git")
COLLAB_WRITES = (
    "raw_delete",
    "raw_delete_mine",
    "raw_visibility",
    "raw_set_policy",
    "request_create",
    "request_respond",
    "request_decline",
    "claim",
    "claim_release",
)
COLLAB_ACTIONS = frozenset(COLLAB_READS + COLLAB_WRITES)
Id = Annotated[str, Field(min_length=1, max_length=36, pattern=r"^[A-Za-z0-9-]+$")]


def collab_call(
    targeted: Any, project_ref: Any, target_project_id: Any, action: str, body: dict[str, Any]
) -> dict[str, Any]:
    """Send one collaboration action to the client's raw, request or claim operation."""
    values = {key: value for key, value in body.items() if value is not None}
    target = targeted(project_ref, target_project_id)
    if action.startswith("raw_"):
        result: dict[str, Any] = target.work_log_raw(action.removeprefix("raw_"), values)
        return result
    if action.startswith("request_"):
        result = target.work_log_requests(action.removeprefix("request_"), values)
        return result
    claim_action = {"claim_list": "list", "claim": "claim"}.get(
        action, action.removeprefix("claim_")
    )
    result = target.work_log_claims(claim_action, values)
    return result


def register_work_log_tools(
    targeted: Any,
    register: Any,
    safe: Callable[[Callable[[], dict[str, Any]]], CallToolResult],
    *,
    collab: bool = False,
) -> None:
    """`collab` adds the request, claim and raw-material actions (clients that implement
    work_log_raw, work_log_requests and work_log_claims)."""

    def require_arg(value: Any) -> Any:
        if value is None:
            raise AdapterError("invalid_tool_arguments")
        return value

    read_actions = ("list", "read", "revision", "operation") + (COLLAB_READS if collab else ())
    write_actions = ("save", "create", "update", "import") + (COLLAB_WRITES if collab else ())
    ReadAction = Literal[read_actions]  # type: ignore[valid-type]
    WriteAction = Literal[write_actions]  # type: ignore[valid-type]
    read_help = (
        "list, read, revision or operation"
        + (
            "; raw_read (raw material), request_list, claim_list or claim_check_git"
            if collab
            else ""
        )
        + "."
    )
    write_help = (
        "save (where the task stands, in one call), create, update or import"
        + (
            "; raw_* (raw material), request_* (teammate requests), claim and claim_release "
            "(file/branch claims)"
            if collab
            else ""
        )
        + "."
    )

    def durumari_work_log_read(
        action: Annotated[ReadAction, Field(description=read_help)] = "read",
        work_log_id: Annotated[Ref | None, Field(description="Work log UUID.")] = None,
        view: Annotated[
            Literal["handoff", "records", "items", "policy"] | None,
            Field(
                description="read: 'handoff', the bundle to take a task over with. raw_read: "
                "records (default), items (needs raw_id) or policy."
            ),
        ] = None,
        revision: Annotated[
            int | None, Field(ge=1, strict=True, description="Revision number to read.")
        ] = None,
        request_key: Annotated[
            Key | None, Field(description="Idempotency key for operation recovery.")
        ] = None,
        filters: Annotated[
            ListFilters | None,
            Field(description="list: optional filters and cursor."),
        ] = None,
        raw_id: Annotated[Id | None, Field(description="Raw record ID for raw_read.")] = None,
        after: Annotated[
            int, Field(ge=0, description="raw_read: records after this position.")
        ] = 0,
        branch: Annotated[
            str | None, Field(max_length=500, description="claim_check_git: branch name.")
        ] = None,
        dirty_files: Annotated[
            list[str] | None,
            Field(max_length=200, description="claim_check_git: changed file paths."),
        ] = None,
        head_sha: Annotated[
            str | None, Field(max_length=64, description="claim_check_git: HEAD commit.")
        ] = None,
        base_sha: Annotated[
            str | None, Field(max_length=64, description="claim_check_git: base commit.")
        ] = None,
        session_ref: Annotated[
            str | None,
            Field(
                min_length=1,
                max_length=256,
                description="view='handoff': your own session reference, if known.",
            ),
        ] = None,
        project_ref: Annotated[
            Ref | None,
            Field(description="Opaque project reference of the conversation's selected space."),
        ] = None,
        target_project_id: Annotated[
            Ref | None,
            Field(description="Explicit project UUID for account-scoped connections."),
        ] = None,
    ) -> CallToolResult:
        """List, read, inspect a revision, or recover a write receipt for work logs.

        Actions: list (filters), read (work_log_id, optional view='handoff'),
        revision (work_log_id, revision), operation (request_key).
        """
        if action in COLLAB_ACTIONS:
            if action not in read_actions:
                return safe(lambda: (_ for _ in ()).throw(AdapterError("invalid_tool_arguments")))
            if action == "raw_read":
                body: dict[str, Any] = {
                    "view": view if view in {"records", "items", "policy"} else "records",
                    "work_log_id": work_log_id,
                    "raw_id": raw_id,
                    "after": after,
                }
            elif action == "request_list":
                body = {"work_log_id": work_log_id}
            elif action == "claim_check_git":
                body = {
                    "branch": branch,
                    "dirty_files": dirty_files,
                    "head_sha": head_sha,
                    "base_sha": base_sha,
                }
            else:
                body = {}
            return safe(lambda: collab_call(targeted, project_ref, target_project_id, action, body))
        if action == "list":
            return safe(
                lambda: targeted(project_ref, target_project_id).work_logs(
                    "list",
                    {"body": filters.model_dump(exclude_none=True) if filters else {}},
                )
            )
        if action == "revision":
            return safe(
                lambda: targeted(project_ref, target_project_id).work_logs(
                    "revision",
                    {
                        "work_log_id": require_arg(work_log_id),
                        "body": {"revision": require_arg(revision)},
                    },
                )
            )
        if action == "operation":
            return safe(
                lambda: targeted(project_ref, target_project_id).work_logs(
                    "operation", {"request_key": require_arg(request_key)}
                )
            )
        if view not in {None, "handoff"}:
            return safe(lambda: (_ for _ in ()).throw(AdapterError("invalid_tool_arguments")))
        return safe(
            lambda: targeted(project_ref, target_project_id).work_logs(
                "read",
                {
                    # Without an id, a handoff is of the record to continue.
                    **(
                        {}
                        if view and work_log_id is None
                        else {"work_log_id": require_arg(work_log_id)}
                    ),
                    **(
                        {
                            "body": {
                                "view": view,
                                **({"session_ref": session_ref} if session_ref else {}),
                            }
                        }
                        if view
                        else {}
                    ),
                },
            )
        )

    if collab:
        durumari_work_log_read.__doc__ = (
            "Find and read work records: where a task stands.\n\n"
            "action=read with view='handoff' and no work_log_id: the unfinished record to "
            "continue. Another one: action=list with filters.q (a word of its title), then "
            "action=read with its work_log_id. revision (work_log_id, revision); operation "
            "(request_key) recovers a write receipt; raw_read (work_log_id with view records "
            "or items and raw_id, after; or view=policy) is recorded as read by you; "
            "request_list (work_log_id): teammate requests; claim_list and claim_check_git: "
            "file/branch claims and their overlap with a Git state."
        )

    def durumari_work_log_write(
        action: Annotated[WriteAction, Field(description=write_help)],
        request_key: Annotated[
            Key | None,
            Field(
                description="Unique idempotency key for safe retries; needed by create, "
                "update and import, made for a save that names none."
            ),
        ] = None,
        work_log_id: Annotated[
            Ref | None,
            Field(
                description="Work log UUID for update, request_* and claim. save: the record "
                "to continue, with base_revision."
            ),
        ] = None,
        title: Annotated[
            str | None,
            Field(max_length=200, description="save: the task; needed for a new record."),
        ] = None,
        decisions: Annotated[
            str | None,
            Field(max_length=2000, description="save: rules and choices to keep, and why."),
        ] = None,
        completed: Annotated[
            str | None,
            Field(max_length=2000, description="save: what is done and how it was checked."),
        ] = None,
        remaining: Annotated[
            str | None,
            Field(max_length=2000, description="save: what is left or not verified."),
        ] = None,
        next_action: Annotated[
            str | None, Field(max_length=2000, description="save: the first thing to do next.")
        ] = None,
        basis: Annotated[
            Annotated[list[dict[str, Any]], WithJsonSchema(BASIS)] | None,
            Field(
                description="The sections this conversation read and relied on, so that a later "
                "change to one shows on the record. section_id and sha256 are sections[].id and "
                "sections[].sha256 of durumari_context_read."
            ),
        ] = None,
        status: Annotated[
            Literal["in_progress", "waiting", "complete", "stopped"] | None,
            Field(
                description="save: waiting (default, to be continued), in_progress when you go "
                "on now, complete or stopped. Without it, a finished record stays finished "
                "unless remaining or next_action says what is left."
            ),
        ] = None,
        base_revision: Annotated[
            int | None,
            Field(ge=1, strict=True, description="save: the revision of work_log_id you saw."),
        ] = None,
        new_record: Annotated[
            bool | None,
            Field(description="save: true when it is another task than the refusal named."),
        ] = None,
        body: Annotated[
            Annotated[dict[str, Any], WithJsonSchema(BODY)] | None,
            Field(
                description="Fields for create or update, lists replaced whole; also "
                "waiting_reason, assignee_id, failed_approaches [{approach, reason}], "
                "retry_condition, acceptance_criteria, acceptance_checks; update: "
                "hand_off {agent or assignee_id}, remove_link_ids, verification, policy_outcomes."
            ),
        ] = None,
        context_id: Annotated[
            Ref | None, Field(description="Legacy Context UUID for import.")
        ] = None,
        source_revision: Annotated[
            int | None, Field(ge=1, strict=True, description="Source revision to import.")
        ] = None,
        raw_id: Annotated[
            Id | None, Field(description="Raw record ID for raw_delete or raw_visibility.")
        ] = None,
        visibility: Annotated[
            Literal["private", "space"] | None,
            Field(description="raw_visibility: who may read the raw record."),
        ] = None,
        allowed: Annotated[
            bool | None, Field(description="raw_set_policy: whether the space accepts raw uploads.")
        ] = None,
        recipient_id: Annotated[
            Id | None, Field(description="request_create: the teammate's user ID.")
        ] = None,
        request_id: Annotated[
            Id | None, Field(description="request_respond or request_decline: the request ID.")
        ] = None,
        summary: Annotated[
            str | None,
            Field(
                max_length=2000,
                description="save: one line on where it stands, for lists. request_create: "
                "what is asked.",
            ),
        ] = None,
        note: Annotated[
            str | None,
            Field(max_length=2000, description="request_respond or request_decline: a note."),
        ] = None,
        agent: Annotated[
            str | None,
            Field(
                max_length=100,
                description='The Agent\'s name, such as "Claude Code"; not with verification.',
            ),
        ] = None,
        resource_kind: Annotated[
            Literal["file", "branch"] | None, Field(description="claim: file or branch.")
        ] = None,
        resource_key: Annotated[
            str | None, Field(max_length=500, description="claim: the file path or branch.")
        ] = None,
        claim_id: Annotated[Id | None, Field(description="claim_release: the claim ID.")] = None,
        ttl_seconds: Annotated[
            int | None, Field(ge=30, le=86400, description="claim: lifetime in seconds.")
        ] = None,
        session_ref: Annotated[
            str | None,
            Field(
                max_length=256,
                description="claim: the Agent session reference. save, accept_handoff: the "
                "conversation's own, filled in when it is known.",
            ),
        ] = None,
        project_ref: Annotated[
            Ref | None,
            Field(description="Opaque project reference of the conversation's selected space."),
        ] = None,
        target_project_id: Annotated[
            Ref | None,
            Field(
                description="The space's UUID: writes are refused without it or project_ref. It is "
                "project_id in durumari_space and in what this conversation read."
            ),
        ] = None,
    ) -> CallToolResult:
        """Save, create, update, or import a work record."""
        if action in COLLAB_ACTIONS:
            if action not in write_actions:
                return safe(lambda: (_ for _ in ()).throw(AdapterError("invalid_tool_arguments")))
            if action.startswith("raw_"):
                values: dict[str, Any] = {
                    "raw_id": raw_id,
                    "visibility": visibility,
                    "allowed": allowed,
                }
            elif action.startswith("request_"):
                values = {
                    "work_log_id": work_log_id,
                    "recipient_id": recipient_id,
                    "request_id": request_id,
                    "summary": summary,
                    "note": note,
                    "agent": agent,
                }
            else:
                values = {
                    "resource_kind": resource_kind,
                    "resource_key": resource_key,
                    "claim_id": claim_id,
                    "work_log_id": work_log_id,
                    "ttl_seconds": ttl_seconds,
                    "agent": agent,
                    "session_ref": session_ref,
                }
            return safe(
                lambda: collab_call(targeted, project_ref, target_project_id, action, values)
            )
        flat = {
            "title": title,
            "summary": summary,
            "decisions": decisions,
            "completed": completed,
            "remaining": remaining,
            "next_action": next_action,
            "basis": basis,
            "status": status,
            "agent": agent,
            "session_ref": session_ref,
            "base_revision": base_revision,
            "new_record": new_record,
        }
        state = {name: value for name, value in flat.items() if value is not None}
        if action == "save":
            sent = {
                **({"work_log_id": work_log_id} if work_log_id else {}),
                "request_key": request_key or "save-" + uuid4().hex,
                "body": {**(body or {}), **state},
            }
            return safe(lambda: targeted(project_ref, target_project_id).work_logs("save", sent))
        if request_key is None:
            return safe(lambda: (_ for _ in ()).throw(AdapterError("invalid_tool_arguments")))
        if action in BODY_NAMES and state:
            # Sent beside the body they would be dropped, and the receipt would still say stored.
            names = BODY_NAMES[action]
            body = {**(body or {}), **{names.get(name, name): state[name] for name in state}}
        if action == "create":
            return safe(
                lambda: targeted(project_ref, target_project_id).work_logs(
                    "create", {"request_key": request_key, "body": require_arg(body)}
                )
            )
        if action == "update":
            return safe(
                lambda: targeted(project_ref, target_project_id).work_logs(
                    "update",
                    {
                        "work_log_id": require_arg(work_log_id),
                        "request_key": request_key,
                        "body": require_arg(body),
                    },
                )
            )
        return safe(
            lambda: targeted(project_ref, target_project_id).work_logs(
                "import",
                {
                    "request_key": request_key,
                    "body": {
                        "context_id": require_arg(context_id),
                        "source_revision": require_arg(source_revision),
                    },
                },
            )
        )

    durumari_work_log_write.__doc__ = SAVE_HELP
    if collab:
        durumari_work_log_write.__doc__ = (
            SAVE_HELP + " Each field names the action it is for. raw_delete and raw_delete_mine "
            "remove raw records permanently; raw_set_policy is for a space owner; "
            "request_create notifies the teammate inside Durumari."
        )

    register(
        durumari_work_log_read,
        read=True,
        title=WORK_LOG_TITLES["durumari_work_log_read"],
    )
    register(
        durumari_work_log_write,
        read=False,
        destructive=True,
        title=WORK_LOG_TITLES["durumari_work_log_write"],
    )
