"""Metadata-only presentation of authoritative Context responses.

The projection never changes a write, infers comprehension, or turns a browser
acknowledgment into a storage receipt. Transport adapters retain the original JSON.
"""

import json
import re
from collections.abc import Callable
from functools import wraps
from typing import Annotated, Any, Literal, cast

from mcp.server import MCPServer
from mcp.types import CallToolResult, TextContent
from pydantic import Field

from .activity_assets import entrypoint_icons, render_activity_html

ENTRYPOINT_TITLE = "Open Durumari"
ENTRYPOINT_LOCALES: dict[str, dict[str, str]] = {
    "ko": {
        "title": "두루마리 열기",
        "description": (
            "두루마리 작업 공간이나 사람용 브라우저 화면을 엽니다.\n\n"
            "surface: workspace(플러그인 화면), projects(클라우드·공간 선택; "
            "conversation_ref, expected_revision, request_key), "
            "contexts/files/reviews/secrets(자원 브라우저; project_ref, request_key, "
            "선택 resource_id/revision, action browse|manage), "
            "context_result(확정된 쓰기 결과; project_ref, request_key, stored_request_key), "
            "invitations/members/cloud_settings/space_settings/document/action_requests/"
            "account(사람이 직접 쓰는 웹 화면의 주소; cloud_id, space_id, resource_id). "
            "화면을 여는 것만 하며 아무것도 바꾸지 않습니다."
        ),
    }
}

UI_URI = "ui://durumari/context-activity/v1.html"
UI_META: dict[str, Any] = {"ui": {"resourceUri": UI_URI}}
WIDGET_DESCRIPTION = (
    "Shows the result of a Durumari tool call as a compact card: a Context document, a saved"
    " result, a request, a glossary term or secret names and states. It never shows a secret"
    " value and does not change anything by itself."
)
ENTRY_META: dict[str, Any] = {
    **UI_META,
    "openai/ui": {"entrypoints": [{"type": "global"}, {"type": "thread"}]},
}

# durumari_open_ui surfaces that only return the address of a web screen a person uses.
WEB_SCREENS = frozenset(
    {
        "invitations",
        "members",
        "cloud_settings",
        "space_settings",
        "document",
        "action_requests",
        "account",
    }
)

ACTIONS = {
    "durumari_context_read": "read",
    "durumari_context_write": "create",
}

DOMAIN_TOOLS = {
    "durumari_context_write",
    "durumari_glossary",
    "durumari_request_read",
    "durumari_request_write",
    "durumari_context_import",
    "durumari_space",
    "durumari_secret_list",
    "durumari_secret_status",
    "durumari_secret_request",
}
# A secret card shows names and states only. A result keeps just these keys, so a value
# under any other name never reaches the model or the view.
SECRET_TOOLS = {"durumari_secret_list", "durumari_secret_status", "durumari_secret_request"}
SECRET_KEPT_KEYS = {
    "id",
    "operation_id",
    "label",
    "name",
    "kind",
    "tier",
    "environment",
    "env_allowed",
    "revision",
    "state",
    "status",
    "expires_on",
    "expires_at",
    "created_at",
    "secure_url",
    "next_after",
    "items",
    "created_ids",
    "counts",
    "count",
    "total",
    "processed",
    "error_code",
    "created",
    "updated",
    "deleted",
    "ok",
    "error",
    "code",
    "message",
}
SECRET_OMITTED_TEXT = "값이 포함될 수 있어 생략됨"
# What an Agent needs from a refusal to act on it: when to retry and what to do next. These
# are codes, counts and field names, never a stored value; text is cut short all the same.
SECRET_ERROR_DETAIL_KEYS = {
    "retry_after_seconds",
    "reason",
    "cause",
    "next_action",
    "invalid_fields",
}
SECRET_DETAIL_TEXT_LIMIT = 200
SECRET_DETAIL_LIST_LIMIT = 20


