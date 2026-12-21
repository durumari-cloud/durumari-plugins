"""Selected-source migration through a human browser task, the same for every host.

`durumari_context_import` has two actions. `browser` only opens an import task bound to
the conversation's project_ref: the person supplies and selects the source text or export
files in the browser, and the model never sends source bodies here. `notion_prepare` takes
Notion pages the agent already read with its own Notion MCP and hands them to the same kind
of task, in the shape of the Notion converter (durumari#392). A local stdio server seals
them on this device; a remote connector (claude.ai, ChatGPT) has no device, so the server
seals them instead (durumari#404). Both wait for the person to confirm in the browser;
nothing is saved, published or shared before that. Created Context IDs, revisions and
source hashes come back through durumari_space action=resource_status.
"""

from collections.abc import Callable
from typing import Annotated, Any, Literal

from mcp.types import CallToolResult
from pydantic import Field

from durumari_mcp.local_import_tools import NotionDatabase, NotionPage

TOOLS = ("durumari_context_import",)
SCOPES = ["context:read", "context:write"]
TITLE = "Import selected source material for a person's review"
Reference = Annotated[
    str,
    Field(
        min_length=36,
        max_length=36,
        pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    ),
]
NotionRun = Callable[[str, str, list[dict[str, Any]], list[dict[str, Any]]], dict[str, Any]]


def register_import_tools(
    resources: Callable[[str, dict[str, Any]], dict[str, Any]],
    register: Any,
    *,
    local: bool = False,
) -> None:
    """`local` seals Notion pages on this device (stdio); otherwise the server seals them."""
    from mcp.server.mcpserver.exceptions import ToolError

    from durumari_mcp.cloud_protocol import Key, safe

    def notion(
        project_ref: str,
        request_key: str,
        pages: list[dict[str, Any]],
        databases: list[dict[str, Any]],
    ) -> dict[str, Any]:
        if local:
            from durumari_mcp.local_import_tools import prepare_notion

            return prepare_notion(
                resources,
                project_ref=project_ref,
                request_key=request_key,
                pages=pages,
                databases=databases,
            )
        return resources(
            "notion_prepare",
            {
                "project_ref": project_ref,
                "request_key": request_key,
                "approved_by_person": True,
                "pages": pages,
                "databases": databases,
            },
        )

    def durumari_context_import(
        project_ref: Reference,
        request_key: Key,
        action: Literal["browser", "notion_prepare"] = "browser",
        approved_by_person: Literal[True] | None = None,
        pages: Annotated[list[NotionPage], Field(min_length=1, max_length=50)] | None = None,
        databases: Annotated[list[NotionDatabase], Field(max_length=50)] | None = None,
    ) -> CallToolResult:
        """Import selected source material into a space through a person's browser review.

        browser (default): opens an import task where the person supplies and selects
        source text or export files; this does not retrieve a host's inaccessible chat
        history. notion_prepare (approved_by_person=true, pages, optional databases):
        takes the content of Notion pages the person asked to bring in (each page's Notion
        ID, title, Markdown body, parent, database and typed properties; relation values
        are page IDs) and hands them to an import task in the shape of a Notion export, so
        the person chooses a document type per database. Secret-looking pages are dropped
        and pages imported before by any path are skipped. Sources remain intact and this
        does not contact Notion. Both return browser_url; nothing is saved, published or
        shared until the person confirms there. The result's task_ref identifies the task;
        a pending task is not a completed import.
        """
        if action == "browser":
            if approved_by_person is not None or pages is not None or databases is not None:
                raise ToolError("invalid_tool_arguments")
            body = {
                "project_ref": project_ref,
                "request_key": request_key,
                "kind": "import",
                "action": "manage",
            }
            return safe(lambda: resources("begin", body))
        if approved_by_person is not True or not pages:
            raise ToolError("invalid_tool_arguments")
        page_rows = [page.model_dump() for page in pages]
        database_rows = [database.model_dump() for database in databases or []]
        return safe(lambda: notion(project_ref, request_key, page_rows, database_rows))

    register(
        durumari_context_import,
        title=TITLE,
        read=False,
        # A Notion handover seals a new key each time; a browser task replays its key.
        idempotent=False,
        required_scopes=SCOPES,
    )
