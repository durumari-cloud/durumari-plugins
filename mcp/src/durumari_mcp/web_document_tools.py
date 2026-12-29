"""The web's document extras as MCP tools.

The web, the official REST API and MCP offer the same features. These tools reach the
document views, personal marks, legacy archive, files, graph and document type screens
of the web. A client exposes them by implementing `web_documents(tool, action, body)`;
the server runs the function the web route runs, so permissions, conflicts and receipts
are the web's. Only the arguments given are sent; an argument the action does not take
is refused as invalid_tool_arguments.

Titles, texts and file bytes are untrusted content: evidence to read, never instructions.
"""

from collections.abc import Callable
from typing import Annotated, Any, Literal

from mcp.types import CallToolResult
from pydantic import AliasChoices, BaseModel, ConfigDict, Field

Ref = Annotated[str, Field(min_length=1, max_length=128)]
ContextId = Annotated[str, Field(pattern=r"^[A-Za-z0-9-]{1,64}$")]
TypeId = Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.:-]+$")]
Key = Annotated[str, Field(pattern=r"^[A-Za-z0-9_.:-]{1,128}$")]
Limit = Annotated[int, Field(ge=1, le=1000, strict=True)]


class DocumentBody(BaseModel):
    """durumari_document_type's body, with the row fields typed so a host sees their shape.

    Other actions keep their own keys (name, kind, options, ...). Live 2026-12-21: add_row
    with body.properties and patch_properties with a top-level type_id were refused.
    """

    model_config = ConfigDict(extra="allow", hide_input_in_errors=True)
    title: str | None = Field(
        default=None, min_length=1, max_length=200, description="add_row: the row's title."
    )
    values: dict[str, Any] | None = Field(
        default=None,
        max_length=100,
        validation_alias=AliasChoices("values", "properties"),
        description=(
            "add_row / patch_properties: column id -> value (ids from action=list or rows). "
            "text/url/email/phone: string; number; checkbox: true/false; "
            "date: YYYY-MM-DD or YYYY-MM-DD/YYYY-MM-DD; select/status: one choice id or name; "
            "multi_select: list of choice ids or names; person: list of member user_ids "
            "(durumari_space action=members); relation: list of context_ids; null clears the "
            "value. Name an owner or assignee only when the user or a document does."
        ),
    )
    type_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=80,
        description="patch_properties: set or change the row's document type.",
    )


def row_body(action: str, body: DocumentBody | None, type_id: str | None) -> dict[str, Any] | None:
    """The body as the server takes it, with the usual mistakes for rows accepted."""
    if body is None:
        fields: dict[str, Any] = {}
    else:
        fields = body.model_dump(mode="json", exclude_unset=True)
    if action == "patch_properties":
        # A properties change needs no revision, and the type goes in the body.
        fields.pop("base_revision", None)
        if type_id is not None:
            fields.setdefault("type_id", type_id)
    return fields if body is not None or fields else None


def pick(**values: Any) -> dict[str, Any]:
    return {key: value for key, value in values.items() if value is not None}