def scrub_error_details(details: Any) -> dict[str, Any]:
    """The allowed fields of ``error.details``: numbers, short text and short lists of text."""
    kept: dict[str, Any] = {}
    if not isinstance(details, dict):
        return kept
    for key in sorted(SECRET_ERROR_DETAIL_KEYS & details.keys()):
        item = details[key]
        if isinstance(item, bool) or isinstance(item, int | float):
            kept[key] = item
        elif isinstance(item, str):
            kept[key] = item[:SECRET_DETAIL_TEXT_LIMIT]
        elif isinstance(item, list):
            kept[key] = [
                entry[:SECRET_DETAIL_TEXT_LIMIT] for entry in item if isinstance(entry, str)
            ][:SECRET_DETAIL_LIST_LIMIT]
    return kept


def scrub_secret_values(value: Any) -> Any:
    """Keep allowed keys; a scalar stays only as a direct value, a list only as objects."""
    if not isinstance(value, dict):
        return {}
    kept: dict[str, Any] = {}
    for key, item in value.items():
        if key not in SECRET_KEPT_KEYS:
            continue
        if isinstance(item, dict):
            kept[key] = scrub_secret_values(item)
            if key == "error" and (details := scrub_error_details(item.get("details"))):
                kept[key]["details"] = details
        elif isinstance(item, list):
            kept[key] = [
                scrub_secret_values(entry) if isinstance(entry, dict) else entry
                for entry in item
                if isinstance(entry, dict) or (key == "created_ids" and isinstance(entry, str))
            ]
        else:
            kept[key] = item
    return kept


def clean_secret_result(result: CallToolResult) -> None:
    """Keep card fields only; anything else becomes a fixed notice."""
    kept: list[Any] = []
    for item in result.content:
        if isinstance(item, TextContent):
            try:
                parsed = json.loads(item.text)
            except ValueError:
                parsed = None
            if isinstance(parsed, dict):
                text = json.dumps(scrub_secret_values(parsed), ensure_ascii=False)
            else:
                text = SECRET_OMITTED_TEXT
            kept.append(TextContent(type="text", text=text))
        else:
            # Embedded resources and links can carry values outside any key filter.
            kept.append(TextContent(type="text", text=SECRET_OMITTED_TEXT))
    result.content = kept
    # mcp.types.CallToolResult (SDK 2.x) names this field structured_content in Python;
    # structuredContent is only its wire alias. The secret card tests read it back.
    if result.structured_content is not None:
        result.structured_content = scrub_secret_values(result.structured_content)


def saved_title_of(name: str, arguments: dict[str, Any], value: dict[str, Any]) -> str | None:
    """The title a stored write carried, so its result card names the document at once.

    Only for a stored receipt: the server keeps one payload per request key and refuses a
    different one, so a stored create or title patch saved exactly this title. The view
    still replaces it with the title it reads back from the saved revision.
    """
    if value.get("status") != "stored":
        return None
    if name == "durumari_context_write":
        action = arguments.get("action", "save")
        if action == "save":
            title = arguments.get("title")
        elif action == "revise":
            changes = arguments.get("changes")
            title = changes.get("title") if isinstance(changes, dict) else None
        else:
            return None
    else:
        return None
    if not isinstance(title, str) or not title.strip():
        return None
    return title.strip()[:200]


# A stored write whose card shows the saved text. The card used to read it back through
# the host after the result arrived; a host that does not pass the view's own tool call on
# (Claude Code's local folder connection, 2026-12-07) left only an error. The text is read
# here, by the same connection right after the write, and travels in the view metadata.
SAVED_DOCUMENT_TOOLS = {
    "durumari_context_write",
}
SAVED_DOCUMENT_BUDGET = 4000
ERROR_CODE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


