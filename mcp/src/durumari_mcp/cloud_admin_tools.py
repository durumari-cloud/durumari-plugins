"""The web's cloud, member, notification and connection management for account connections.

Each tool is one web feature and its `action` names the step; the server runs the web's own
route function for it, as the official REST API does. A client exposes these tools by
implementing `cloud_admin(tool, body)`. Inviting, resending an invitation, approving an
access request, switching to explicit permissions, replacing a member's groups, opening view
to everyone and changing the connection policy are only asked: the answer is
human_approval_required with the web page where a person approves.
Withdrawing the account is done by the person on the web after signing in again.
"""

from collections.abc import Callable
from typing import Annotated, Any, Literal

from mcp.types import CallToolResult
from pydantic import Field

Id = Annotated[str, Field(min_length=36, max_length=36, pattern=r"^[0-9a-f-]{36}$")]
Key = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_.:-]+$")]
READ = ["context:read"]
WRITE = ["context:read", "context:write"]
# billing:read is part of READ; billing:write only when the OAuth request names it (1090).
BILLING = ["billing:read", "billing:write"]


ADMIN_TOOLS = {
    "notifications": "durumari_notifications",
    "chat_channels": "durumari_chat_channels",
    "membership": "durumari_cloud_membership",
    "settings": "durumari_cloud_settings",
    "member_manage": "durumari_member_manage",
    "access_requests": "durumari_access_requests",
    "action_requests": "durumari_action_request_list",
    "agent_connections": "durumari_agent_connections",
    "agent_runs": "durumari_agent_runs",
}
READ_ADMIN_ACTIONS: dict[str, frozenset[str]] = {
    "action_requests": frozenset({"list"}),
    "notifications": frozenset({"list", "summary", "approval_waits"}),
    "chat_channels": frozenset({"list", "mattermost_list"}),
    "membership": frozenset({"deleted_clouds", "deleted_spaces", "withdrawal_plan"}),
    "settings": frozenset(
        {"icon_read", "usage", "cloud_language", "account_language", "navigation", "dashboard"}
    ),
    "member_manage": frozenset({"invitations", "space_invitations", "audit"}),
    "access_requests": frozenset({"list"}),
    "agent_connections": frozenset(
        {"list", "injection", "policy", "requests", "apps", "app", "routing"}
    ),
    "agent_runs": frozenset({"list", "read", "delegations", "auto_start"}),
}


