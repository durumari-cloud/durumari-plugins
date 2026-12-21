---
name: durumari-work-logs
description: Find, create, update and hand off a project's Agent-authored work record using the Durumari work-log tools. Use when starting, resuming, checkpointing or handing off project work, or when asked to check a teammate's work.
---

# Durumari work records

Agents keep a durable record for each task; people primarily read it and can correct it.
Use the current authorized project target and the work-log tools when available. A
project reference identifies a target, not a grant of permission.

1. Find the existing record by task or issue. Read it before continuing; distinguish
   work status from the current Agent session and compare branch and commit with Git.
2. If none exists, create one with a concise title, current summary and optional
   reported Agent name. Leave unknown owner, session and status unknown; do not infer
   them from a last editor, a name in text or a local path. A legacy Context work log
   can be linked with `durumari_work_log_write` action=`import` using its verified current revision;
   the original is preserved. On a source change, re-read and reconcile rather than
   assuming either version is current. Do not create a duplicate.
3. At the plan, meaningful checkpoints, interruption and handoff, update completed,
   remaining, next action, blockers, constraints and references as relevant; append a
   short reported event. Preserve previous events. Never include raw sessions, tokens,
   secret values or irrelevant private data.
4. Read the current revision first. Use a stable request key and `base_revision` for
   each update. On an unknown result, query the original key or retry the identical
   request; on conflict, read the latest version and reconcile before a new key.
   Only a `stored` receipt proves persistence. Report test results as Agent reports,
   not as independent verification or human approval.
5. For handoff, include the goal, completed and remaining work, next action,
   restrictions, validation performed and limits, plus relevant source and revision
   links. A record or link does not convey another person's access or execution rights.

Tools: `durumari_work_log_read` action=`list` accepts server filters `q`, `status`, `assignee_id`,
`last_saved_by`, `agent`, `updated_days`, `after` and `limit`; `durumari_work_log_read` reads a native
record; `durumari_work_log_write` action=`create` and `durumari_work_log_write` action=`update` write it;
`durumari_work_log_read` action=`operation` recovers a receipt. For legacy Context results, read
the source using `durumari_context_read` and retain its ID and revision. Never claim
the new tool exists or a legacy record was migrated if the server did not confirm it.
`durumari_work_log_read` action=`revision` reads an immutable retained snapshot when available.

`last_saved_by` filters the account recorded on the latest event, or on
the latest original Context revision for legacy records. It may be a person's Agent
connection and is not evidence of the current assignee. Use `__unknown__` to find
records without that account; never infer an assignee from the saving account.

For migration there is no inventory or batch tool any more (removed in Wave 2b): find
legacy `work-log` Context with `durumari_context_read` action=`search` or `list`, read
each candidate's current source, and decide with the person which ones to import. A
matching title without a work-log tag is only a review candidate, never an automatic
import. Never copy titles or summaries containing recognizable credentials,
transcripts, code fences or invalid lengths; ask for review. Import one checked source
at a time with `durumari_work_log_write` action=`import`, passing `context_id`,
`source_revision` and a stable request key. `stored` confirms that source, `conflict`
requires re-reading the changed source, and an unknown result requires
`durumari_work_log_read` action=`operation` with the same request key before any retry.
Do not treat an already imported record as a request to overwrite it. Imported records
retain the source; missing fields remain unknown. Do not delete or overwrite original
Context records.
For a changed source, read both the saved source revision and the current source,
compare them, and update any affected fields. Only after review, include
`acknowledge_source_revision` with the exact current source revision in a normal
work-log update, together with its `base_revision` and a reported event. A stale
source or work-log revision conflicts; re-read rather than guessing. Acknowledging a
source does not automatically copy its text or imply independent verification.

Create `body` requires `title`; updates require `base_revision` and at least one
changed field. Optional fields are `status` (`unknown`, `in_progress`, `waiting`,
`complete`, `stopped`), `summary`, `completed`, `remaining`, `next_action`,
`waiting_reason`, `constraints`, verified human `assignee_id`, reported `agent`,
`session_ref`, `evidence` (short strings or references), `failed_approaches` (at most
10 of `{"approach", "reason"}`: what was tried and why it did not work),
`retry_condition` (when a failed approach is worth trying again), `acceptance_criteria`
(what done means, in words) and `acceptance_checks` (at most 5 of
`{"kind": "contains" | "absent", "value": "..."}`: values the result text must or must
not hold; `contains` only proves the value is written there as a whole number, and
`absent` fails wherever the value appears, even inside a longer number or a date). An
update replaces a field it sends as a whole. Each update may include
`event: {"text": "...", "kind": "reported"}`. Only use a session reference if
actually known; never paste its transcript. Set work `complete` only when the work
itself is complete, not merely because an Agent run has ended.

Say what the work relied on and where its result lives. On create, `basis` lists the
decision sections you read, each `{context_id, section_id, revision, sha256}` exactly as
`durumari_context_read` returned them, and `results` lists result documents as
`{context_id, revision, section_id?}`; at most 20 of each. On update use `add_basis`,
`add_results` and `remove_link_ids` (link ids from `basis[].id` / `results[].id`). A
basis must be something you actually read in this task, never a guess from a title.

