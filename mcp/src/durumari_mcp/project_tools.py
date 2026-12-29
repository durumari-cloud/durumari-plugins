"""Explicit conversation navigation with recoverable browser interactions."""

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Annotated, Any, Literal
from uuid import uuid4

from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult
from pydantic import Field

from durumari_mcp.credentials import AdapterError

# Place operations on the account connection's places path (place_admin).
PLACE_ACTIONS = frozenset({"rename_cloud", "rename_space", "restore_cloud", "restore_space"})
# What status shows of a cloud's plan: no subscription, payment or billing-management fields.
# Agents searched Context for contacts that a custom table's row held (2026-12-21).
STRUCTURED_DATA = (
    "Contacts, rosters, vendors and other structured records live in table rows, not "
    "Context text: durumari_document_type action=list, then action=rows with type_id and q."
)
PLAN_FIELDS = (
    "plan",
    "plan_source",
    "personal",
    "limits",
    "usage",
    "member_over_limit_since",
)


def register_project_tools(
    projects: Callable[[str, dict[str, Any]], dict[str, Any]] | None,
    register: Any,
    *,
    targeted: Any = None,
    resources: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
    places: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
    cloud_admin: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
    access_requests: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
) -> None:
    # Imported when the already-initialized protocol registers this optional capability.
    from durumari_mcp.cloud_protocol import Key, Reference, Sha256, safe

    def with_plan(result: dict[str, Any]) -> dict[str, Any]:
        """The status's cloud plan as the web's plan page reads it; never payment details."""
        cloud = result.get("cloud_id") if isinstance(result, dict) else None
        if cloud_admin is None or not isinstance(cloud, str):
            return result
        try:
            plan = cloud_admin("durumari_billing", {"action": "cloud_plan", "cloud_id": cloud})
        except Exception:  # noqa: BLE001 - the plan never fails the status call
            return {**result, "plan": "unavailable"}
        shown = {k: plan.get(k) for k in PLAN_FIELDS if k in plan}
        limits = shown.get("limits")
        if isinstance(limits, dict):
            # Read at every start of work: a limit that is not set is left out.
            shown["limits"] = {k: v for k, v in limits.items() if v is not None}
        return {**result, "plan": shown}

    def durumari_space(
        action: Literal[
            "status",
            "catalog",
            "select",
            "disconnect",
            "conversation_start",
            "interaction_status",
            "resource_status",
            "members",
        ] = Field(
            default="status", description="Select the space, conversation, or task operation."
        ),
        project_ref: Annotated[
            Reference | None, Field(description="Opaque project reference from this connection.")
        ] = None,
        target_project_id: Annotated[
            Reference | None, Field(description="Explicit project UUID for account connections.")
        ] = None,
        known_policy_sha256: Annotated[
            Sha256 | None, Field(description="Known policy hash for conditional status reads.")
        ] = None,
        conversation_ref: Annotated[
            Reference | None, Field(description="Conversation reference from conversation_start.")
        ] = None,
        cloud_id: Annotated[
            Reference | None,
            Field(description="Cloud UUID to browse (catalog) or list members of."),
        ] = None,
        query: Annotated[
            str | None, Field(max_length=100, description="Filter catalog spaces by name.")
        ] = None,
        after: Annotated[
            str | None, Field(max_length=256, description="Catalog pagination cursor.")
        ] = None,
        expected_revision: Annotated[
            int | None,
            Field(ge=0, strict=True, description="Conversation revision to select from."),
        ] = None,
        request_key: Annotated[
            Key | None, Field(description="Idempotency key for a conversation change.")
        ] = None,
        project_id: Annotated[
            Reference | None, Field(description="Space UUID to select or list members of.")
        ] = None,
        project_url: Annotated[
            str | None,
            Field(min_length=1, max_length=2048, description="Space URL to select."),
        ] = None,
        task_ref: Annotated[
            Reference | None, Field(description="Browser task reference to recover.")
        ] = None,
        wait_seconds: Annotated[
            int, Field(ge=0, le=15, strict=True, description="How long to wait for a task result.")
        ] = 0,
    ) -> CallToolResult:
        """Inspect or navigate spaces, conversations, and browser tasks.

        action=status (default): the space, languages, Policy index, work to continue,
        unconfirmed writes, and the cloud's plan with its usage and the limits that are set
        (read only). action=catalog: accessible clouds/spaces (cloud_id, query, after).
        action=conversation_start / select / disconnect: a conversation's space selection;
        select takes conversation_ref, expected_revision, request_key and one of project_id or
        project_url. action=interaction_status / resource_status: recover a browser task's
        result. action=members: user_id, display_name and role in a cloud (cloud_id) or space
        (project_id).
        """
        if action == "status":
            if targeted is None:
                return safe(lambda: (_ for _ in ()).throw(AdapterError("tool_unavailable")))

            def status() -> dict[str, Any]:
                view = targeted(project_ref, target_project_id)
                if known_policy_sha256 is None:
                    result = view.status()
                else:
                    result = view.status(known_policy_sha256=known_policy_sha256)
                if isinstance(result, dict) and callable(getattr(view, "document_types", None)):
                    result = {**result, "structured_data": STRUCTURED_DATA}
                return with_plan(result)

            return safe(status)
        if action == "members":
            if places is None:
                return safe(lambda: (_ for _ in ()).throw(AdapterError("tool_unavailable")))
            if (cloud_id is None) == (project_id is None):
                raise ToolError("invalid_tool_arguments")
            listed = {"cloud_id": cloud_id} if cloud_id is not None else {"space_id": project_id}
            return safe(lambda: places("members", listed))
        if action == "resource_status":
            if not task_ref:
                return safe(lambda: (_ for _ in ()).throw(AdapterError("task_ref_required")))
            if resources is None:
                return safe(lambda: (_ for _ in ()).throw(AdapterError("tool_unavailable")))
            return safe(
                lambda: resources("status", {"task_ref": task_ref, "wait_seconds": wait_seconds})
            )
        if projects is None:
            return safe(lambda: (_ for _ in ()).throw(AdapterError("tool_unavailable")))
        if action == "conversation_start":
            key = request_key if request_key is not None else str(uuid4())
            return safe(lambda: {**projects("start", {"request_key": key}), "request_key": key})
        if action == "catalog":
            body: dict[str, Any] = {}
            for k, v in (
                ("conversation_ref", conversation_ref),
                ("cloud_id", cloud_id),
                ("query", query),
                ("after", after),
            ):
                if v is not None:
                    body[k] = v
            return safe(lambda: projects("catalog", body))
        if action == "select":
            if not (conversation_ref and expected_revision is not None and request_key):
                raise ToolError("invalid_project_selection")
            if (project_id is None) == (project_url is None):
                raise ToolError("invalid_project_selection")
            body = {
                "conversation_ref": conversation_ref,
                "expected_revision": expected_revision,
                "request_key": request_key,
            }
            if project_id is not None:
                body["project_id"] = project_id
            else:
                body["project_url"] = project_url
            return safe(lambda: projects("select", body))
        if action == "disconnect":
            if not (conversation_ref and expected_revision is not None and request_key):
                raise ToolError("invalid_project_selection")
            return safe(
                lambda: projects(
                    "disconnect",
                    {
                        "conversation_ref": conversation_ref,
                        "expected_revision": expected_revision,
                        "request_key": request_key,
                    },
                )
            )
        if not task_ref:
            return safe(lambda: (_ for _ in ()).throw(AdapterError("task_ref_required")))
        return safe(
            lambda: projects("status", {"task_ref": task_ref, "wait_seconds": wait_seconds})
        )

    register(
        durumari_space,
        title="Inspect or navigate spaces and conversations",
        read=False,
        required_scopes=["context:read"],
    )

    if places is None and access_requests is None and cloud_admin is None:
        return

    def durumari_space_manage(
        action: Literal[
            "create_cloud",
            "create_space",
            "rename_cloud",
            "rename_space",
            "restore_cloud",
            "restore_space",
            "access_request",
            "notification_mark_read",
            "notification_mark_all_read",
        ] = Field(description="The change to make."),
        request_key: Annotated[
            Key | None, Field(description="Idempotency key for a create or a mark read.")
        ] = None,
        cloud_id: Annotated[
            Reference | None, Field(description="Cloud UUID to create a space in or to change.")
        ] = None,
        project_id: Annotated[
            Reference | None, Field(description="Space UUID to change or ask access to.")
        ] = None,
        conversation_ref: Annotated[
            Reference | None,
            Field(description="Conversation in which to select the created space."),
        ] = None,
        expected_revision: Annotated[
            int | None,
            Field(ge=0, strict=True, description="Conversation revision to select from."),
        ] = None,
        name: Annotated[
            str | None,
            Field(min_length=1, max_length=80, description="New or renamed cloud/space name."),
        ] = None,
        expected_name: Annotated[
            str | None,
            Field(min_length=1, max_length=80, description="Current name, checked on rename."),
        ] = None,
        level: Annotated[
            Literal["view", "edit"] | None, Field(description="Access level to ask for.")
        ] = None,
        note: Annotated[
            str | None, Field(max_length=500, description="Note shown with an access request.")
        ] = None,
        default_language: Annotated[
            Literal["ko", "en"] | None,
            Field(description="New cloud's default language (default ko)."),
        ] = None,
        default_space_name: Annotated[
            str | None,
            Field(min_length=1, max_length=80, description="New cloud's first space name."),
        ] = None,
        notification_id: Annotated[
            Reference | None, Field(description="Notification UUID to mark read.")
        ] = None,
        before: Annotated[
            datetime | None,
            Field(description="Mark notifications up to this time (a list's snapshot_at)."),
        ] = None,
    ) -> CallToolResult:
        """Create, rename or restore clouds and spaces, ask for access to a space, or mark
        your own notifications read.

        action=create_cloud: create a cloud you own, with its first space (request_key, name;
        optional default_language, default_space_name).
        action=create_space: create a space in a cloud you own (request_key, cloud_id;
        optional name). A repeated request_key returns the first result (replayed=true).
        With conversation_ref and expected_revision, the new space is also selected.
        action=rename_cloud / rename_space: rename a cloud (cloud_id) or space (project_id) you
        own (name, expected_name).
        action=restore_cloud / restore_space: restore a cloud (cloud_id) or space (project_id)
        from the trash.
        action=access_request: ask a space's managers for view or edit (level, project_id;
        optional note). It grants nothing until a manager approves it on the web.
        action=notification_mark_read: mark one of your notifications read (notification_id,
        request_key). action=notification_mark_all_read: mark your notifications up to before
        (default now) read. Both change only your own read state.
        """
        if action in {"notification_mark_read", "notification_mark_all_read"}:
            if cloud_admin is None:
                return safe(lambda: (_ for _ in ()).throw(AdapterError("tool_unavailable")))
            if action == "notification_mark_read":
                if notification_id is None or not request_key:
                    raise ToolError("invalid_tool_arguments")
                marked: dict[str, Any] = {
                    "action": "read",
                    "notification_id": notification_id,
                    "request_key": request_key,
                    "read": True,
                }
            else:
                cutoff = before if before is not None else datetime.now(UTC)
                if cutoff.tzinfo is None:
                    raise ToolError("invalid_tool_arguments")
                marked = {"action": "read_all", "before": cutoff.isoformat()}
            return safe(lambda: cloud_admin("durumari_notifications", marked))
        if action == "access_request":
            if access_requests is None:
                return safe(lambda: (_ for _ in ()).throw(AdapterError("tool_unavailable")))
            if level is None:
                raise ToolError("invalid_tool_arguments")
            asked: dict[str, Any] = {"level": level}
            if project_id is not None:
                asked["project_id"] = project_id
            if note is not None:
                asked["note"] = note
            return safe(lambda: access_requests(asked))
        if action in PLACE_ACTIONS:
            if places is None:
                return safe(lambda: (_ for _ in ()).throw(AdapterError("tool_unavailable")))
            on_cloud = action.endswith("_cloud")
            target = cloud_id if on_cloud else project_id
            if target is None or (action.startswith("rename") and not (name and expected_name)):
                raise ToolError("invalid_tool_arguments")
            change: dict[str, Any] = {"cloud_id" if on_cloud else "space_id": target}
            if action.startswith("rename"):
                change.update(name=name, expected_name=expected_name)
            return safe(lambda: places(action, change))
        if action in {"create_cloud", "create_space"}:
            if places is None:
                return safe(lambda: (_ for _ in ()).throw(AdapterError("tool_unavailable")))
            if not request_key or (action == "create_cloud" and name is None):
                raise ToolError("invalid_tool_arguments")
            if action == "create_space" and cloud_id is None:
                raise ToolError("invalid_tool_arguments")
            if (conversation_ref is None) != (expected_revision is None):
                raise ToolError("invalid_project_selection")
            if conversation_ref is not None and projects is None:
                return safe(lambda: (_ for _ in ()).throw(AdapterError("tool_unavailable")))
            if action == "create_cloud":
                made_body: dict[str, Any] = {
                    "request_key": request_key,
                    "name": name,
                    "default_language": default_language or "ko",
                }
                if default_space_name is not None:
                    made_body["default_space_name"] = default_space_name
            else:
                made_body = {"request_key": request_key, "cloud_id": cloud_id}
                if name is not None:
                    made_body["name"] = name

            def create() -> dict[str, Any]:
                assert places is not None
                made = places(action, made_body)
                if conversation_ref is None or projects is None:
                    return made
                space = made.get("default_space_id" if action == "create_cloud" else "id")
                selection = projects(
                    "select",
                    {
                        "conversation_ref": conversation_ref,
                        "expected_revision": expected_revision,
                        "request_key": f"{request_key[:121]}:select",
                        "project_id": space,
                    },
                )
                return {**made, "selection": selection}

            return safe(create)
        raise ToolError("invalid_tool_arguments")

    register(
        durumari_space_manage,
        title="Manage clouds, spaces, access requests and read marks",
        read=False,
        # rename replaces a name others see, as durumari_cloud_manage's rename does.
        destructive=True,
        required_scopes=["context:read", "context:write"],
    )
