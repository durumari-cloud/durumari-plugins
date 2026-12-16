"""Explicit, bounded work-log operations; never infer identity or scan transcripts."""

import hashlib
import json
import re
from collections.abc import Callable
from typing import Annotated, Any, Literal

from mcp.types import CallToolResult
from pydantic import Field

from durumari_mcp.capture import contains_sensitive
from durumari_mcp.credentials import AdapterError
from durumari_mcp.project_gateway import ContextFailure

Key = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_.:-]+$")]
Ref = Annotated[str, Field(min_length=1, max_length=128)]
READS = {"list", "read", "revision", "operation"}
WRITES = {"create", "update", "import"}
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
    "durumari_work_log_write": "Create, update, or import a work log",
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


def register_work_log_tools(
    targeted: Any, register: Any, safe: Callable[[Callable[[], dict[str, Any]]], CallToolResult]
) -> None:
    def require_arg(value: Any) -> Any:
        if value is None:
            raise AdapterError("invalid_tool_arguments")
        return value

    def durumari_work_log_read(
        action: Annotated[
            Literal["list", "read", "revision", "operation"],
            Field(description="list, read, revision, or operation."),
        ] = "read",
        work_log_id: Annotated[Ref | None, Field(description="Work log UUID.")] = None,
        view: Annotated[
            Literal["handoff"] | None,
            Field(description="Set 'handoff' on read for a compact task-takeover bundle."),
        ] = None,
        revision: Annotated[
            int | None, Field(ge=1, strict=True, description="Revision number to read.")
        ] = None,
        request_key: Annotated[
            Key | None, Field(description="Idempotency key for operation recovery.")
        ] = None,
        filters: Annotated[
            dict[str, Any] | None,
            Field(description="Optional filter and cursor object for list."),
        ] = None,
        project_ref: Annotated[
            Ref | None,
            Field(description="Opaque project reference from durumari_space."),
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
        if action == "list":
            return safe(
                lambda: targeted(project_ref, target_project_id).work_logs(
                    "list", {"body": filters or {}}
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
        return safe(
            lambda: targeted(project_ref, target_project_id).work_logs(
                "read",
                {
                    "work_log_id": require_arg(work_log_id),
                    **({"body": {"view": view}} if view else {}),
                },
            )
        )

    def durumari_work_log_write(
        action: Annotated[
            Literal["create", "update", "import"],
            Field(description="create, update, or import."),
        ],
        request_key: Annotated[
            Key,
            Field(description="Unique idempotency key for safe write retries."),
        ],
        work_log_id: Annotated[Ref | None, Field(description="Work log UUID for update.")] = None,
        body: Annotated[
            dict[str, Any] | None,
            Field(description="Work log payload for create or update (needs base_revision)."),
        ] = None,
        context_id: Annotated[
            Ref | None, Field(description="Legacy Context UUID for import.")
        ] = None,
        source_revision: Annotated[
            int | None, Field(ge=1, strict=True, description="Source revision to import.")
        ] = None,
        project_ref: Annotated[
            Ref | None,
            Field(description="Opaque project reference from durumari_space."),
        ] = None,
        target_project_id: Annotated[
            Ref | None,
            Field(description="Explicit project UUID for account-scoped connections."),
        ] = None,
    ) -> CallToolResult:
        """Create, update, or import a work record with a stable request_key."""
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
