"""Discover authorized Context without selecting a conversation's project."""

from collections.abc import Callable
from typing import Annotated, Any, Literal

from mcp.types import CallToolResult
from pydantic import Field

Alternatives = Annotated[
    list[Annotated[str, Field(min_length=2, max_length=200)]] | None,
    Field(
        max_length=3,
        description="Up to three other wordings of the same question, ranked together.",
    ),
]


def register(search: Callable[[dict[str, Any]], dict[str, Any]], register_tool: Any) -> None:
    from durumari_mcp.cloud_protocol import Budget, Reference, safe

    def durumari_account_context_search(
        query: Annotated[str, Field(min_length=2, max_length=200)],
        after_project: Reference | None = None,
        after: Annotated[int, Field(ge=0, le=10000, strict=True)] = 0,
        budget_tokens: Budget = 1500,
        alternatives: Alternatives = None,
    ) -> CallToolResult:
        """Search current Context across this account's authorized spaces.

        Search by one or two key words, not a sentence, and send synonyms as alternatives in
        the same call. A hit with partial_match=true holds only some of the words.
        No Git, folder or conversation selection is required. Each hit includes its
        project_id, project_name and cloud. Use target_project_id=project_id on Context
        CRUD tools to name that immutable target. A space ID grants no permission.
        Follow next_after within the same after_project page, then next_project_after
        with after=0. Coverage is one bounded space page, not an exhaustive account
        search until both cursors are exhausted. Read the current sections before use.
        """
        return safe(
            lambda: search(
                {
                    "query": query,
                    "after_project": after_project,
                    "after": after,
                    "budget_tokens": budget_tokens,
                    **({"alternatives": alternatives} if alternatives else {}),
                }
            )
        )

    register_tool(
        durumari_account_context_search,
        read=True,
        title="Search authorized Context across projects",
        required_scopes=["context:read"],
    )


def register_unified(
    search: Callable[[dict[str, Any]], dict[str, Any]], register_tool: Any
) -> None:
    from durumari_mcp.cloud_protocol import Reference, safe

    def durumari_account_search(
        query: Annotated[str, Field(min_length=2, max_length=100)],
        types: Annotated[
            list[Literal["context", "work_log", "request", "file", "secret", "board", "glossary"]]
            | None,
            Field(max_length=7),
        ] = None,
        cloud_id: Reference | None = None,
        limit: Annotated[int, Field(ge=1, le=10, strict=True)] = 5,
        after: Annotated[int, Field(ge=0, le=100, strict=True)] = 0,
        alternatives: Alternatives = None,
    ) -> CallToolResult:
        """Search every resource kind this connection may read, as the web's global search.

        Search by one or two key words, not a sentence, and send synonyms as alternatives in
        the same call. A hit with partial_match=true holds only some of the words.
        Kinds: context, work_log, request, file, secret, board, glossary. Omit types to
        search all of them; a kind this connection has no permission or feature for is
        listed in omitted_types and never searched. Each group returns up to limit rows
        and has_more; continue a group with after (rows already seen, up to 100). Hits
        carry type, id, title, excerpt, cloud_id and project_id; use
        target_project_id=project_id on Context tools, then read the current sections
        before use. Secrets match by name and return metadata only, never a value.
        spaces_truncated=true means more spaces exist than one call covers: narrow with
        cloud_id. A space ID grants no permission.
        """
        return safe(
            lambda: search(
                {
                    "query": query,
                    "types": types,
                    "cloud_id": cloud_id,
                    "limit": limit,
                    "after": after,
                    **({"alternatives": alternatives} if alternatives else {}),
                }
            )
        )

    register_tool(
        durumari_account_search,
        read=True,
        title="Search all resources across projects",
        required_scopes=["context:read"],
    )


MY_WORK_ACTIONS = (
    "open_work",
    "notifications",
    "approvals",
    "changes",
    "overview",
    "favorites",
)
# Actions that read one space's document views; they name the space like Context tools.
SPACE_VIEWS = frozenset({"changes", "overview", "favorites"})