def saved_document(
    sibling: Callable[[str], Any] | None, arguments: dict[str, Any], value: dict[str, Any]
) -> dict[str, Any]:
    """The saved revision's first page for the card, or the reason it could not be read.

    Returns {"document": {...}} or {"document_error": code}. Never raises: the write is
    already committed, and the card falls back to reading the text itself.
    """
    context_id, revision = value.get("context_id"), value.get("revision")
    if not isinstance(context_id, str) or type(revision) is not int or revision < 1:
        return {}
    reader = sibling("durumari_context_read") if sibling is not None else None
    if reader is None:
        return {}
    target = {
        key: arguments[key]
        for key in ("project_ref", "target_project_id")
        if isinstance(arguments.get(key), str)
    }
    try:
        result = reader.fn(
            context_id=context_id,
            revision=revision,
            view="document",
            budget_tokens=SAVED_DOCUMENT_BUDGET,
            **target,
        )
        first = result.content[0] if isinstance(result, CallToolResult) else None
        read = json.loads(first.text) if isinstance(first, TextContent) else None
    except Exception:
        return {"document_error": "document_read_failed"}
    if not isinstance(read, dict):
        return {"document_error": "document_read_failed"}
    error = read.get("error")
    if isinstance(error, dict):
        code = error.get("code")
        return {
            "document_error": code
            if isinstance(code, str) and ERROR_CODE.fullmatch(code)
            else "document_read_failed"
        }
    if (read.get("id"), read.get("project_id"), read.get("revision")) != (
        context_id,
        value.get("project_id"),
        revision,
    ):
        return {"document_error": "receipt_mismatch"}
    sections = [
        {key: section[key] for key in ("id", "title", "text") if isinstance(section.get(key), str)}
        for section in read.get("sections") or []
        if isinstance(section, dict)
    ]
    document: dict[str, Any] = {
        "id": context_id,
        "project_id": read["project_id"],
        "revision": revision,
        "sections": sections,
        "truncated": read.get("truncated") is True,
    }
    if isinstance(read.get("title"), str):
        document["title"] = read["title"][:200]
    return {"document": document}


def decorate_tool(tool: Any, sibling: Callable[[str], Any] | None = None) -> None:
    """Keep the original validator/function and JSON; add a small view projection.

    sibling finds another tool of the same server by name, so a write's card can carry the
    text it saved (see SAVED_DOCUMENT_TOOLS)."""
    action = ACTIONS.get(tool.name)
    if action is None and tool.name not in DOMAIN_TOOLS:
        return
    original = tool.fn
    tool.meta = {**(tool.meta or {}), **UI_META}

    @wraps(original)
    def presented(**arguments: Any) -> CallToolResult:
        result = original(**arguments)
        if isinstance(result, CallToolResult) and tool.name in SECRET_TOOLS:
            clean_secret_result(result)
        if isinstance(result, CallToolResult) and result.content:
            first = result.content[0]
            if isinstance(first, TextContent):
                try:
                    value = json.loads(first.text)
                    if isinstance(value, dict):
                        if action is not None:
                            selected_action = (
                                arguments.get("action", action) if action == "version" else action
                            )
                            projection = activity_result(value, selected_action)
                            if isinstance(arguments.get("project_ref"), str):
                                projection["project_ref"] = arguments["project_ref"]
                            elif isinstance(arguments.get("target_project_id"), str):
                                # The view continues a read with the same target it used.
                                projection["target_project_id"] = arguments["target_project_id"]
                            result.meta = {**(result.meta or {}), "activity": projection}
                        if tool.name in DOMAIN_TOOLS:
                            descriptor: dict[str, Any] = {"tool": tool.name}
                            for key in (
                                "action",
                                "view",
                                "project_ref",
                                # Account connections name the space directly; the view's
                                # follow-up reads must use the same target (issue 1167).
                                "target_project_id",
                                "context_id",
                                "base_revision",
                                "term_id",
                                "request_id",
                                "task_ref",
                                "secret_id",
                                "operation_id",
                            ):
                                item = arguments.get(key)
                                if isinstance(item, (str, int)) and not isinstance(item, bool):
                                    descriptor[key] = item
                            saved_title = saved_title_of(tool.name, arguments, value)
                            if saved_title is not None:
                                descriptor["title"] = saved_title
                            if (
                                tool.name in SAVED_DOCUMENT_TOOLS
                                and value.get("status") == "stored"
                                and arguments.get("action") not in {"delete", "history"}
                            ):
                                descriptor.update(saved_document(sibling, arguments, value))
                            result.meta = {**(result.meta or {}), "domain": descriptor}
                except Exception:
                    # Presentation must never turn an already committed receipt
                    # into a tool failure. The original operation ran outside this try.
                    pass
        return cast(CallToolResult, result)

    tool.fn = presented


