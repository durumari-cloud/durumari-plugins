# Checked results and correction Policies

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
