"""Local import tools: find candidates on this device, then hand them to the browser.

Only the local stdio server registers these (the remote server cannot read a device).
`durumari_local_import_sources` lists places and file counts without opening any file,
so the agent can ask the person which ones to read. `durumari_local_import_prepare`
reads only the approved places, distills decision, work-log and document drafts,
encrypts them for one import task and returns the browser address. Nothing is saved
until the person picks drafts there and confirms (durumari#352).

`durumari_notion_import_prepare` takes pages the agent already read with its own Notion
MCP and hands them over the same way, in the shape of the Notion converter (durumari#392).
A remote connector (claude.ai, ChatGPT) has no device, so the server lists the same tool
with the same input and seals there instead (`register_server_notion_tool`, durumari#404).
"""

from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any, Literal

from mcp.types import CallToolResult
from pydantic import BaseModel, ConfigDict, Field

from durumari_mcp.credentials import AdapterError

TOOLS = (
    "durumari_local_import_sources",
    "durumari_local_import_prepare",
    "durumari_notion_import_prepare",
)
Source = Literal["claude_code", "codex", "gemini", "grok"]
PathText = Annotated[str, Field(min_length=1, max_length=1024)]
Days = Annotated[int, Field(ge=1, le=90, strict=True)]
FRAGMENT = "#import-key="
NotionRef = Annotated[str, Field(min_length=1, max_length=300)]
PropertyKind = Literal[
    "text", "number", "checkbox", "date", "select", "multi_select", "status", "person",
    "url", "email", "phone", "relation",
]  # fmt: skip
ShortText = Annotated[str, Field(max_length=2000)]


class NotionProperty(BaseModel):
    """One property value as the Notion converter types it."""

    model_config = ConfigDict(extra="forbid")
    kind: PropertyKind
    value: ShortText | int | float | bool | Annotated[list[ShortText], Field(max_length=50)]


class NotionPage(BaseModel):
    """A page (or a database row) the agent read with its Notion MCP."""

    model_config = ConfigDict(extra="forbid")
    id: NotionRef = Field(description="Page ID or page URL from the Notion MCP.")
    title: Annotated[str, Field(min_length=1, max_length=200)]
    body: Annotated[str, Field(max_length=100_000)] = Field(
        default="", description="Page content as Markdown, without the property block."
    )
    parent: NotionRef | None = Field(default=None, description="Parent page ID or URL.")
    database: NotionRef | None = Field(
        default=None, description="ID of the database (data source) this row belongs to."
    )
    properties: Annotated[
        dict[Annotated[str, Field(max_length=100)], NotionProperty], Field(max_length=60)
    ] = Field(default_factory=dict)


