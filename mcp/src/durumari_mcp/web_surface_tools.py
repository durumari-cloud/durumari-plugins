"""Web-only features on MCP: public pages and web publication, document
references, project pages, Skill packages, and vault/account metadata.

A client exposes them by implementing `web_surfaces(tool, action, body)`; the official REST
API calls the same operation. Publishing, unpublishing, reissuing or re-addressing a public
page, a space's or document's web publication, and sharing a document into another space
only record an execution request: the answer is `human_approval_required` with the
`approval_url` where a person approves it on the web. Vault and account changes need the
person's password on the web: `durumari_secret_admin` returns that screen's link and never
a value.
"""

from collections.abc import Callable
from typing import Annotated, Any, Literal

from mcp.types import CallToolResult
from pydantic import Field

Id = Annotated[str, Field(min_length=36, max_length=36, pattern=r"^[0-9a-f-]{36}$")]
ContextId = Annotated[str, Field(pattern=r"^[A-Za-z0-9-]{1,64}$")]
Key = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_.:-]+$")]
After = Annotated[str, Field(max_length=36)]
Limit = Annotated[int, Field(ge=1, le=200)]
Revision = Annotated[int, Field(ge=1)]
Generation = Annotated[int, Field(ge=0)]

PUBLICATION_ACTIONS = Literal[
    "page_status",
    "space_preview",
    "document_preview",
    "cloud_address",
    "document_address",
    "page_pin",
    "publish",
    "unpublish",
    "reissue",
    "follow",
    "space_publish",
    "document_publish",
    "cloud_address_change",
    "document_address_change",
]
TOOLS = (
    "durumari_web_publication",
    "durumari_context_reference",
    "durumari_space_page",
    "durumari_folder_sync",
    "durumari_mail_gateway",
    "durumari_secret_admin",
)


