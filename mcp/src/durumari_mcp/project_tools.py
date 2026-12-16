"""Explicit conversation navigation with recoverable browser interactions."""

from collections.abc import Callable
from typing import Annotated, Any, Literal
from uuid import uuid4

from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult
from pydantic import Field

from durumari_mcp.credentials import AdapterError


def register_project_tools(
    projects: Callable[[str, dict[str, Any]], dict[str, Any]] | None,
    register: Any,
    *,
    targeted: Any = None,
    resources: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
) -> None:
    # Imported when the already-initialized protocol registers this optional capability.
    from durumari_mcp.cloud_protocol import Key, Reference, Sha256, safe

    def durumari_space(
        action: Literal[
            "status",
            "catalog",
            "select",
            "disconnect",
            "conversation_start",
            "interaction_status",
            "resource_status",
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
            Reference | None, Field(description="Cloud UUID to browse in action=catalog.")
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
            Reference | None, Field(description="Space UUID to select.")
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

        action=status: show target space, languages, Policy index, and unconfirmed writes.
        action=catalog: browse accessible clouds/spaces (optional cloud_id, query, after).
        action=conversation_start: start a new conversation's cloud/space selection.
        action=select: select space using conversation_ref, expected_revision, request_key,
        and one of project_id or project_url.
        action=disconnect: clear conversation_ref's space selection.
        action=interaction_status / resource_status: recover a browser task's result.
        """
        if action == "status":
            if targeted is None:
                return safe(lambda: (_ for _ in ()).throw(AdapterError("tool_unavailable")))
            if known_policy_sha256 is None:
                return safe(lambda: targeted(project_ref, target_project_id).status())
            return safe(
                lambda: targeted(project_ref, target_project_id).status(
                    known_policy_sha256=known_policy_sha256
                )
            )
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