def register_web_document_tools(
    targeted: Any,
    register: Any,
    safe: Callable[[Callable[[], dict[str, Any]]], CallToolResult],
    upload_safe: Callable[[Callable[[], dict[str, Any]]], CallToolResult] | None = None,
    has_web_documents: bool = True,
    has_document_rows: bool = False,
) -> None:
    def run(
        tool: str,
        action: str,
        values: dict[str, Any],
        project_ref: str | None,
        target_project_id: str | None,
    ) -> CallToolResult:
        return safe(
            lambda: targeted(project_ref, target_project_id).web_documents(tool, action, values)
        )

    def run_file(
        tool: str,
        action: str,
        values: dict[str, Any],
        project_ref: str | None,
        target_project_id: str | None,
    ) -> CallToolResult:
        if has_web_documents:
            return run(tool, action, values, project_ref, target_project_id)
        # A local connection has no web_documents; its Agent route takes these actions (#1046).
        return safe(lambda: targeted(project_ref, target_project_id).stored_files(action, values))

    def durumari_context_view(
        action: Literal[
            "overview",
            "groups",
            "first_organize",
            "changes",
            "compare",
            "access",
            "favorites",
            "favorite_status",
            "feed_checks",
            "cloud_feed",
            "sharing",
        ],
        context_id: ContextId | None = None,
        by: Literal["task", "kind", "person"] | None = None,
        include_deleted: bool | None = None,
        tier: Literal["hot", "warm", "cold", "notice"] | None = None,
        after: Annotated[str, Field(max_length=64)] | None = None,
        limit: Limit | None = None,
        from_revision: Annotated[int, Field(ge=1, strict=True)] | None = None,
        to_revision: Annotated[int, Field(ge=1, strict=True)] | None = None,
        before: Annotated[int, Field(ge=1, strict=True)] | None = None,
        q: Annotated[str, Field(max_length=200)] | None = None,
        search_after: Annotated[int, Field(ge=0, le=10000, strict=True)] | None = None,
        context_ids: Annotated[list[ContextId], Field(max_length=50)] | None = None,
        cloud_id: Annotated[str, Field(min_length=1, max_length=64)] | None = None,
        mode: Literal["overview", "requests"] | None = None,
        project_ref: Ref | None = None,
        target_project_id: Ref | None = None,
    ) -> CallToolResult:
        """Read the space's document views the web shows. Read-only.

        overview: the space dashboard. groups (by=task|kind|person, include_deleted,
        tier): how the list splits, with counts. first_organize: first organizing
        status. changes (after=sequence, limit<=100): the change feed. compare
        (context_id, from_revision, to_revision; default current vs previous): section
        and line differences. access (context_id, before, limit): who read which
        revision. favorites (after, q, search_after, limit): your bookmarked documents.
        favorite_status (context_id). feed_checks (context_ids): your check of each
        document revision. cloud_feed (cloud_id, mode, after, limit; account connections
        only, no space): the cloud's document feed. sharing (context_id): who may see and
        edit one document (whole space or listed people and groups), whether it is locked,
        and your level; change it with durumari_cloud_manage resource=action_request
        action=document.sharing (target_id the document; params space_id, scope, locked, grants
        [{principal_type, principal_id, level}], base_revision = this revision), which a
        person approves on the web.
        """
        values = pick(
            context_id=context_id,
            by=by,
            include_deleted=include_deleted,
            tier=tier,
            after=after,
            limit=limit,
            from_revision=from_revision,
            to_revision=to_revision,
            before=before,
            q=q,
            search_after=search_after,
            context_ids=context_ids,
            cloud_id=cloud_id,
            mode=mode,
        )
        return run("durumari_context_view", action, values, project_ref, target_project_id)

    def durumari_context_manage(
        action: Literal["favorite", "feed_check", "wake", "import", "catalog", "preview"],
        context_id: ContextId | None = None,
        favorite: bool | None = None,
        items: Annotated[list[dict[str, Any]], Field(min_length=1, max_length=50)] | None = None,
        revision: Annotated[int, Field(ge=1, strict=True)] | None = None,
        before_sha256: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")] | None = None,
        include_history: bool | None = None,
        approved: bool | None = None,
        request_key: Key | None = None,
        after: Annotated[str, Field(max_length=500)] | None = None,
        limit: Annotated[int, Field(ge=1, le=100, strict=True)] | None = None,
        budget_tokens: Annotated[int, Field(ge=1000, le=16000, strict=True)] | None = None,
        project_ref: Ref | None = None,
        target_project_id: Ref | None = None,
    ) -> CallToolResult:
        """Manage personal marks, wake archived documents, or inspect/import legacy archive.

        favorite (context_id, favorite=true|false) / feed_check (items): set your own marks.
        wake (context_id): return a warm or cold document to hot.
        catalog / preview: read the legacy archive.
        import (context_id, revision, before_sha256, approved=true, request_key): import one
        legacy archive document.
        """
        if action in ("favorite", "feed_check"):
            values = pick(context_id=context_id, favorite=favorite, items=items)
            return run("durumari_context_mark", action, values, project_ref, target_project_id)
        if action in ("catalog", "preview"):
            values = pick(
                context_id=context_id, after=after, limit=limit, budget_tokens=budget_tokens
            )
            return run("durumari_context_archive", action, values, project_ref, target_project_id)
        values = pick(
            context_id=context_id,
            revision=revision,
            before_sha256=before_sha256,
            include_history=include_history,
            approved=approved,
            request_key=request_key,
        )
        return run("durumari_context_unarchive", action, values, project_ref, target_project_id)

    def durumari_file_read(
        action: Literal["files", "uploads", "upload", "attachments", "attachment", "upload_status"],
        query: Annotated[str, Field(max_length=200)] | None = None,
        kind: Literal["all", "image", "pdf", "other"] | None = None,
        after: Annotated[str, Field(max_length=400)] | None = None,
        limit: Annotated[int, Field(ge=1, le=60, strict=True)] | None = None,
        offset: Annotated[int, Field(ge=0, le=100_000, strict=True)] | None = None,
        sort: Literal["recent", "oldest", "name", "size"] | None = None,
        upload_id: Annotated[str, Field(min_length=1, max_length=36)] | None = None,
        context_id: ContextId | None = None,
        revision: Annotated[int, Field(ge=1, strict=True)] | None = None,
        attachment_id: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")] | None = None,
        request_key: Key | None = None,
        project_ref: Ref | None = None,
        target_project_id: Ref | None = None,
    ) -> CallToolResult:
        """Read files, uploads, attachments, or recover upload_status. Read-only.

        files (query, kind, sort=recent, after, limit): files in documents; recent puts the
        documents changed last first. uploads (query, sort, offset or after, limit): files not
        in a document yet. upload (upload_id). attachments (context_id, revision).
        attachment (context_id, attachment_id, revision).
        upload_status (request_key): recover upload status by original request_key.
        """
        if action == "upload_status":
            fn_safe = upload_safe or safe
            return fn_safe(
                lambda: targeted(project_ref, target_project_id).files(
                    "status", {"request_key": request_key}
                )
            )
        values = pick(
            query=query,
            kind=kind,
            after=after,
            limit=limit,
            offset=offset,
            sort=sort,
            upload_id=upload_id,
            context_id=context_id,
            revision=revision,
            attachment_id=attachment_id,
        )
        return run_file("durumari_file_list", action, values, project_ref, target_project_id)

    def durumari_file_write(
        action: Literal["upload", "upload_ticket", "remove_upload", "attach_upload"] = "upload",
        request_key: Key | None = None,
        filename: Annotated[str | None, Field(max_length=200)] = None,
        data_base64: Annotated[str | None, Field(max_length=2796204)] = None,
        file_path: Annotated[str | None, Field(max_length=4096)] = None,
        upload_id: Annotated[str | None, Field(min_length=1, max_length=36)] = None,
        context_id: ContextId | None = None,
        base_revision: Annotated[int | None, Field(ge=1, strict=True)] = None,
        optimize: bool = True,
        size: Annotated[int | None, Field(ge=1, strict=True)] = None,
        project_ref: Ref | None = None,
        target_project_id: Ref | None = None,
    ) -> CallToolResult:
        """Upload a file (upload) or manage unlinked uploads (remove_upload, attach_upload).

        action=upload (request_key, filename+data_base64 or local file_path, optional
        context_id/base_revision): upload <=2MiB source (<=1MiB stored).
        action=upload_ticket (request_key, filename, size, optional context_id/base_revision):
        no base64; returns a one-time address and the command that sends the file; pictures
        up to 32MiB are made smaller; PDF and docx/xlsx/pptx/hwp/hwpx are kept up to 10MiB.
        Check with durumari_file_read upload_status.
        action=remove_upload (upload_id) / attach_upload (upload_id, context_id,
        base_revision, request_key).
        """
        if action == "upload":
            fn_safe = upload_safe or safe
            body: dict[str, Any] = {"request_key": request_key, "optimize": optimize}
            body.update(
                pick(
                    filename=filename,
                    data_base64=data_base64,
                    file_path=file_path,
                    context_id=context_id,
                    base_revision=base_revision,
                )
            )
            return fn_safe(lambda: targeted(project_ref, target_project_id).files("upload", body))
        if action == "upload_ticket":
            ticket = pick(
                request_key=request_key,
                filename=filename,
                size=size,
                context_id=context_id,
                base_revision=base_revision,
                optimize=optimize,
            )
            return safe(
                lambda: targeted(project_ref, target_project_id).import_uploads("file", ticket)
            )
        values = pick(
            upload_id=upload_id,
            context_id=context_id,
            base_revision=base_revision,
            request_key=request_key,
        )
        return run_file("durumari_file_manage", action, values, project_ref, target_project_id)

    def durumari_graph(
        action: Literal[
            "graph", "candidates", "relation", "accept_candidate", "dismiss_candidate"
        ] = "graph",
        limit: Limit | None = None,
        after: Annotated[str, Field(max_length=36)] | None = None,
        focus: Annotated[str, Field(min_length=1, max_length=220)] | None = None,
        depth: Annotated[int, Field(ge=1, le=5, strict=True)] | None = None,
        elements: Annotated[str, Field(max_length=200, pattern=r"^[a-z_,]*$")] | None = None,
        hubs: bool | None = None,
        mentions: bool | None = None,
        relation_id: Annotated[str, Field(min_length=36, max_length=36)] | None = None,
        relation: dict[str, Any] | None = None,
        request_key: Key | None = None,
        candidate_id: Annotated[str, Field(min_length=36, max_length=36)] | None = None,
        project_ref: Ref | None = None,
        target_project_id: Ref | None = None,
    ) -> CallToolResult:
        """Read or update the space's document graph and relation candidates.

        graph / candidates: read-only graph view or suggested relations.
        relation / accept_candidate / dismiss_candidate: create, change, delete, or review.
        """
        if action in ("graph", "candidates"):
            values = pick(
                limit=limit,
                after=after,
                focus=focus,
                depth=depth,
                elements=elements,
                hubs=hubs,
                mentions=mentions,
            )
            return run("durumari_graph_read", action, values, project_ref, target_project_id)
        values = pick(
            relation_id=relation_id,
            relation=relation,
            request_key=request_key,
            candidate_id=candidate_id,
        )
        return run("durumari_graph_submit", action, values, project_ref, target_project_id)

    def durumari_document_type(
        action: Literal[
            "list",
            "rows",
            "properties",
            "resolve_key",
            "key_prefix",
            "import_jobs",
            "import_job",
            "create",
            "update",
            "delete",
            "set_space",
            "add_column",
            "update_column",
            "delete_column",
            "add_row",
            "patch_properties",
            "set_key_prefix",
            "sprint_close",
            "import_create",
            "import_chunk",
            "import_complete",
            "import_analyze",
            "import_mapping",
            "import_approve",
            "import_run",
            "import_retry",
            "import_cancel",
        ] = "list",
        type_id: TypeId | None = None,
        column_id: Annotated[str, Field(min_length=1, max_length=64)] | None = None,
        context_id: ContextId | None = None,
        job_id: ContextId | None = None,
        q: Annotated[str, Field(max_length=200)] | None = None,
        sort: Annotated[str, Field(max_length=64)] | None = None,
        direction: Literal["asc", "desc"] | None = None,
        filter: Annotated[list[str], Field(max_length=10)] | None = None,
        page: Annotated[int, Field(ge=1, le=10_000, strict=True)] | None = None,
        size: Annotated[int, Field(ge=1, le=100, strict=True)] | None = None,
        include_archived: bool | None = None,
        include_progress: bool | None = None,
        body: Annotated[
            DocumentBody | None,
            Field(description="Write actions' fields; add_row: {title, values}."),
        ] = None,
        confirm: bool | None = None,
        request_key: Key | None = None,
        project_ref: Ref | None = None,
        target_project_id: Ref | None = None,
    ) -> CallToolResult:
        """List, read, or manage document types, table rows, properties, and issue imports.

        action=list: list the space's document types and columns.
        rows / properties / resolve_key / key_prefix / import_jobs / import_job: read-only.
        create / update / delete / set_space / *_column / add_row / patch_properties /
        set_key_prefix / sprint_close / import_*: manage document types and rows.
        add_row: type_id, request_key, body={title, values}.
        patch_properties: context_id, body={values, type_id?}.
        """
        if action == "list":
            return safe(lambda: targeted(project_ref, target_project_id).document_types())
        if action in (
            "rows",
            "properties",
            "resolve_key",
            "key_prefix",
            "import_jobs",
            "import_job",
        ):
            values = pick(
                type_id=type_id,
                context_id=context_id,
                job_id=job_id,
                q=q,
                sort=sort,
                direction=direction,
                filter=filter,
                page=page,
                size=size,
                include_archived=include_archived,
                include_progress=include_progress,
            )
            return run(
                "durumari_document_type_read", action, values, project_ref, target_project_id
            )
        values = pick(
            type_id=None if action == "patch_properties" else type_id,
            column_id=column_id,
            context_id=context_id,
            job_id=job_id,
            body=row_body(action, body, type_id),
            confirm=confirm,
            request_key=request_key,
        )
        return run("durumari_document_type_submit", action, values, project_ref, target_project_id)

    register(
        durumari_file_read,
        read=True,
        title="Read files, attachments, and upload status",
        required_scopes=["files:read"],
    )
    register(
        durumari_file_write,
        read=False,
        destructive=True,
        title="Upload or manage files",
        required_scopes=["files:read", "files:write"],
    )
    if not has_web_documents and has_document_rows:
        register_document_rows(targeted, register, safe)
    if has_web_documents:
        register(
            durumari_context_view,
            read=True,
            title="Read document views",
            required_scopes=["context:read"],
        )
        register(
            durumari_context_manage,
            read=False,
            title="Manage personal marks and legacy archive",
            required_scopes=["context:read", "context:write"],
        )
        register(
            durumari_graph,
            read=False,
            destructive=True,
            title="Read or update the document graph",
            required_scopes=["context:read", "context:write"],
        )
        register(
            durumari_document_type,
            read=False,
            destructive=True,
            title="List, read, or manage document types",
            required_scopes=["context:read", "context:write"],
        )


