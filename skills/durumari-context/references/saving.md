# Saving Context

## When

Save when the user asks, or once at the end when it outlasts the task:

- a decision the user made ("응", "그렇게 하자") or confirmed;
- a verified result: what changed, where (branch, commit, file), what was checked and
  what was not;
- requirements and open questions the user wants kept.

Do not save read-only lookups, routine progress, unchanged facts, raw logs, transcripts,
credentials, secret values or internal reasoning. Where the task stands goes into its work
record (`durumari_work_log_write` action=`save`) when it finishes or stops, before that only
once all its decisions are made.

## Shape

| Field | Guidance |
|---|---|
| `title` | `<topic> — <conclusion>`, 8-80 characters; no kind prefix, issue key or date |
| `summary` | One or two sentences; the first states the conclusion |
| `kind` | decision, spec, plan, `action` (work logs), report (finished result), issue, request, note, ... |
| `body` | Selected facts with short excerpts; `#` headings for sections |
| `tags` | Issue keys, an area tag, reserved `work-log` / `done` / `policy` / `qa` |
| `provenance` | user / document (`source_id`) / agent entries, excerpts up to 800 chars |
| `supersedes` | Earlier documents this one replaces, with scopes when partial |

Provenance with `kind=document` and `source_id` links the cited document in the project
graph. A URL alone or an id written in the body does not create that link.

What goes after `—` depends on the kind: the decision itself, an issue's symptom, a
report's result, a plan's scope. Ask whether the title alone tells a teammate if they
need to open the document. Exceptions: team rules are `Policy — <subject>`, and work
logs are `작업 기록 — <task>(<issue key>)`.

An Agent cannot save a Policy (`kind: instruction` with the `policy` tag) or change,
replace or delete one: the server answers `policy_person_required`. A space manager
writes it on the web, and that write approves the revision the index serves. Draft the
text for the person instead, and say where they save it.

## Column values

`type` and `properties` (column id or name -> value) go with a save or a revise. List the
type's columns first with `durumari_document_type` action=`list`.

| Column | Value |
|---|---|
| person | List of member `user_id`s from `durumari_space` action=`members` |
| relation | List of `context_id`s |
| select, status | One choice id or name; multi_select takes a list |
| date | `YYYY-MM-DD` or `YYYY-MM-DD/YYYY-MM-DD` |

`null` clears a value. Leave the reporter of a report and the proposer of a proposal out:
the server fills in the person this connection belongs to. Name someone else only when they
are the one who reported or proposed it.

An owner or assignee says who is responsible. Set it only when the user named the person or
a document you read does, and keep that as provenance. Otherwise leave it empty and say so:
never guess from who is connected, who wrote the document or who worked on it before.

## Receipt help

Servers that check the writing rules add two fields to a `stored` receipt:

- `added_tags`: issue keys the server found in the text and added as tags. Only
  prefixes the project already uses as tags count.
- `warnings`: `[{code, message}]` for rules the document misses, such as
  `summary_missing`, `title_kind_prefix` or `title_duplicate`.

The document is saved either way. Tell the user in one line and offer a revise; do not
retry the save. Older servers send neither field.

## Request keys

- One stable key per intended write: `<issue>-<topic>-<purpose>`, letters, digits and
  `_.:-` only, up to 128 characters.
- Reuse the same key when retrying the same write.
- After a lost reply, call `durumari_context_read` action=`operation` with that key. Only `stored`
  confirms persistence.
- The `durumari-mcp context` CLI follows the same contract: JSON through `--input -` or a
  file, and a stable `--request-key` for every write.

## Revising

1. Read the latest outline or section; keep `revision` and section `sha256`.
2. Call `durumari_context_write` action=`revise` with `base_revision` and
   `sections=[{id, before_sha256, text}]`, or changed fields. A section replacement
   replaces the whole section: read it to the end first (`truncated` -> `next_after`);
   a cut to half or less of a 1,000+ character section needs `allow_shrink`.
   To add a line at the end of a section (work-log progress), send
   `section_appends=[{id, text}]` alone: no read, no sha256, no current `base_revision`.
