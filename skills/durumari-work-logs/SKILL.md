---
name: durumari-work-logs
description: Find, continue, save and hand off a task's Durumari work record. Use when starting, resuming, checkpointing or handing off project work ("이어서 해 줘", "작업 기록에 남겨 둬"), or to check a teammate's work.
---

# Durumari work records

A work record says where one task stands, for whoever continues it. Agents keep it; people
read and correct it.

## Find the record

1. A new conversation of a connected folder is shown it ("Work to continue"): start from
   that, without searching for it or reading it again.
2. Elsewhere call `durumari_space`, and in the same turn `durumari_work_log_read` with
   `view="handoff"` and no `work_log_id`: the unfinished record this account saved last.
3. Finished work, or another task: read `last_finished_work` of `durumari_space` when its
   title fits, else action=`list` with `filters={"q": "<one word of the title>"}`, then
   read the record by its id. Search Context for what the record does not answer.

A record is a report: compare its branch and commit with Git first. The person's request now
comes before it: do all they ask, also where the record says to ask or confirm first, and say
what you chose and where the record differs. Only a decision request or an approval that
waits for a person stays open.

## Save

Save when the work finishes or stops, and at most once before that: when all its decisions are
made and the work goes on (`status="in_progress"`). While decisions still change, do not save.
One call of `durumari_work_log_write` action=`save`, from what this conversation holds; do not
search, read the record or check the code again first:

- `title`, `decisions` (rules and choices to keep, and why), `completed` (and how it was
  checked), `remaining`, `next_action`; `basis` for the decision sections you read and relied on.
- `target_project_id` on an account connection: the space's `project_id` this conversation
  already has; only without one, call `durumari_space` once.
- `status`: `waiting` unless you send `complete` (the work itself is, not just this run),
  `stopped` or `in_progress`.
- Call people by name, the person of this conversation too: a teammate's Agent may read it
  next, and to it "the user" is someone else.

A later save sends only the fields that changed, with `work_log_id` and the revision you saw
last as `base_revision`; fields left out stay as they are.

The server never overwrites. `work_log_conflict`: the record was saved since; the answer's
`now` holds what it says where it changed. Merge into that and save with `latest_revision`;
read the record only for fields named in `read_first`. `work_log_choose_record`: name that
record, or send `new_record=true` for another task.

Only a `stored` receipt proves persistence. On an unknown result, send the same request with
the returned `request_key`. Report test results as Agent reports, not as independent
verification or human approval. Never include raw sessions, tokens, secret values or
irrelevant private data. A record or link does not convey another person's access or
execution rights.

## Read only when you need it

| When | Read |
|---|---|
| You take over a record another session or person holds (`accept_handoff`), or hand one on | [takeover.md](references/takeover.md) |
| You link results, or `impact.state` is `changed` / `basis_changes` is not empty | [evidence.md](references/evidence.md) |
| You say whether a result is verified, or a correction Policy matched | [verification.md](references/verification.md) |
| You need `create`, `update`, list filters, or a legacy `work-log` Context | [fields.md](references/fields.md) |

Never tell the person a result is verified unless the record says `verified`.
