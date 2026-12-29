# Lists, fields and legacy records

`create` and `update` are for what a save does not carry: evidence, results, checks and
reviews. Read the current revision first, then send `base_revision` and a stable request
key. Leave unknown owner, session and status unknown; do not infer them from a last editor,
a name in text or a local path.

## Reading and filters

Tools: `durumari_work_log_read` action=`list` accepts server filters `q`, `status`, `assignee_id`,
`last_saved_by`, `agent`, `updated_days`, `after` and `limit`; `durumari_work_log_read` reads a native
record; `durumari_work_log_write` action=`save`, `create` and `update` write it;
`durumari_work_log_read` action=`operation` recovers a receipt. For legacy Context results, read
the source using `durumari_context_read` and retain its ID and revision. Never claim
the new tool exists or a legacy record was migrated if the server did not confirm it.
`durumari_work_log_read` action=`revision` reads an immutable retained snapshot when available.

`last_saved_by` filters the account recorded on the latest event, or on
the latest original Context revision for legacy records. It may be a person's Agent
connection and is not evidence of the current assignee. Use `__unknown__` to find
records without that account; never infer an assignee from the saving account.

## Fields of create and update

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

## Legacy `work-log` Context

A legacy Context work log can be linked with action=`import` using its verified current
revision; the original is preserved.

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