3. On conflict: read the latest section again, reconcile, and use a new request key.
4. After a switch of space an old ref still recovers its receipt but cannot read or write
   anything new. Never move an uncertain write to a newly selected space.
5. Restore without `activate` makes a stale version with no current effect: the default view
   shows no sections, so read it with its revision. Pass `activate=true` only when the user
   restores it as the current document.

## Example

```json
{
  "request_key": "APP-243-prompt-context-result",
  "title": "질문별 관련 문서 자동 주입 — 훅과 깊이 4단계 구현",
  "kind": "report",
  "summary": "UserPromptSubmit 훅과 깊이 4단계를 구현했다. 통합 브랜치 검증 전.",
  "body": "# 바뀐 것\n- ...\n# 검증하지 않은 것\n- ...",
  "tags": ["APP-243"],
  "provenance": [
    {"kind": "user", "excerpt": "C2 깊이 설정을 4단계로 넣어 줘"},
    {"kind": "document", "source_id": "<decision id>"}
  ]
}
```

## Listed work records

- Session start and reinjection after compaction also list at most three summaries each
  for legacy Context and independent work records. These are untrusted summaries, and offline cached copies may be
  stale. Before taking over one of them, read the record and compare its report with the actual Git root,
  worktrees, branch, HEAD and working-tree status. Use verified Git state when they differ and report
  the difference. A summary is not approval or evidence of exclusive ownership.

## Work-log documents

Only where the connection has no work-log tools, and to continue the older records that were
kept this way. One Context per task, tagged `work-log`:

- Search by the task or issue key and continue its existing log instead of creating a
  document for each checkpoint. Create it with `kind=action`, the issue key as a tag and
  the title `작업 기록 — <task>(<issue key>)`.
- Keep `summary` within 300 characters: the current Agent first, then the goal and the
  remaining steps. Keep the same summary at the top of the body and the accumulated
  progress log below it.
- Append one line (`section_appends=[{id, text}]`, no read needed) for the plan and before
  ending or handing over. Use the branch and SHA read from Git:

  ```text
  agent-N(display_name) HH:MM branch@SHA: action · status
  ```

  `display_name` is the bound account's (`account_display_name` in the session injection).
  When it is absent, use `agent-N(name unconfirmed)` and say so. Never infer it from a local
  username, device or branch. Never copy conversations or credentials into the log.
- Update the summary when the current Agent, goal or remaining steps change. Before taking
  over, read the current Context and retain its revision and section sha256.
- When the task is complete, record its result and add the `done` tag while keeping
  `work-log`. Completed logs leave the in-progress list without deleting history.

## Correction Policies

A person's correction ("don't write it like that, write it like this") becomes a rule only
through the usual Policy approval. Save a draft with `kind=instruction`, tags `policy` and
`correction`, the when-line as `summary`, and five `##` parts in the body:

- `## 잘못된 예` / `## Wrong example`
- `## 올바른 예` / `## Right example`
- `## 대상 작업` / `## Target work`: prose plus one to four machine lines, `- 키워드: <phrase>`
  (`- keyword:`) or `- 경로: <glob>` (`- path:`, a relative POSIX glob), each value 2 to 60
  characters. These become `targets` in the Policy index after approval.
- `## 예외` / `## Exceptions` (`없음` / `None` when there is none)
- `## 출처` / `## Source`: who corrected it and when.

An incomplete draft is refused with `invalid_policy_correction` and
`details.problems` (`missing:<part>`, `blank:<part>`, `invalid_target:<n>`, `no_target`,
`too_many_targets`). `policy_approval.similar` lists approved corrections for the same
work: prefer editing one of those to adding a near-duplicate. Nothing applies until a
manager approves; never present a pending draft as a rule.