def register_my_work(
    my_work: Callable[[dict[str, Any]], dict[str, Any]], register_tool: Any
) -> None:
    from mcp.server.mcpserver.exceptions import ToolError

    from durumari_mcp.cloud_protocol import Reference, safe

    def durumari_my_work(
        action: Annotated[
            Literal[
                "open_work",
                "notifications",
                "approvals",
                "changes",
                "overview",
                "favorites",
            ],
            Field(
                description=(
                    "open_work (default): open work across spaces. notifications: the "
                    "person's notification inbox. approvals: requests waiting for this person's "
                    "approval. changes / overview / favorites: one space's change feed, "
                    "dashboard or bookmarked documents."
                )
            ),
        ] = "open_work",
        after_project: Annotated[
            Reference | None,
            Field(description="open_work: pagination cursor from next_project_after."),
        ] = None,
        updated_days: Annotated[
            int,
            Field(
                ge=1,
                le=365,
                strict=True,
                description="open_work: lookback window in days for open work logs.",
            ),
        ] = 30,
        limit_per_space: Annotated[
            int,
            Field(
                ge=1,
                le=10,
                strict=True,
                description="open_work: maximum items returned per space.",
            ),
        ] = 5,
        cloud_id: Annotated[
            Reference | None,
            Field(
                description=(
                    "open_work: only this cloud's spaces (cloud_id from the space list). "
                    "changes without a space: this cloud's document feed."
                )
            ),
        ] = None,
        scope: Annotated[
            Literal["mine", "team"],
            Field(
                description=(
                    "open_work. mine: this person's open work. team (needs cloud_id): the "
                    "cloud's team status board, everyone's in-progress work logs."
                )
            ),
        ] = "mine",
        filter: Annotated[
            Literal["all", "unread"] | None,
            Field(description="notifications: all (default) or unread only."),
        ] = None,
        after: Annotated[
            str | None,
            Field(
                max_length=64,
                description=(
                    "notifications, changes, favorites: cursor from the previous page "
                    "(next_after)."
                ),
            ),
        ] = None,
        limit: Annotated[
            int | None,
            Field(
                ge=1,
                le=100,
                strict=True,
                description="notifications, changes, favorites: page size.",
            ),
        ] = None,
        q: Annotated[
            str | None,
            Field(max_length=200, description="favorites: search text within bookmarks."),
        ] = None,
        project_ref: Annotated[
            Reference | None,
            Field(description="changes, overview, favorites: the conversation's project_ref."),
        ] = None,
        target_project_id: Annotated[
            Reference | None,
            Field(
                description=(
                    "changes, overview, favorites: the space ID instead of project_ref."
                )
            ),
        ] = None,
    ) -> CallToolResult:
        """List this person's work, notifications, approvals and recent changes.

        open_work (default), for "what do I have to do (today)?" without choosing a space:
        per space, open work logs (in_progress, waiting, unknown) assigned to the person or
        saved by them with no assignee, changed within updated_days, documents assigned to
        them that are not done, and review requests needing their action. Spaces with
        nothing open are left out; follow next_project_after for more spaces; omitted lists
        kinds this connection cannot read. With cloud_id and scope=team: every in-progress
        work log in that cloud's readable spaces, with its assignee, last saver and Agent.
        notifications (filter, after, limit): the person's notification inbox.
        approvals: execution
        requests waiting for this person's approval and executions on their computers
        waiting for them; each approval happens on the web page it links. changes (after,
        limit), overview and favorites (after, q, limit) read one space named by
        project_ref or target_project_id; changes with cloud_id and no space is that
        cloud's document feed. A space ID grants no permission.
        """
        body: dict[str, Any] = {}
        if action == "open_work":
            if any(
                value is not None
                for value in (filter, after, limit, q, project_ref, target_project_id)
            ):
                raise ToolError("invalid_tool_arguments")
            # The original call's body: an older server reads it unchanged.
            body = {"updated_days": updated_days, "limit_per_space": limit_per_space}
            if after_project is not None:
                body["after_project"] = after_project
            if cloud_id is not None:
                body["cloud_id"] = cloud_id
            if scope != "mine":
                body["scope"] = scope
            return safe(lambda: my_work(body))
        if after_project is not None or scope != "mine":
            raise ToolError("invalid_tool_arguments")
        if updated_days != 30 or limit_per_space != 5:
            raise ToolError("invalid_tool_arguments")
        if project_ref is not None and target_project_id is not None:
            raise ToolError("invalid_tool_arguments")
        values = {
            "filter": filter,
            "after": after,
            "limit": limit,
            "q": q,
            "cloud_id": cloud_id,
            "project_ref": project_ref,
            "target_project_id": target_project_id,
        }
        body = {"action": action, **{k: v for k, v in values.items() if v is not None}}
        return safe(lambda: my_work(body))

    register_tool(
        durumari_my_work,
        read=True,
        title="List my work, notifications, approvals and changes",
        required_scopes=["context:read"],
    )
