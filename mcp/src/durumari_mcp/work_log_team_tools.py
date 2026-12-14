"""Teammate AI request handoffs (#225) and overlap claims/queue (#226) on work logs."""

from collections.abc import Callable
from typing import Annotated, Any, Literal

from mcp.types import CallToolResult
from pydantic import Field

Ref = Annotated[str, Field(min_length=1, max_length=128)]
Id = Annotated[str, Field(min_length=1, max_length=36, pattern=r"^[A-Za-z0-9-]+$")]

TITLES = {
    "durumari_work_log_request_read": "List teammate requests on a work log",
    "durumari_work_log_request": "Send or answer a teammate request on a work log",
    "durumari_work_log_claim_read": "List file and branch claims",
    "durumari_work_log_claim": "Acquire or release a file/branch claim",
}


def register_work_log_team_tools(
    targeted: Any, register: Any, safe: Callable[[Callable[[], dict[str, Any]]], CallToolResult]
) -> None:
    def durumari_work_log_request_read(
        work_log_id: Id,
        project_ref: Ref | None = None,
        target_project_id: Ref | None = None,
    ) -> CallToolResult:
        """List teammate AI requests on a work log (#225)."""
        return safe(
            lambda: targeted(project_ref, target_project_id).work_log_requests(
                "list", {"work_log_id": work_log_id}
            )
        )

    def durumari_work_log_request(
        action: Annotated[
            Literal["create", "respond", "decline"],
            Field(
                description="create: send a delegation request to a teammate (never grants "
                "execution); respond/decline: answer a request sent to you."
            ),
        ],
        work_log_id: Id,
        recipient_id: Id | None = None,
        request_id: Id | None = None,
        summary: Annotated[str | None, Field(max_length=2000)] = None,
        note: Annotated[str | None, Field(max_length=2000)] = None,
        agent: Annotated[str | None, Field(max_length=100)] = None,
        project_ref: Ref | None = None,
        target_project_id: Ref | None = None,
    ) -> CallToolResult:
        """Send, respond to or decline teammate AI requests on a work log (#225).
        Never grants execution authority and never accepts secrets or raw text."""
        body = {
            "work_log_id": work_log_id,
            "recipient_id": recipient_id,
            "request_id": request_id,
            "summary": summary,
            "note": note,
            "agent": agent,
        }
        return safe(
            lambda: targeted(project_ref, target_project_id).work_log_requests(
                action, {key: value for key, value in body.items() if value is not None}
            )
        )

    def durumari_work_log_claim_read(
        project_ref: Ref | None = None,
        target_project_id: Ref | None = None,
    ) -> CallToolResult:
        """List the space's active and queued file and branch claims. Read-only.

        Claiming, releasing and comparing Git state with claims are
        durumari_work_log_claim actions.
        """
        return safe(
            lambda: targeted(project_ref, target_project_id).work_log_claims("list", {})
        )

    def durumari_work_log_claim(
        action: Annotated[
            Literal["claim", "release", "check_git"],
            Field(
                description="claim: acquire or queue a file/branch claim; release: release a "
                "held claim and wake the next queued caller; check_git: compare "
                "branch/dirty_files against active claims."
            ),
        ],
        resource_kind: Literal["file", "branch"] | None = None,
        resource_key: Annotated[str | None, Field(max_length=500)] = None,
        claim_id: Id | None = None,
        work_log_id: Id | None = None,
        ttl_seconds: Annotated[int | None, Field(ge=30, le=86400)] = None,
        agent: Annotated[str | None, Field(max_length=100)] = None,
        session_ref: Annotated[str | None, Field(max_length=256)] = None,
        branch: Annotated[str | None, Field(max_length=500)] = None,
        dirty_files: Annotated[list[str] | None, Field(max_length=200)] = None,
        head_sha: Annotated[str | None, Field(max_length=64)] = None,
        base_sha: Annotated[str | None, Field(max_length=64)] = None,
        project_ref: Ref | None = None,
        target_project_id: Ref | None = None,
    ) -> CallToolResult:
        """Acquire or release file/branch claims with overlap queue and auto-wakeup, or
        compare external Git state against active claims (#226)."""
        body = {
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
        return safe(
            lambda: targeted(project_ref, target_project_id).work_log_claims(
                action, {key: value for key, value in body.items() if value is not None}
            )
        )

    register(
        durumari_work_log_request_read, read=True, title=TITLES["durumari_work_log_request_read"]
    )
    register(durumari_work_log_request, read=False, title=TITLES["durumari_work_log_request"])
    register(durumari_work_log_claim_read, read=True, title=TITLES["durumari_work_log_claim_read"])
    register(durumari_work_log_claim, read=False, title=TITLES["durumari_work_log_claim"])
