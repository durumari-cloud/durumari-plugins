"""Submit immutable patches, inspect human decisions, and apply only confirmed proposals."""

from collections.abc import Callable
from typing import Annotated, Any, Literal

from mcp.types import CallToolResult
from pydantic import BaseModel, ConfigDict, Field

from durumari_mcp.credentials import AdapterError
from durumari_mcp.request_tools import ItemReference, Reviewer

ACTIONS = frozenset({"create", "list", "read", "apply", "status"})


class ProposalSection(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    id: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9_-]+$")
    before_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    text: str = Field(max_length=5000)


def register_proposal_tools(
    proposals: Callable[[str, dict[str, Any]], dict[str, Any]], register: Any
) -> None:
    from durumari_mcp.cloud_protocol import Key, Reference, safe

    def target(project_ref: str | None, **values: Any) -> dict[str, Any]:
        return {**values, **({"project_ref": project_ref} if project_ref else {})}

    def durumari_proposal_read(
        action: Literal["list", "read", "status"] = "list",
        proposal_id: Reference | None = None,
        after: Annotated[str, Field(max_length=36)] = "",
        limit: Annotated[int, Field(ge=1, le=20, strict=True)] = 10,
        context_id: Reference | None = None,
        state: Literal["needs_decision", "approved", "applied", "rejected", "stale"] | None = None,
        request_key: Key | None = None,
        project_ref: Reference | None = None,
    ) -> CallToolResult:
        """List, read, or recover receipt status for Context proposals.

        action=list: list this space's proposals (filter by context_id or state).
        action=read: read patch, evidence, decision state and receipt (needs proposal_id).
        action=status: recover this actor's proposal write by request_key.
        """
        if action == "list":
            extra = {k: v for k, v in (("context_id", context_id), ("state", state)) if v}
            return safe(
                lambda: proposals("list", target(project_ref, after=after, limit=limit, **extra))
            )
        if action == "read":
            if not proposal_id:
                return safe(lambda: (_ for _ in ()).throw(AdapterError("proposal_id_required")))
            return safe(lambda: proposals("read", target(project_ref, proposal_id=proposal_id)))
        if not request_key:
            return safe(lambda: (_ for _ in ()).throw(AdapterError("request_key_required")))
        return safe(lambda: proposals("status", target(project_ref, request_key=request_key)))

    def durumari_proposal_write(
        action: Literal["create", "apply"],
        request_key: Key,
        proposal_id: Reference | None = None,
        context_id: Reference | None = None,
        base_revision: Annotated[int | None, Field(ge=1, strict=True)] = None,
        sections: Annotated[list[ProposalSection] | None, Field(min_length=1, max_length=8)] = None,
        evidence: Annotated[list[ItemReference] | None, Field(min_length=1, max_length=6)] = None,
        reason: Annotated[str | None, Field(min_length=1, max_length=1000)] = None,
        approver_id: Reference | None = None,
        reviewers: Annotated[list[Reviewer] | None, Field(max_length=20)] = None,
        project_ref: Reference | None = None,
    ) -> CallToolResult:
        """Propose a Context patch (create) or apply a human-confirmed proposal (apply).

        action=create: propose section edits with evidence (needs context_id, base_revision,
        sections, evidence, reason, approver_id). Creates a human decision card.
        action=apply: apply an unchanged, human-confirmed proposal (needs proposal_id).
        Retry unknown results with the same request_key.
        """
        if action == "apply":
            if not proposal_id:
                return safe(lambda: (_ for _ in ()).throw(AdapterError("proposal_id_required")))
            return safe(
                lambda: proposals(
                    "apply", target(project_ref, proposal_id=proposal_id, request_key=request_key)
                )
            )
        if not (context_id and base_revision and sections and evidence and reason and approver_id):
            return safe(lambda: (_ for _ in ()).throw(AdapterError("proposal_fields_required")))
        proposal = {
            "context_id": context_id,
            "base_revision": base_revision,
            "sections": [s.model_dump() for s in sections],
            "evidence": [r.model_dump(exclude_none=True) for r in evidence],
            "reason": reason,
            "approver_id": approver_id,
        }
        if reviewers is not None:
            proposal["reviewers"] = [r.model_dump() for r in reviewers]
        return safe(
            lambda: proposals(
                "create", target(project_ref, request_key=request_key, proposal=proposal)
            )
        )

    register(durumari_proposal_read, read=True, title="Read or list Context proposals")
    # Applying rewrites the target Context, like revise: hosts must treat it as destructive.
    register(
        durumari_proposal_write,
        destructive=True,
        title="Propose or apply a Context patch",
    )