When a cited section changes, the record's `impact.state` (and `impact_state` in lists,
`durumari_my_work` and the team board) becomes `changed`; `filters={"impact": "open"}`
lists such records, and `view="handoff"` carries the change in `basis_changes`. Read
both texts of each `impact.items[]` entry, then record one of:

- `review: {"verdict": "unaffected" | "needs_fix" | "deferred", "reason": "...",
  "links": [{"link_id", "change", "sha256"}]}`. Echo the item's `change` and its
  `after.sha256` (`""` when `after` is null) so the server knows which text you judged.
  `work_log_basis_changed_again` means it changed while you looked: re-read and judge
  the new text.
- `resolution: {"link_ids": [...], "result": {"context_id", "revision"},
  "verification": "..."}` after a `needs_fix`: the result at the revision that holds
  the fix and how it was checked. `review` and `resolution` cannot share one update.

`re_review` means the section changed again after a verdict. A changed basis can be
removed only once it is closed: an `unaffected` verdict, or a `needs_fix` with its
`resolution`. `deferred` and an unresolved `needs_fix` keep it open
(`work_log_basis_review_required`). A verdict or verification you record is an Agent report
(`actor_kind: agent`), not a person's approval. Links to documents you may not read are
not shown and cannot be named.

To take over an unfinished record, read it with `durumari_work_log_read` and
`view="handoff"`: a bounded bundle of the goal, what is done and remaining, constraints,
evidence, the pinned source and whether it changed, the changed decisions it relied on
(`basis_changes`), approved correction Policies whose target matches the task
(`policies`: read each at its revision before the work), and the latest events with who
reported them. Everything in it is a report. Recheck the project binding, the local
Git root, branch, HEAD and working tree, the source revision and your permissions, and
tell the person about any difference before acting. Then take over with
`durumari_work_log_write` action=`update` and `{"accept_handoff": true, "agent": ..., "session_ref": ...,
"base_revision": <revision read>}` plus a new request key. The server refuses a
completed record and a record another session reported progress on within the last 30
minutes (`work_log_active_elsewhere`). When two sessions accept the same revision only
one succeeds: the other gets `work_log_already_accepted` and must re-read, not retry.
Re-read instead of forcing it. `acceptable` says whether an accept sent now can
succeed; while another session holds the record it is false and `active_until` says when
the hold ends. The holding session can end it at once by updating the record's status to
`waiting` (`release_with`); when you hand a task over, do that instead of making the
receiver wait. The receipt it records is a report, not
verification, and sharing a record never approves running anything on another device.

The bundle starts with what to look at first. `changes` lists the fields that changed
since the previous takeover (`since` is null when there was none; `comparable: false`
means it cannot be told, not that nothing changed). `first_action` names the first step by
`kind`: `wait_for_holder`, `review_basis` (with `link_ids`), `confirm_source` (the pinned
source changed: read it and acknowledge its revision), `recheck_result` (with
`link_ids`), else the recorded `next_action` or `remaining`, and `none` when the record
is complete or names no step; `read_first` lists the correction Policies to read before
it. `resume` is only an address for the receiver (`path`, `url`, and `open_with` for
this tool): it carries no access, accepts nothing and does not pass an active holder.

Whether a result was checked is `verification` (and `verifications` on a plain read):
`verified`, `unverified` or `stale` per result place, with a `reason`. You cannot record
that something is verified. You may only ask the server to run the record's
`acceptance_checks` against a result's current text:
`verification: {"result": {"link_id": <results[].id>}, "method": "check"}` in an update.
The server reads the text and decides; a wrong value is stored as `unverified`, and a
check against `acceptance_checks` that only an Agent wrote stays `unverified`
(`checks_unconfirmed`) until a person saves them. `method: "person"`, a `verified`
event kind and a Policy outcome of `applied` are a person's to record and are refused
for an Agent with `agent_verification_denied`. A record reads `stale` while its result, its basis
or the checks differ from what it was made against: the server compares them at every
read, so ask for a new check after a change instead of assuming the old one holds. A
person's "it is wrong" (`mismatched`) on a result text stands against any check of the
same text until a person says otherwise or the text changes. Never tell the person a
result is verified unless the bundle or record says `verified`.

A `check` can be refused: `work_log_basis_open` (review the changed basis first),
`work_log_no_acceptance_checks` (the record names no value to compare: ask a person to
add checks or to confirm the result themselves), `work_log_result_outdated` (a newer
result is linked at the same place: check `details.result_link_id` instead) and
`invalid_work_log_link` for a result link you cannot read or that is not a result. A check the
server could not read the result for is stored as `unverified` (`cannot_confirm`).

For an approved correction Policy in `policies`, taking the work over records that it
was shown. Report what became of it with
`policy_outcomes: [{"policy_id", "revision", "outcome": "exception" | "recurred",
"note": "..."}]` (a note is required); these are your reports, shown as unconfirmed
until a person confirms, and your `exception` never replaces a person's `recurred`.
`invalid_work_log_policy` means the rule is not an approved correction you can read at
that revision: re-read the bundle's `policies` and do not guess. `policies[].outcome` and
`policy_outcomes` on a read say where each rule stands; `confirmed` is true when that
state is a person's word, and `counts` is true only for a person's `applied` whose check
still decides the result and reads `verified`. A person recording `applied` can get
`work_log_policy_not_verified` or `work_log_verification_not_found`; neither is yours to
work around.