class NotionDatabase(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: NotionRef = Field(description="Database or data source ID, URL or collection:// address.")
    title: Annotated[str, Field(min_length=1, max_length=200)]
    parent: NotionRef | None = None


def approved_folder(value: str) -> Path:
    """An existing folder that is narrower than the home folder or the disk root."""
    path = Path(value).expanduser()
    try:
        path = path.resolve(strict=True)
    except (OSError, RuntimeError):
        raise AdapterError("local_import_folder_missing") from None
    if not path.is_dir() or path in {Path.home().resolve(), Path(path.anchor)}:
        raise AdapterError("local_import_folder_too_broad")
    return path


def prepare(
    resources: Callable[[str, dict[str, Any]], dict[str, Any]],
    *,
    project_ref: str,
    request_key: str,
    sources: list[str],
    since_days: int = 14,
    vault_paths: list[str] | None = None,
    folder_paths: list[str] | None = None,
    session_folder: str | None = None,
    home: Path | None = None,
) -> dict[str, Any]:
    from durumari_mcp.local_import import bundle

    vaults = [approved_folder(path) for path in vault_paths or []]
    folders = [approved_folder(path) for path in folder_paths or []]
    within = approved_folder(session_folder) if session_folder else None
    collected = bundle.collect(
        sources, since_days, vaults, folders, session_folder=within, home=home
    )
    summary = collected.summary()
    if not collected.drafts:
        return {
            "status": "nothing_found",
            "summary": summary,
            "next": "Nothing to import here. Offer a longer period or another folder.",
        }
    task = resources(
        "begin",
        {
            "project_ref": project_ref,
            "request_key": request_key,
            "kind": "import",
            "action": "manage",
        },
    )
    task_ref, url = task.get("task_ref"), task.get("browser_url")
    if not isinstance(task_ref, str) or not isinstance(url, str):
        raise AdapterError("local_import_task_unavailable")
    upload, key = bundle.seal(bundle.source_for(collected.drafts), task_ref)
    resources("stage", upload)
    return {
        "status": "ready_for_review",
        "task_ref": task_ref,
        "expires_at": task.get("expires_at"),
        # The key is in the fragment, which browsers never send to the server.
        "browser_url": url + FRAGMENT + key,
        "summary": summary,
        "next": (
            "Tell the person what was found (decisions, work logs, documents; the counts and "
            "a few titles), then ask them to open browser_url, pick what to keep and confirm. "
            "Nothing is saved before that. Afterwards call durumari_resource_status with "
            "task_ref for the created Context IDs."
        ),
    }


def prepare_notion(
    resources: Callable[[str, dict[str, Any]], dict[str, Any]],
    *,
    project_ref: str,
    request_key: str,
    pages: list[dict[str, Any]],
    databases: list[dict[str, Any]],
) -> dict[str, Any]:
    from durumari_mcp.local_import import bundle, notion

    prepared = notion.prepare(pages, databases)
    summary = prepared.summary()
    if not prepared.pages:
        return {
            "status": "nothing_found",
            "summary": summary,
            "next": "No page could be handed over. Check the page IDs and titles, or fewer pages.",
        }
    task = resources(
        "begin",
        {
            "project_ref": project_ref,
            "request_key": request_key,
            "kind": "import",
            "action": "manage",
        },
    )
    task_ref, url = task.get("task_ref"), task.get("browser_url")
    if not isinstance(task_ref, str) or not isinstance(url, str):
        raise AdapterError("local_import_task_unavailable")
    upload, key = bundle.seal(notion.source_for(prepared), task_ref)
    resources("stage", upload)
    return {
        "status": "ready_for_review",
        "task_ref": task_ref,
        "expires_at": task.get("expires_at"),
        # The key is in the fragment, which browsers never send to the server.
        "browser_url": url + FRAGMENT + key,
        "summary": summary,
        "next": (
            "Tell the person how many pages and databases were handed over (and what was "
            "left out), then ask them to open browser_url, choose a document type per "
            "database, pick pages and confirm. Nothing is saved before that; pages imported "
            "earlier are skipped. Afterwards call durumari_resource_status with task_ref."
        ),
    }


NotionRun = Callable[[str, str, list[dict[str, Any]], list[dict[str, Any]]], dict[str, Any]]


def notion_tool(run: NotionRun) -> Callable[..., CallToolResult]:
    """`durumari_notion_import_prepare` with one name, input and description everywhere.

    `run` seals on this device (local stdio) or asks the server to seal (remote connector).
    """
    from durumari_mcp.cloud_protocol import Key, Reference, safe

    def durumari_notion_import_prepare(
        project_ref: Reference,
        request_key: Key,
        approved_by_person: Literal[True],
        pages: Annotated[list[NotionPage], Field(min_length=1, max_length=50)],
        databases: Annotated[list[NotionDatabase], Field(max_length=50)] = [],  # noqa: B006
    ) -> CallToolResult:
        """Hand Notion pages this agent read with its Notion MCP or connector to a review.

        Use when this agent has a Notion MCP or connector and the person asked to bring
        named Notion pages or databases into Durumari: fetch them with it first, then pass
        each page with its Notion ID, title, Markdown body, parent, database and typed
        properties (relation values are page IDs). Pages become the same items as a Notion
        export, so the person chooses a document type per database, and pages imported
        before by any path are skipped. Secret-looking pages are dropped. Sources are not
        changed. Nothing is saved until the person confirms at browser_url.
        """
        return safe(
            lambda: run(
                project_ref,
                request_key,
                [page.model_dump() for page in pages],
                [database.model_dump() for database in databases],
            )
        )

    return durumari_notion_import_prepare


NOTION_TITLE = "Hand Notion MCP pages to an import review"
NOTION_SCOPES = ["context:read", "context:write"]


def register_server_notion_tool(
    resources: Callable[[str, dict[str, Any]], dict[str, Any]], register: Any
) -> None:
    """The remote connector's `durumari_notion_import_prepare` (durumari#404).

    Same name, input and result as the local tool. The server checks and seals the pages
    for one import task and returns the key only in browser_url's fragment; it keeps
    neither the key nor the page text.
    """
    tool = notion_tool(
        lambda project_ref, request_key, pages, databases: resources(
            "notion_prepare",
            {
                "project_ref": project_ref,
                "request_key": request_key,
                "approved_by_person": True,
                "pages": pages,
                "databases": databases,
            },
        )
    )
    register(tool, title=NOTION_TITLE, read=False, idempotent=False, required_scopes=NOTION_SCOPES)


def register_local_import_tools(
    resources: Callable[[str, dict[str, Any]], dict[str, Any]], register: Any
) -> None:
    from durumari_mcp.cloud_protocol import Key, Reference, safe
    from durumari_mcp.local_import import bundle

    def durumari_local_import_sources(
        since_days: Days = 14,
        folder_paths: Annotated[list[PathText], Field(max_length=5)] = [],  # noqa: B006
    ) -> CallToolResult:
        """List places on this device with candidate material, without reading any file.

        Shows Claude Code, Codex, Gemini CLI and Grok session folders with the number of
        sessions changed in the period, Obsidian vaults the Obsidian app knows, and the
        given code folders with their document count. Show this list to the person and
        ask which places to read; then call durumari_local_import_prepare with only those.
        """

        def run() -> dict[str, Any]:
            folders = [approved_folder(path) for path in folder_paths]
            result = bundle.discover(since_days, folders)
            result["next"] = (
                "Nothing was read yet. Ask the person which of these places to read, "
                "then call durumari_local_import_prepare with approved_by_person=true."
            )
            return result

        return safe(run)

    def durumari_local_import_prepare(
        project_ref: Reference,
        request_key: Key,
        approved_by_person: Literal[True],
        sources: Annotated[list[Source], Field(max_length=4)] = [],  # noqa: B006
        since_days: Days = 14,
        vault_paths: Annotated[list[PathText], Field(max_length=3)] = [],  # noqa: B006
        folder_paths: Annotated[list[PathText], Field(max_length=3)] = [],  # noqa: B006
        session_folder: PathText | None = None,
    ) -> CallToolResult:
        """Find decisions, unfinished work and documents in places the person approved.

        Reads only the listed session tools, vaults and folders (session_folder keeps
        sessions whose working folder is inside it). Sessions yield answered questions,
        approved plans, unfinished plans and explicit "Decision:" lines with their
        origin; no transcript leaves the device. Secret-looking lines and .env files are
        dropped. The drafts are encrypted for a new import task; the returned
        browser_url carries the key. The person picks and confirms there; nothing is
        saved before. Pending is not completion: check durumari_resource_status.
        """
        return safe(
            lambda: prepare(
                resources,
                project_ref=project_ref,
                request_key=request_key,
                sources=list(sources),
                since_days=since_days,
                vault_paths=list(vault_paths),
                folder_paths=list(folder_paths),
                session_folder=session_folder,
            )
        )

    durumari_notion_import_prepare = notion_tool(
        lambda project_ref, request_key, pages, databases: prepare_notion(
            resources,
            project_ref=project_ref,
            request_key=request_key,
            pages=pages,
            databases=databases,
        )
    )

    register(
        durumari_local_import_sources,
        title="List local material to import",
        read=True,
        required_scopes=[],
    )
    register(
        durumari_local_import_prepare,
        title="Prepare local candidates for import",
        read=False,
        idempotent=False,
        required_scopes=["context:read", "context:write"],
    )
    register(
        durumari_notion_import_prepare,
        title=NOTION_TITLE,
        read=False,
        idempotent=False,
        required_scopes=NOTION_SCOPES,
    )
