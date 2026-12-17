"""Teammate AI request handoffs (#225) and overlap claims/queue (#226) on work logs."""

from collections.abc import Callable
from typing import Annotated, Any, Literal

from mcp.types import CallToolResult
from pydantic import Field

Ref = Annotated[str, Field(min_length=1, max_length=128)]
Id = Annotated[str, Field(min_length=1, max_length=36, pattern=r"^[A-Za-z0-9-]+$")]

TITLES = {
    "durumari_work_log_collab": "Collaborate on work logs, claims, and raw data",
}


def register_work_log_team_tools(
    targeted: Any, register: Any, safe: Callable[[Callable[[], dict[str, Any]]], CallToolResult]
) -> None:
    def clean(body: dict[str, Any]) -> dict[str, Any]:
        return {k: v for k, v in body.items() if v is not None}

    def durumari_work_log_collab(
        action: Annotated[
            Literal[
                "raw_read",
                "raw_delete",
                "raw_delete_mine",
                "raw_visibility",
                "raw_set_policy",
                "request_list",
                "request_create",
                "request_respond",
                "request_decline",
                "claim_list",
                "claim",
                "claim_release",
                "claim_check_git",
            ],
            Field(description="raw_*, request_*, or claim_* action."),
        ],
        work_log_id: Id | None = None,
        raw_id: Id | None = None,
        view: Literal["records", "items", "policy"] = "records",
        after: Annotated[int, Field(ge=0)] = 0,
        visibility: Literal["private", "space"] | None = None,
        allowed: bool | None = None,
        recipient_id: Id | None = None,
        request_id: Id | None = None,
        summary: Annotated[str | None, Field(max_length=2000)] = None,
        note: Annotated[str | None, Field(max_length=2000)] = None,
        agent: Annotated[str | None, Field(max_length=100)] = None,
        resource_kind: Literal["file", "branch"] | None = None,
        resource_key: Annotated[str | None, Field(max_length=500)] = None,
        claim_id: Id | None = None,
        ttl_seconds: Annotated[int | None, Field(ge=30, le=86400)] = None,
        session_ref: Annotated[str | None, Field(max_length=256)] = None,
        branch: Annotated[str | None, Field(max_length=500)] = None,
        dirty_files: Annotated[list[str] | None, Field(max_length=200)] = None,
        head_sha: Annotated[str | None, Field(max_length=64)] = None,
        base_sha: Annotated[str | None, Field(max_length=64)] = None,
        project_ref: Ref | None = None,
        target_project_id: Ref | None = None,
    ) -> CallToolResult:
        """Manage work-log raw material, teammate handoff requests, and file/branch claims."""
        if action == "raw_read":
            return safe(
                lambda: targeted(project_ref, target_project_id).work_log_raw(
                    "read",
                    clean(
                        {
                            "view": view,
                            "work_log_id": work_log_id,
                            "raw_id": raw_id,
                            "after": after,
                        }
                    ),
                )
            )
        if action.startswith("raw_"):
            raw_action = action.removeprefix("raw_")
            return safe(
                lambda: targeted(project_ref, target_project_id).work_log_raw(
                    raw_action,
                    clean({"raw_id": raw_id, "visibility": visibility, "allowed": allowed}),
                )
            )
        if action.startswith("request_"):
            req_action = action.removeprefix("request_")
            return safe(
                lambda: targeted(project_ref, target_project_id).work_log_requests(
                    req_action,
                    clean(
                        {
                            "work_log_id": work_log_id,
                            "recipient_id": recipient_id,
                            "request_id": request_id,
                            "summary": summary,
                            "note": note,
                            "agent": agent,
                        }
                    ),
                )
            )
        claim_action = (
            "list"
            if action == "claim_list"
            else ("claim" if action == "claim" else action.removeprefix("claim_"))
        )
        return safe(
            lambda: targeted(project_ref, target_project_id).work_log_claims(
                claim_action,
                clean(
                    {
                        "resource_kind": resource_kind,
                        "resource_key": resource_key,
                        "claim_id": claim_id,
                        "work_log_id": work_log_id,
                        "ttl_seconds": ttl_seconds,
                        "agent": agent,
                        "session_ref": session_ref,
                        "branch": branch,
                        "dirty_files": dirty_files,
                        "head_sha": head_sha,
                        "base_sha": base_sha,
                    }
                ),
            )
        )

    register(
        durumari_work_log_collab,
        read=False,
        destructive=True,
        title=TITLES["durumari_work_log_collab"],
    )
