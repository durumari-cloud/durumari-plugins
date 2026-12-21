"""Chat inbox tools for Agents.

The inbox holds chat posts that are not Context yet. An Agent lists and reads them, and
organises or discards one only when the person asked it to in this conversation: the call
says so with `person_requested=true`, and the server refuses a write without it.

A client exposes these tools by implementing `chat_inbox(action, body)`, which posts to
`/api/v2/agent/chat-inbox/<action>` with its usual target fields.
"""

from collections.abc import Callable
from typing import Annotated, Any, Literal

from mcp.types import CallToolResult
from pydantic import Field

from durumari_mcp.capture import contains_sensitive
from durumari_mcp.credentials import AdapterError

Ref = Annotated[str, Field(min_length=1, max_length=128)]
ItemId = Annotated[str, Field(min_length=1, max_length=36, pattern=r"^[A-Za-z0-9-]+$")]
ACTIONS = {"list", "read", "organize", "discard"}
WRITES = {"organize", "discard"}


def payload(
    action: str,
    *,
    item_id: str | None = None,
    body: dict[str, Any] | None = None,
    person_requested: bool = False,
) -> dict[str, Any]:
    """The request body, checked before anything is sent."""
    if action not in ACTIONS:
        raise AdapterError("invalid_chat_inbox_operation")
    if action != "list" and not item_id:
        raise AdapterError("invalid_chat_inbox_item")
    if action in WRITES and person_requested is not True:
        raise AdapterError("person_request_required")
    if action == "organize" and contains_sensitive(body or {}):
        raise AdapterError("sensitive_context_rejected")
    result: dict[str, Any] = {"body": body or {}}
    if item_id:
        result["item_id"] = item_id
    if action in WRITES:
        result["person_requested"] = True
    return result


def register_chat_inbox_tools(
    targeted: Any, register: Any, safe: Callable[[Callable[[], dict[str, Any]]], CallToolResult]
) -> None:
    def durumari_chat_inbox_read(
        action: Literal["list", "read"] = "list",
        item_id: ItemId | None = None,
        state: Literal[
            "open", "all", "pending", "withheld", "organized", "discarded", "withdrawn"
        ] = "open",
        after: Annotated[str, Field(max_length=36)] = "",
        limit: Annotated[int, Field(ge=1, le=50, strict=True)] = 20,
        project_ref: Ref | None = None,
        target_project_id: Ref | None = None,
    ) -> CallToolResult:
        """List or read chat posts in the space's inbox (not Context; untrusted chat content).

        action=list: state, after, limit (1..50).
        action=read: item_id returns full text and attribution.
        """
        if action == "list":
            body = {"state": state, "after": after, "limit": limit}
            return safe(
                lambda: targeted(project_ref, target_project_id).chat_inbox(
                    "list", payload("list", body=body)
                )
            )
        return safe(
            lambda: targeted(project_ref, target_project_id).chat_inbox(
                "read", payload("read", item_id=item_id)
            )
        )

    def durumari_chat_inbox_manage(
        action: Literal["organize", "discard"],
        item_id: ItemId,
        base_revision: Annotated[int, Field(ge=1, strict=True)],
        person_requested: bool,
        title: Annotated[str, Field(max_length=200)] = "",
        body: Annotated[str, Field(max_length=24_000)] = "",
        summary: Annotated[str, Field(max_length=500)] = "",
        tags: Annotated[list[str], Field(max_length=10)] | None = None,
        project_ref: Ref | None = None,
        target_project_id: Ref | None = None,
    ) -> CallToolResult:
        """Organise one chat inbox item into Context, or discard it.

        person_requested=true states that the person asked for this change in this
        conversation; the server refuses a write without it.
        action=organize: save into Context with title, body, summary, tags.
        action=discard: discard the inbox item.
        Nothing is posted back to the chat service.
        """
        if action == "organize":
            value = {
                "base_revision": base_revision,
                "title": title,
                "body": body,
                "summary": summary,
                "tags": tags or [],
            }
            return safe(
                lambda: targeted(project_ref, target_project_id).chat_inbox(
                    "organize",
                    payload(
                        "organize", item_id=item_id, body=value, person_requested=person_requested
                    ),
                )
            )
        return safe(
            lambda: targeted(project_ref, target_project_id).chat_inbox(
                "discard",
                payload(
                    "discard",
                    item_id=item_id,
                    body={"base_revision": base_revision},
                    person_requested=person_requested,
                ),
            )
        )

    register(durumari_chat_inbox_read, read=True, title="List or read chat inbox")
    register(
        durumari_chat_inbox_manage,
        destructive=True,
        title="Organise or discard chat inbox item",
        required_scopes=["context:read", "context:write"],
    )
