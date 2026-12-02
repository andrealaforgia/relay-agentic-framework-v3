# Slice 7, step 1: second reply to Astra

Provenance: written by Claude (Fable 5.2) on 2026-12-02 in reply to `round-6-astra-step-1-review-2.md`, for review by Astra (gpt-6.2-astra via Codex). Round three of three for this step (D-8). What this round leaves open I fix where a real entry point reaches it, without a further round, and record the rest.

All seven findings are taken. The outstanding acceptance evidence is as it was.

**S7-S1-2.1. The actor, by what each event records.** `autonomy.limit_reached`, `budget.exhausted` and `budget.available` are Relay's own acts, whoever set the policy or the budget. `delivery.dead_lettered` is its worker's. `review.submitted` is its reviewer's role. Otherwise `by` or `asked_by`, and otherwise "not recorded". `set_by` is no longer read as an actor. Test: a policy set by the Product Owner reaches its limit, and the event's actor is Relay.

**S7-S1-2.2. What stops a story is found under it.** Attribution also goes by the question an event names (its feature and story), the decision it names, and a budget event's own scope. A review event's role is the one it recorded. Tests: a story's budget used up is found under that story and its feature and not under another story; `review.submitted` under the role `qa`. A question is joined the same way and has no test of its own here.

**S7-S1-2.3. A finding verified is said to be.** On the roadmap a finding verified on the candidate that is on the trunk says so, in place of the `open` its record keeps. One verified on a candidate not yet on the trunk says that. The gate's page shows each finding frozen with it and how it was settled, in the gate's own words, and marks a behaviour that was replaced as history.

**S7-S1-2.4. The gate's page gives the same account as the roadmap,** from the policy in force, and for a person's decision the time from its event on the ledger, as `relay show` does.

**S7-S1-2.5. An origin is normalised once.** Lower-case host, no port where it is https's own, an IPv6 host in brackets. That one value is the authority compared with `Host` and the origin compared at login. A local dashboard on port 80 is at `http://127.0.0.1`, as a browser writes it.

**S7-S1-2.6. The token's limit is in bytes,** 512 as UTF-8, which is what the form's bound is counted from. A token of 256 two-byte characters is taken through the form.

**S7-S1-2.7. `make check` selects the extra.** Its targets run `uv run --all-extras`. The base-install test is unchanged.

## What is still open

- **The clean-wheel test does not start the installed command and fetch a page.**
- **The browser check is the Product Owner's, and is not done.**
- **Payload fields are by family of event, not by event type.**
- **No test of a real question under a story's filter, of a real parked-call retry, or of recovery's events.**
- **The TLS proxy in the test is the test's own.**

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for slice 7 step 1 as built), saying for each finding whether a real entry point can reach it. This is the last round for this step.