def register_cloud_admin_tools(
    cloud_admin: Callable[[str, dict[str, Any]], dict[str, Any]] | None,
    register: Any,
    safe: Callable[[Callable[[], dict[str, Any]]], CallToolResult],
    *,
    places: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
    access_requests: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
) -> None:
    from mcp.server.mcpserver.exceptions import ToolError

    def clean(body: dict[str, Any]) -> dict[str, Any]:
        return {k: v for k, v in body.items() if v is not None}

    def merged(base: dict[str, Any], params: dict[str, Any] | None) -> dict[str, Any]:
        out = clean(base)
        if params:
            out.update(clean(params))
        return out

    if callable(places) or callable(cloud_admin):

        def durumari_cloud_read(
            resource: Literal[
                "members",
                "permissions",
                "action_status",
                "action_requests",
                "notifications",
                "chat_channels",
                "membership",
                "settings",
                "member_manage",
                "access_requests",
                "agent_connections",
                "agent_runs",
            ],
            action: str | None = None,
            cloud_id: Id | None = None,
            space_id: Id | None = None,
            request_id: Id | None = None,
            view: Literal["grants", "groups", "effective"] | None = None,
            target_type: Literal["cloud", "space"] | None = None,
            target_id: Id | None = None,
            user_id: Id | None = None,
            params: dict[str, Any] | None = None,
        ) -> CallToolResult:
            """Read cloud/space members, permissions, action status, notifications, settings,
            invitations, access requests, agent connections, or agent runs."""
            if resource == "members":
                if not callable(places):
                    raise ToolError("tool_unavailable")
                return safe(
                    lambda: places(
                        "members",
                        merged({"cloud_id": cloud_id, "space_id": space_id}, params),
                    )
                )
            if resource == "permissions":
                if not callable(places) or cloud_id is None:
                    raise ToolError("invalid_tool_arguments")
                return safe(
                    lambda: places(
                        "permissions",
                        merged(
                            {
                                "cloud_id": cloud_id,
                                "view": None if view in (None, "grants") else view,
                                "target_type": target_type,
                                "target_id": target_id,
                                "user_id": user_id,
                            },
                            params,
                        ),
                    )
                )
            if resource == "action_status":
                if not callable(places) or request_id is None:
                    raise ToolError("invalid_tool_arguments")
                return safe(
                    lambda: places("action_status", merged({"request_id": request_id}, params))
                )
            if not callable(cloud_admin):
                raise ToolError("tool_unavailable")
            act = action or (
                "list"
                if resource in READ_ADMIN_ACTIONS and "list" in READ_ADMIN_ACTIONS[resource]
                else None
            )
            if act is None or act not in READ_ADMIN_ACTIONS[resource]:
                raise ToolError("invalid_tool_arguments")
            body = merged(
                {"action": act, "cloud_id": cloud_id, "space_id": space_id},
                params,
            )
            return safe(lambda: cloud_admin(ADMIN_TOOLS[resource], body))

        register(
            durumari_cloud_read,
            read=True,
            title="Read cloud, members, and settings",
            required_scopes=READ,
        )

    if callable(places) or callable(cloud_admin) or callable(access_requests):

        def durumari_cloud_manage(
            resource: Literal[
                "cloud",
                "space",
                "action_request",
                "access_request_create",
                "notifications",
                "chat_channels",
                "membership",
                "settings",
                "member_manage",
                "access_requests",
                "agent_connections",
                "agent_runs",
            ],
            action: str,
            request_key: Key | None = None,
            cloud_id: Id | None = None,
            space_id: Id | None = None,
            target_id: Id | None = None,
            name: Annotated[str, Field(min_length=1, max_length=80)] | None = None,
            expected_name: Annotated[str, Field(min_length=1, max_length=80)] | None = None,
            default_language: Literal["ko", "en"] | None = None,
            default_space_name: Annotated[str, Field(min_length=1, max_length=80)] | None = None,
            level: Literal["view", "edit"] | None = None,
            project_id: Id | None = None,
            note: Annotated[str, Field(max_length=500)] | None = None,
            params: dict[str, Any] | None = None,
        ) -> CallToolResult:
            """Create/rename/restore clouds or spaces, request web-approved actions or access,
            or manage notifications, chat channels, membership, settings, members, and agents."""
            if resource == "access_request_create":
                if not callable(access_requests) or level is None:
                    raise ToolError("invalid_tool_arguments")
                return safe(
                    lambda: access_requests(
                        merged({"level": level, "project_id": project_id, "note": note}, params)
                    )
                )
            if resource == "cloud":
                if not callable(places):
                    raise ToolError("tool_unavailable")
                if action == "create":
                    return safe(
                        lambda: places(
                            "create_cloud",
                            merged(
                                {
                                    "request_key": request_key,
                                    "name": name,
                                    "default_language": default_language or "ko",
                                    "default_space_name": default_space_name,
                                },
                                params,
                            ),
                        )
                    )
                if action == "rename":
                    return safe(
                        lambda: places(
                            "rename_cloud",
                            merged(
                                {
                                    "cloud_id": cloud_id,
                                    "name": name,
                                    "expected_name": expected_name,
                                },
                                params,
                            ),
                        )
                    )
                if action == "restore":
                    return safe(
                        lambda: places("restore_cloud", merged({"cloud_id": cloud_id}, params))
                    )
                raise ToolError("invalid_tool_arguments")
            if resource == "space":
                if not callable(places):
                    raise ToolError("tool_unavailable")
                if action == "create":
                    return safe(
                        lambda: places(
                            "create_space",
                            merged(
                                {
                                    "request_key": request_key,
                                    "cloud_id": cloud_id,
                                    "name": name,
                                },
                                params,
                            ),
                        )
                    )
                if action == "rename":
                    return safe(
                        lambda: places(
                            "rename_space",
                            merged(
                                {
                                    "space_id": space_id,
                                    "name": name,
                                    "expected_name": expected_name,
                                },
                                params,
                            ),
                        )
                    )
                if action == "restore":
                    return safe(
                        lambda: places("restore_space", merged({"space_id": space_id}, params))
                    )
                raise ToolError("invalid_tool_arguments")
            if resource == "action_request":
                if not callable(places):
                    raise ToolError("tool_unavailable")
                return safe(
                    lambda: places(
                        "request_action",
                        clean(
                            {
                                "request_key": request_key,
                                "action": action,
                                "target_id": target_id,
                                "params": params,
                            }
                        ),
                    )
                )
            if not callable(cloud_admin):
                raise ToolError("tool_unavailable")
            body = merged(
                {
                    "action": action,
                    "request_key": request_key,
                    "cloud_id": cloud_id,
                    "space_id": space_id,
                },
                params,
            )
            return safe(lambda: cloud_admin(ADMIN_TOOLS[resource], body))

        register(
            durumari_cloud_manage,
            title="Manage clouds, spaces, and members",
            required_scopes=WRITE,
            destructive=True,
            open_world=True,
        )

    if callable(cloud_admin):

        def durumari_billing(
            action: Literal["plan", "cloud_plan", "vapor", "propose", "proposal", "settings"],
            cloud_id: Id | None = None,
            change: Literal["checkout", "cancel", "resume", "seats", "change_plan"] | None = None,
            target: Literal["account", "cloud"] | None = None,
            plan: Literal["plus", "pro", "team"] | None = None,
            interval: Literal["month", "year"] | None = None,
            seats: Annotated[int, Field(ge=5, le=10_000)] | None = None,
            trial: bool | None = None,
            proposal_id: Id | None = None,
            request_key: Key | None = None,
        ) -> CallToolResult:
            """Plans and billing for your account or a cloud (cloud_id).
            Reads: plan, cloud_plan, vapor, proposal (proposal_id), and settings, which returns
            the web page for the payment method and invoices. propose (change: checkout,
            cancel, resume, seats or change_plan; target; plan, interval, seats, trial;
            request_key) asks the payment provider for a price and stores a proposal with
            confirm_url. It does not charge, cancel or change a plan: only the paying person
            does that on the confirm_url page after checking the amount."""
            body = clean(
                {
                    "action": action,
                    "cloud_id": cloud_id,
                    "change": change,
                    "target": target,
                    "plan": plan,
                    "interval": interval,
                    "seats": seats,
                    "trial": trial,
                    "proposal_id": proposal_id,
                    "request_key": request_key,
                }
            )
            return safe(lambda: cloud_admin("durumari_billing", body))

        register(
            durumari_billing,
            title="Plans and billing",
            required_scopes=BILLING,
            destructive=True,
            open_world=True,
        )