def register_web_surface_tools(
    web_surfaces: Callable[[str, str, dict[str, Any]], dict[str, Any]],
    register: Any,
    safe: Callable[[Callable[[], dict[str, Any]]], CallToolResult],
) -> None:
    def call(tool: str, action: str, body: dict[str, Any]) -> CallToolResult:
        clean = {key: value for key, value in body.items() if value is not None}
        return safe(lambda: web_surfaces(tool, action, clean))

    def durumari_web_publication(
        action: PUBLICATION_ACTIONS,
        context_id: ContextId | None = None,
        cloud_id: Id | None = None,
        target_project_id: Id | None = None,
        request_key: Key | None = None,
        base_revision: Revision | None = None,
        generation: Generation | None = None,
        params: dict[str, Any] | None = None,
        public: bool | None = None,
        indexable: bool | None = None,
        visibility: Literal["inherit", "private", "public"] | None = None,
        mode: Literal["latest", "snapshot"] | None = None,
        revision: Revision | None = None,
        expose_history: bool | None = None,
        include_assets: bool | None = None,
        include_related: bool | None = None,
        after: After | None = None,
        limit: Limit | None = None,
    ) -> CallToolResult:
        """Read or change how a space and its documents are published on the web.

        Reads: page_status (a document's public page; context_id), space_preview,
        document_preview (visibility, mode, revision, ...), cloud_address (cloud_id),
        document_address. page_pin returns a following public page to a snapshot
        (base_revision, generation from page_status).
        Person-approved (nothing runs here; answers human_approval_required with
        approval_url): publish, unpublish, reissue, follow (base_revision, generation),
        space_publish (params: generation, preview_digest, public, indexable),
        document_publish (params: generation, base_revision, preview_digest and the
        preview's options), cloud_address_change / document_address_change (params:
        generation, slug). Give request_key; reuse it after an unclear reply.
        """
        return call(
            "durumari_web_publication",
            action,
            {
                "context_id": context_id,
                "cloud_id": cloud_id,
                "target_project_id": target_project_id,
                "request_key": request_key,
                "base_revision": base_revision,
                "generation": generation,
                "params": params,
                "public": public,
                "indexable": indexable,
                "visibility": visibility,
                "mode": mode,
                "revision": revision,
                "expose_history": expose_history,
                "include_assets": include_assets,
                "include_related": include_related,
                "after": after,
                "limit": limit,
            },
        )

    def durumari_context_reference(
        action: Literal["list", "read", "outgoing", "share", "change", "decide"],
        context_id: ContextId | None = None,
        target_project_id: Id | None = None,
        reference_id: Id | None = None,
        revision: Revision | None = None,
        request_key: Key | None = None,
        params: dict[str, Any] | None = None,
        after: After | None = None,
        limit: Limit | None = None,
    ) -> CallToolResult:
        """Documents shared between spaces (references). list: the space's shared-in
        documents; read: one shared-in document (revision); outgoing: one share you made
        (reference_id). Person-approved, nothing runs here (human_approval_required):
        share (params: target_space_id, rights, target_generation), change (params:
        reference_id, generation, rights or null to revoke), decide (params: generation,
        source_generation, accept). Give request_key.
        """
        return call(
            "durumari_context_reference",
            action,
            {
                "context_id": context_id,
                "target_project_id": target_project_id,
                "reference_id": reference_id,
                "revision": revision,
                "request_key": request_key,
                "params": params,
                "after": after,
                "limit": limit,
            },
        )

    def durumari_space_page(
        action: Literal["list", "read", "create", "edit"],
        target_project_id: Id | None = None,
        page_id: Id | None = None,
        request_key: Key | None = None,
        page: dict[str, Any] | None = None,
        after: After | None = None,
    ) -> CallToolResult:
        """A space's pages: a summary Context over linked Context. create (page: title,
        parent_id, context_ids) and edit (page: base_version, base_summary_revision and the
        changes) take request_key; the same key replays the first result."""
        return call(
            "durumari_space_page",
            action,
            {
                "target_project_id": target_project_id,
                "page_id": page_id,
                "request_key": request_key,
                "page": page,
                "after": after,
            },
        )

    def durumari_secret_admin(
        action: Literal[
            "capabilities",
            "access_history",
            "policy",
            "groups",
            "resource_grants",
            "account_grants",
            "accounts",
            "account",
            "change",
        ],
        target_project_id: Id | None = None,
        secret_id: Id | None = None,
        account_id: Id | None = None,
        limit: Limit | None = None,
        before: Annotated[str, Field(max_length=100)] | None = None,
        change: Literal[
            "secret_metadata",
            "file_metadata",
            "secret_grants",
            "policy",
            "group_create",
            "group_update",
            "group_delete",
            "resource_grants",
            "account_grants",
            "account",
        ]
        | None = None,
    ) -> CallToolResult:
        """Vault and account metadata, never a value: capabilities, access_history
        (secret_id), policy, groups, resource_grants, account_grants, accounts, account
        (account_id). change returns the vault screen's web_url where the person makes that
        change after entering their password; nothing changes here."""
        return call(
            "durumari_secret_admin",
            action,
            {
                "target_project_id": target_project_id,
                "secret_id": secret_id,
                "account_id": account_id,
                "limit": limit,
                "before": before,
                "change": change,
            },
        )

    def durumari_folder_sync(
        action: Literal["list", "get", "create", "update", "delete", "items", "run"],
        target_project_id: Id | None = None,
        config_id: Id | None = None,
        status: Literal["synced", "conflict", "rejected"] | None = None,
        config: dict[str, Any] | None = None,
        run: dict[str, Any] | None = None,
    ) -> CallToolResult:
        """Manage bidirectional folder/Git Markdown sync configs and execute clean
        push/pull syncs. Conflicts on both sides are held without overwrite and raise a
        decision request; secret-like values and raw session dumps are rejected. Send
        paths relative to the synced folder, under target_path, and only regular files read
        inside it: never follow a symbolic link out of the folder."""
        return call(
            "durumari_folder_sync",
            action,
            {
                "target_project_id": target_project_id,
                "config_id": config_id,
                "status": status,
                "config": config,
                "run": run,
            },
        )

    def durumari_mail_gateway(
        action: Literal["status", "issue", "reissue", "disable", "senders", "scopes"],
        target_project_id: Id | None = None,
        registered_senders: Annotated[
            list[Annotated[str, Field(min_length=3, max_length=320)]] | None,
            Field(max_length=20),
        ] = None,
        scopes: Annotated[
            list[Literal["context.save", "context.read"]] | None,
            Field(min_length=1, max_length=8),
        ] = None,
    ) -> CallToolResult:
        """Read, issue, reissue or disable the space's private mail-in address, its
        registered senders and its scopes (what mail to it may do: context.save saves or
        appends a document, context.read answers read/search by mail; both by default).
        A command outside the address's scopes is refused. Reissuing or disabling makes the
        old address stop working."""
        return call(
            "durumari_mail_gateway",
            action,
            {
                "target_project_id": target_project_id,
                "registered_senders": registered_senders,
                "scopes": scopes,
            },
        )

    both = ["context:read", "context:write"]
    # Hints name each tool's riskiest action, also when a person completes it on the web.
    # Public pages are read by anyone on the web and by search engines; page_pin changes
    # one directly and the publish actions end, after a person approves, on the open web.
    register(
        durumari_web_publication,
        title="Web publication",
        required_scopes=both,
        destructive=True,
        open_world=True,
    )
    # share gives another space access; change with rights=null revokes it.
    register(
        durumari_context_reference,
        title="Shared documents",
        required_scopes=both,
        destructive=True,
    )
    # edit replaces a page's content that every member sees.
    register(durumari_space_page, title="Space pages", required_scopes=both, destructive=True)
    register(
        durumari_folder_sync,
        title="Folder and Git sync",
        required_scopes=both,
        destructive=True,
    )
    # reissue and disable end the old address at once.
    register(
        durumari_mail_gateway,
        title="Mail-in address",
        required_scopes=both,
        destructive=True,
    )
    # change opens the vault screen where a person changes grants, groups or policy.
    register(
        durumari_secret_admin,
        title="Vault and account metadata",
        required_scopes=["secrets:list"],
        destructive=True,
    )
