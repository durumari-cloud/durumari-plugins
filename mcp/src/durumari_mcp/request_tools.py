"""Decision requests on an approval line and explicit-user delegated step choices.

Review request and approval line contracts: one
definition serves the server's MCP and the local stdio server; each client supplies
``requests(action, body)``. An autonomous Agent note never counts as a step choice.
Formal submissions require a declared user instruction. Inputs mirror backend
review_requests limits; the server validates them again.
"""

from collections.abc import Callable, Sequence
from typing import Annotated, Any, Literal

from mcp.types import CallToolResult
from pydantic import BaseModel, ConfigDict, Field, model_validator

from durumari_mcp.credentials import AdapterError
from durumari_mcp.merge_request import MergeRequest

ACTIONS = (
    "participants",
    "list",
    "read",
    "create",
    "note",
    "revise",
    "respond",
    "decide",
    "cancel",
)
TOOLS = tuple("durumari_request_" + action for action in ACTIONS)

Uuid = Annotated[str, Field(pattern=r"^[a-f0-9-]{36}$")]
Revision = Annotated[int, Field(ge=1, strict=True)]
Url = Annotated[str, Field(max_length=2000, pattern=r"^https?://")]

# Approval line limits, mirrored from backend review_requests.
LINE_STEPS = 10
LINE_PEOPLE = 20
CC_LIMIT = 20
# Step choices: approval steps approve/reject/hold (the last approver may also decline),
# agreement steps agree/reject. These need an opinion; so does the last approver's approve,
# which only the server can tell.
OPINION_REQUIRED = frozenset({"reject", "hold", "decline"})