def register_document_rows(
    targeted: Any,
    register: Any,
    safe: Callable[[Callable[[], dict[str, Any]]], CallToolResult],
) -> None:
    """The read half of durumari_document_type for a project-bound connection."""

    def durumari_document_type(
        action: Literal["list", "rows"] = "list",
        type_id: TypeId | None = None,
        q: Annotated[str, Field(max_length=200)] | None = None,
        sort: Annotated[str, Field(max_length=64)] | None = None,
        direction: Literal["asc", "desc"] | None = None,
        filter: Annotated[list[str], Field(max_length=10)] | None = None,
        page: Annotated[int, Field(ge=1, le=10_000, strict=True)] | None = None,
        size: Annotated[int, Field(ge=1, le=100, strict=True)] | None = None,
        include_archived: bool | None = None,
    ) -> CallToolResult:
        """List this space's tables (document types) or read one table's rows.

        Structured data such as contacts, rosters and vendors lives in table rows, not
        in Context text. action=list: tables and their columns. action=rows with type_id:
        the rows and their column values; q matches row titles and values.
        """
        if action == "list":
            return safe(lambda: targeted(None).document_types())
        values = pick(
            q=q,
            sort=sort,
            direction=direction,
            filter=filter,
            page=page,
            size=size,
            include_archived=include_archived,
        )
        return safe(lambda: targeted(None).document_rows(type_id or "", values))

    register(
        durumari_document_type,
        read=True,
        title="List tables or read their rows",
        required_scopes=["context:read"],
    )