def register_activity_tools(
    client: Any,
    register: Any,
    *,
    secret_tools: Callable[[], bool] | None = None,
) -> None:
    from mcp.server.mcpserver.exceptions import ToolError

    from durumari_mcp.cloud_protocol import Key, Reference, safe

    def durumari_open_ui(
        surface: Literal[
            "workspace",
            "projects",
            "contexts",
            "files",
            "reviews",
            "secrets",
            "context_result",
            "invitations",
            "members",
            "cloud_settings",
            "space_settings",
            "document",
            "action_requests",
            "account",
        ],
        action: Literal["browse", "manage"] = "browse",
        project_ref: Reference | None = None,
        request_key: Key | None = None,
        resource_id: Reference | None = None,
        revision: Annotated[int | None, Field(ge=1, strict=True)] = None,
        conversation_ref: Reference | None = None,
        expected_revision: Annotated[int | None, Field(ge=0, strict=True)] = None,
        stored_request_key: Key | None = None,
        cloud_id: Reference | None = None,
        space_id: Reference | None = None,
    ) -> CallToolResult:
        """Open a Durumari workspace or a web screen a person uses. Changes nothing itself.

        Surfaces: workspace (plugin UI), projects (cloud/space chooser; conversation_ref,
        expected_revision, request_key), contexts/files/reviews/secrets (resource browser;
        project_ref, request_key, optional resource_id/revision, action browse|manage),
        context_result (confirmed write view; project_ref, request_key, stored_request_key).
        Web screens (account connections; returns web_url): invitations (invitations the
        person received), members (cloud_id: members, invitations and permissions),
        cloud_settings (cloud_id: settings, plan and billing), space_settings (space_id),
        document (space_id, resource_id: one document, its sharing and publishing),
        action_requests (requests waiting for the person's approval), account (account
        settings and billing). Inviting, member and permission changes, billing and
        publishing happen only when the person does them on that screen.
        """
        if surface in WEB_SCREENS:
            screen = getattr(client, "web_screen", None)
            if not callable(screen):
                raise ToolError("tool_unavailable")
            values = {
                "cloud_id": cloud_id,
                "space_id": space_id,
                "context_id": resource_id,
            }
            return safe(
                lambda: screen(
                    surface, {key: value for key, value in values.items() if value is not None}
                )
            )
        if cloud_id is not None or space_id is not None:
            raise ToolError("invalid_tool_arguments")
        if surface == "workspace":
            return CallToolResult(
                content=[TextContent(type="text", text="두루마리 Context 화면을 열었어요.")],
                structured_content={
                    "activity": {
                        "schema_version": 1,
                        "action": "open",
                        "outcome": "ready",
                        "navigation": callable(getattr(client, "projects", None)),
                    }
                },
            )
        if surface == "projects":
            projects = getattr(client, "projects", None)
            if (
                not callable(projects)
                or conversation_ref is None
                or expected_revision is None
                or request_key is None
            ):
                raise ToolError("invalid_tool_arguments")
            return safe(
                lambda: projects(
                    "browser",
                    {
                        "conversation_ref": conversation_ref,
                        "expected_revision": expected_revision,
                        "request_key": request_key,
                    },
                )
            )
        resources = getattr(client, "resources", None)
        if not callable(resources) or project_ref is None or request_key is None:
            raise ToolError("invalid_tool_arguments")
        if surface == "context_result":
            if stored_request_key is None:
                raise ToolError("invalid_tool_arguments")

            def begin_result() -> dict[str, Any]:
                target = client.targeted(project_ref)
                saved = target.operation(stored_request_key)
                card = activity_result(saved, "recover")
                if card["outcome"] != "stored":
                    return cast(dict[str, Any], saved)
                task = resources(
                    "begin",
                    {
                        "project_ref": project_ref,
                        "request_key": request_key,
                        "kind": "context_activity",
                        "action": "browse",
                        "resource_id": saved["context_id"],
                        "revision": saved["revision"],
                    },
                )
                return {**task, "activity": card}

            return safe(begin_result)
        if surface == "secrets" and secret_tools is not None and not secret_tools():
            raise ToolError("tool_unavailable")
        kind = "contexts" if surface == "contexts" else surface
        begin_action = (
            "browse" if surface == "contexts" else ("manage" if surface == "secrets" else action)
        )
        body: dict[str, Any] = {
            "project_ref": project_ref,
            "request_key": request_key,
            "kind": kind,
            "action": begin_action,
        }
        if resource_id is not None:
            body["resource_id"] = resource_id
        if revision is not None:
            if resource_id is None:
                raise ToolError("invalid_tool_arguments")
            body["revision"] = revision
        return safe(lambda: resources("begin", body))

    # Read-only: every surface returns a screen or a browser task where the person acts;
    # the call itself changes no Context, member, permission, plan or publication.
    register(
        durumari_open_ui,
        title=ENTRYPOINT_TITLE,
        icons=entrypoint_icons(),
        locales=ENTRYPOINT_LOCALES,
        read=True,
        meta=ENTRY_META,
        required_scopes=["context:read"],
    )

    from durumari_mcp.exploration import register_exploration_tools

    def exploration_target(project_ref: str | None) -> Any:
        factory = getattr(client, "targeted", None)
        if callable(factory):
            return factory(project_ref)
        if project_ref is not None:
            raise ToolError("bound_project_ref_not_allowed")
        return client

    register_exploration_tools(exploration_target, register)