class _Input(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class ItemReference(_Input):
    context_id: Uuid
    revision: Revision
    section_id: str | None = Field(default=None, min_length=1, max_length=80)


class Reviewer(_Input):
    """Earlier input; the server converts it into an approval line."""

    user_id: Uuid
    required: bool | None = None


class Step(_Input):
    """One step of an approval line: one approver, or 1..20 agreers who all must agree."""

    kind: Literal["approval", "agreement"]
    user_ids: Annotated[list[Uuid], Field(min_length=1, max_length=LINE_PEOPLE)]
    # "웹 확정 필수" (#304): this step's people decide on the web only, not via an Agent.
    # Left out unless set, so a server without the option reads the line as before.
    web_confirmation_required: bool | None = None

    @model_validator(mode="after")
    def one_approver(self) -> "Step":
        if self.kind == "approval" and len(self.user_ids) != 1:
            raise ValueError("an approval step has exactly one approver")
        return self


def check_line(line: Sequence[Step], cc_ids: Sequence[str]) -> None:
    """The line's shape before sending; membership is the server's check."""
    people = [uid for step in line for uid in step.user_ids]
    if (
        not line
        or line[-1].kind != "approval"
        or len(people) != len(set(people))
        or len(people) > LINE_PEOPLE
        or len(cc_ids) != len(set(cc_ids))
        or set(cc_ids) & set(people)
    ):
        raise AdapterError("approval_line_invalid")


OptionId = Annotated[str, Field(pattern=r"^[A-H]$")]
# decide: an option id, or "other" with the person's own words in other_text.
PickedOption = Annotated[str, Field(pattern=r"^(?:[A-H]|other)$")]
OPTION_LIMIT = 8


class RequestOption(_Input):
    """One choice laid out for the person; only a person picks it."""

    id: OptionId
    title: str = Field(min_length=1, max_length=120)
    reason: str | None = Field(default=None, max_length=300)
    impact: str | None = Field(default=None, max_length=300)


def check_options(
    options: Sequence[RequestOption] | None, recommended: str | None, allow_other: bool | None
) -> None:
    """Two or more options with distinct ids, one of them recommended."""
    if not options:
        if recommended is not None or allow_other is not None:
            raise AdapterError("request_options_invalid")
        return
    ids = [option.id for option in options]
    if len(ids) < 2 or len(ids) != len(set(ids)) or recommended not in ids:
        raise AdapterError("request_options_invalid")


class RequestItem(_Input):
    question: str = Field(min_length=1, max_length=2000)
    details: str | None = Field(default=None, max_length=6000)
    references: list[ItemReference] | None = Field(default=None, max_length=8)
    reference_url: Url | None = None
    merge_request: MergeRequest | None = None
    # A/B/C... for the person to pick from, with one recommended; allow_other (default true)
    # lets them write their own answer instead.
    options: list[RequestOption] | None = Field(default=None, max_length=OPTION_LIMIT)
    recommended_option_id: OptionId | None = None
    allow_other: bool | None = None

    @model_validator(mode="after")
    def valid_options(self) -> "RequestItem":
        try:
            check_options(self.options, self.recommended_option_id, self.allow_other)
        except AdapterError:
            raise ValueError("two or more options, one recommended") from None
        return self


class Basis(_Input):
    sha: str | None = Field(default=None, pattern=r"^[0-9a-f]{40}$")
    ref: str | None = Field(default=None, max_length=200)
    # An ISO time with its zone; the server rejects a naive time.
    checked_at: str = Field(max_length=40, pattern=r"^\d{4}-\d\d-\d\dT.*(?:Z|[+-]\d\d:\d\d)$")


class UserInstruction(_Input):
    """A caller's declaration, never proof that a human typed or approved anything."""

    source: Literal["explicit_user_instruction"]
    message_ref: Annotated[str, Field(pattern=r"^[A-Za-z0-9_.:-]{1,200}$")]


def _body(**values: Any) -> dict[str, Any]:
    """Tool arguments without unset optional values; nested inputs as plain JSON."""
    body: dict[str, Any] = {}
    for key, value in values.items():
        if value is None:
            continue
        if isinstance(value, BaseModel):
            value = value.model_dump(exclude_none=True)
        elif isinstance(value, list):
            value = [
                item.model_dump(exclude_none=True) if isinstance(item, BaseModel) else item
                for item in value
            ]
        body[key] = value
    return body


def register_request_tools(
    requests: Callable[[str, dict[str, Any]], dict[str, Any]],
    register: Any,
) -> None:
    from durumari_mcp.cloud_protocol import Key, Reference, safe

    def durumari_request_read(
        action: Literal["list", "read", "participants"] = "list",
        request_id: Uuid | None = None,
        scope: Literal["needs_me", "assigned", "sent", "open"] = "needs_me",
        after: Annotated[str, Field(max_length=200)] = "",
        limit: Annotated[int, Field(ge=1, le=20, strict=True)] = 10,
        history_before: Annotated[str | None, Field(max_length=36)] = None,
        query: str | None = None,
        project_ref: Reference | None = None,
        target_project_id: Annotated[
            Reference | None,
            Field(description="Explicit project UUID for account-scoped connections."),
        ] = None,
    ) -> CallToolResult:
        """List/read decision requests or resolve approval-line participants.

        action=list: list requests (scope: needs_me default, assigned, sent, open).
        action=read: read request approval line, items, trail, events (needs request_id).
        action=participants: list/search members for approval lines (optional query).
        A person's short reply with no clear object ("근거가 변경됐어", "그거 승인") refers to
        their open requests: list scope=sent and needs_me first, read the recently changed
        one, and act on it instead of asking what they meant. need=recheck: your request's
        evidence changed; re-pin it, or cancel a superseded one on the user's instruction.
        """
        if action == "participants":
            return safe(
                lambda: requests(
                    "participants",
                    _body(
                        query=query, project_ref=project_ref, target_project_id=target_project_id
                    ),
                )
            )
        if action == "read":
            if not request_id:
                return safe(lambda: (_ for _ in ()).throw(AdapterError("request_id_required")))
            return safe(
                lambda: requests(
                    "read",
                    _body(
                        request_id=request_id,
                        history_before=history_before,
                        project_ref=project_ref,
                        target_project_id=target_project_id,
                    ),
                )
            )
        body = _body(
            scope=scope,
            after=after or None,
            limit=limit,
            project_ref=project_ref,
            target_project_id=target_project_id,
        )
        return safe(lambda: requests("list", body))

    def durumari_request_write(
        action: Literal["create", "note", "revise", "respond", "decide", "cancel"],
        request_key: Key,
        request_id: Uuid | None = None,
        base_revision: Revision | None = None,
        item_id: Uuid | None = None,
        title: Annotated[str | None, Field(min_length=1, max_length=200)] = None,
        items: Annotated[list[RequestItem] | None, Field(min_length=1, max_length=32)] = None,
        approval_line: Annotated[
            list[Step] | None, Field(min_length=1, max_length=LINE_STEPS)
        ] = None,
        cc_ids: Annotated[list[Uuid] | None, Field(max_length=CC_LIMIT)] = None,
        purpose: Annotated[str | None, Field(max_length=3000)] = None,
        kind: Literal["decision", "review"] = "decision",
        approver_id: Uuid | None = None,
        reviewers: Annotated[list[Reviewer] | None, Field(min_length=1, max_length=20)] = None,
        due_at: Annotated[str | None, Field(max_length=40)] = None,
        text: Annotated[str, Field(max_length=6000)] = "",
        recommendation: Literal["approve", "changes", "decline"] | None = None,
        basis: Basis | None = None,
        details: Annotated[str | None, Field(max_length=6000)] = None,
        references: Annotated[list[ItemReference] | None, Field(max_length=8)] = None,
        reference_url: Url | None = None,
        merge_request: MergeRequest | None = None,
        options: Annotated[
            list[RequestOption] | None, Field(max_length=OPTION_LIMIT)
        ] = None,
        recommended_option_id: OptionId | None = None,
        allow_other: bool | None = None,
        expected_round: Revision | None = None,
        response: Literal["reviewed", "changes_requested"] | None = None,
        choice: Literal["approve", "reject", "hold", "decline", "agree"] | None = None,
        reason: Annotated[str | None, Field(min_length=1, max_length=2000)] = None,
        outcome: Literal["confirmed", "declined", "deferred"] | None = None,
        followup_url: Url | None = None,
        option_id: PickedOption | None = None,
        other_text: Annotated[str, Field(max_length=2000)] = "",
        user_instruction: UserInstruction | None = None,
        project_ref: Reference | None = None,
        target_project_id: Annotated[
            Reference | None,
            Field(description="Explicit project UUID for account-scoped connections."),
        ] = None,
    ) -> CallToolResult:
        """Create, note, revise, respond, decide, or cancel a decision request.

        action=create: needs title, items, approval_line.
        action=note: needs request_id, base_revision, text (Agent review note).
        action=revise: needs request_id, base_revision, item_id, text; options replace the
        item's options (with recommended_option_id), an empty list removes them.
        action=respond/decide: needs request_id, base_revision, item_id, expected_round,
        user_instruction, and response (respond) or choice/outcome (decide). An item with
        options needs option_id at its final approve: the option the person named, or
        "other" with their own words in other_text. Never pick an option yourself.
        action=cancel: needs request_id, base_revision, reason, user_instruction.
        """
        if action == "create":
            body = _body(
                request_key=request_key,
                kind=kind,
                title=title,
                items=items,
                purpose=purpose,
                approval_line=approval_line,
                cc_ids=cc_ids,
                approver_id=approver_id,
                reviewers=reviewers,
                due_at=due_at,
                project_ref=project_ref,
                target_project_id=target_project_id,
            )

            def create() -> dict[str, Any]:
                if not (title and items):
                    raise AdapterError("request_fields_required")
                if approval_line is not None:
                    if approver_id is not None or reviewers is not None:
                        raise AdapterError("approval_line_invalid")
                    check_line(approval_line, cc_ids or [])
                elif cc_ids:
                    raise AdapterError("approval_line_invalid")
                elif kind == "decision" and approver_id is None:
                    raise AdapterError("approval_line_required")
                return requests("create", body)

            return safe(create)

        if not (request_id and base_revision is not None):
            return safe(lambda: (_ for _ in ()).throw(AdapterError("request_target_required")))

        if action == "note":
            if not text:
                return safe(lambda: (_ for _ in ()).throw(AdapterError("text_required")))
            body = _body(
                request_key=request_key,
                request_id=request_id,
                base_revision=base_revision,
                text=text,
                item_id=item_id,
                recommendation=recommendation,
                basis=basis,
                project_ref=project_ref,
                target_project_id=target_project_id,
            )
            return safe(lambda: requests("note", body))

        if action == "revise":
            if not (item_id and text):
                return safe(lambda: (_ for _ in ()).throw(AdapterError("revise_fields_required")))
            body = _body(
                request_key=request_key,
                request_id=request_id,
                base_revision=base_revision,
                item_id=item_id,
                text=text,
                details=details,
                references=references,
                reference_url=reference_url,
                merge_request=merge_request,
                options=options,
                recommended_option_id=recommended_option_id,
                allow_other=allow_other,
                project_ref=project_ref,
                target_project_id=target_project_id,
            )

            def revise() -> dict[str, Any]:
                check_options(options, recommended_option_id, allow_other)
                return requests("revise", body)

            return safe(revise)

        if action == "cancel":
            if item_id is not None or not (reason and user_instruction):
                return safe(lambda: (_ for _ in ()).throw(AdapterError("cancel_fields_required")))
            body = _body(
                request_key=request_key,
                request_id=request_id,
                base_revision=base_revision,
                reason=reason,
                user_instruction=user_instruction,
                project_ref=project_ref,
                target_project_id=target_project_id,
            )
            return safe(lambda: requests("cancel", body))

        if not (item_id and expected_round is not None and user_instruction):
            return safe(lambda: (_ for _ in ()).throw(AdapterError("decision_fields_required")))

        if action == "respond":
            if not response:
                return safe(lambda: (_ for _ in ()).throw(AdapterError("response_required")))
            body = _body(
                request_key=request_key,
                request_id=request_id,
                base_revision=base_revision,
                item_id=item_id,
                expected_round=expected_round,
                response=response,
                user_instruction=user_instruction,
                text=text,
                project_ref=project_ref,
                target_project_id=target_project_id,
            )

            def respond() -> dict[str, Any]:
                if response == "changes_requested" and not text.strip():
                    raise AdapterError("approval_opinion_required")
                return requests("respond", body)

            return safe(respond)

        body = _body(
            request_key=request_key,
            request_id=request_id,
            base_revision=base_revision,
            item_id=item_id,
            expected_round=expected_round,
            choice=choice,
            outcome=outcome,
            text=text,
            reason=reason,
            user_instruction=user_instruction,
            followup_url=followup_url,
            option_id=option_id,
            other_text=other_text or None,
            project_ref=project_ref,
            target_project_id=target_project_id,
        )

        def decide() -> dict[str, Any]:
            if option_id is not None and choice != "approve":
                raise AdapterError("approval_option_invalid")
            if (option_id == "other") != bool(other_text.strip()):
                raise AdapterError("approval_option_invalid")
            if (choice is None) == (outcome is None):
                raise AdapterError("approval_choice_invalid")
            if outcome is not None and not (text.strip() and reason):
                raise AdapterError("approval_opinion_required")
            if choice in OPINION_REQUIRED and not text.strip():
                raise AdapterError("approval_opinion_required")
            return requests("decide", body)

        return safe(decide)

    register(
        durumari_request_read,
        title="List or read decision requests and participants",
        read=True,
        required_scopes=["requests:read"],
    )
    register(
        durumari_request_write,
        title="Create, note, revise, decide, or cancel a decision request",
        read=False,
        destructive=True,
        required_scopes=["requests:write"],
    )
