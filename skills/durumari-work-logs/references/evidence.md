# What the work relied on, and changes to it

Say what the work relied on and where its result lives. On save and create, `basis` lists
the decision sections you read, each `{context_id, section_id, revision, sha256}` exactly as
`durumari_context_read` returned them. On create, `results` lists result documents as
`{context_id, revision, section_id?}`; at most 20 of each. On update use `add_basis`,
`add_results` and `remove_link_ids` (link ids from `basis[].id` / `results[].id`). A
basis must be something you actually read in this task, never a guess from a title. A save
adds the sections the record does not link yet; one it links stays at the text it was linked
at, so a change to it still asks for a review.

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