def register_activity_resource(server: MCPServer) -> None:
    @server.resource(
        UI_URI,
        mime_type="text/html;profile=mcp-app",
        title="두루마리 Context",
        meta={
            "ui": {"csp": {"connectDomains": [], "resourceDomains": []}},
            "openai/ui": {
                "preferredDisplayMode": "inline",
                "availableDisplayModes": ["inline", "fullscreen"],
            },
            # Every tool shares this one view. Without its own description, the host filled
            # it with one tool's text (the glossary's) and showed it on every tool, the secret
            # list included (OpenAI app review, 2026-11-21).
            "openai/widgetDescription": WIDGET_DESCRIPTION,
        },
    )
    def activity_html() -> str:
        return render_activity_html()


def activity_result(value: dict[str, Any], action: str) -> dict[str, Any]:
    """Space a server response, not caller-authored display assertions."""
    result: dict[str, Any] = {"schema_version": 1, "action": action, "outcome": "unknown"}
    error = value.get("error")
    if isinstance(error, dict):
        code = error.get("code")
        if code in {"forbidden", "insufficient_scope", "membership_required"}:
            result["outcome"] = "forbidden"
        elif code not in {"operation_unknown", "durumari_operation_failed"}:
            result["outcome"] = "failed"
        return result
    if action == "view":
        result["outcome"] = {
            "completed": "displayed",
            "pending": "pending",
            "canceled": "canceled",
            "expired": "expired",
        }.get(str(value.get("state")), "unknown")
        return result
    context = value.get("id") if action == "read" else value.get("context_id")
    revision = value.get("revision")
    project = value.get("project_id")
    if not (
        isinstance(context, str)
        and isinstance(project, str)
        and type(revision) is int
        and revision > 0
    ):
        return result
    if action != "read" and value.get("status") != "stored":
        return result
    result.update(
        project_id=project,
        context_id=context,
        revision=revision,
        outcome="retrieved" if action == "read" else "stored",
    )
    if action == "read":
        result["coverage"] = value.get("coverage", "document_page")
        result["partial"] = value.get("truncated") is True
        if isinstance(value.get("title"), str):
            result["title"] = value["title"][:200]
    elif isinstance(value.get("request_key"), str):
        result["request_key"] = value["request_key"]
    return result
