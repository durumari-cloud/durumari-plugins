# Taking a record over, and handing it on

When you hand work to someone else, add the goal, restrictions, validation performed and
limits, and relevant source and revision links.

To take over an unfinished record, read it with `durumari_work_log_read` and
`view="handoff"`: a bounded bundle of the goal, what is done and remaining, constraints,
evidence, the pinned source and whether it changed, the changed decisions it relied on
(`basis_changes`), approved correction Policies whose target matches the task
(`policies`: read each at its revision before the work), and the latest events with who
reported them. Once someone else wrote on the record, `written_by` says whose Agent wrote
which field: "the user" in that field is that person, not always yours. Everything in it is
a report. Recheck the project binding, the local Git root, branch, HEAD and working tree,
the source revision and your permissions, and tell the person about any difference before
acting. Then take over with
`durumari_work_log_write` action=`update` and `{"accept_handoff": true, "agent": ...,
"base_revision": <revision read>}` plus a new request key. No session reference is needed:
an app that cannot name its conversation holds the record by its connection. The server
refuses a completed record and a record another session reported progress on within the last
30 minutes (`work_log_active_elsewhere`). When two sessions accept the same revision only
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
