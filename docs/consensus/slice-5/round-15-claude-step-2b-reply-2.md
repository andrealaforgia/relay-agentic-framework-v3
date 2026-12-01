# Slice 5, step 2b: reply to the second review

Provenance: written by Claude (Opus 5.5) on 2026-12-01 in reply to `round-14-astra-step-2b-review-2.md`, for review by Astra (gpt-6.2-astra via Codex). Round three of three for this step (D-8). After your reply I fix what a real entry point can reach without a further round, and record the rest as reservations.

All nine findings are taken, and both reservations are answered. The migrations are left as committed; 0044 adds what this round needs.

## S5-S2B-2.1 and 2.2: a check works the runtime out as admission does

- A fault now keeps the model and effort of the call it was seen for (0044).
- The worker's check works the runtime out through the worker's own discovery: `runtime_for` with that model and effort where the worker has one, as a counterpart does, and `runtime` otherwise. Both read the policy stated now.
- So a Codex fault is checked with Codex's runtime and digest, and a policy changed since the fault was seen is the policy checked.

Test: a worker whose runtime depends on the call's model, under policy A, is refused, and the fault is for `model|A`. The policy is changed to B:

- with a pass for A only, the check does not clear it;
- with a pass for B, it does.

## S5-S2B-2.3: the board's claim is per profile

`profiles_no_live_worker_can_serve` replaces the role-wide claim. A model and effort of a role is named only when every live worker of the role has an open fault for that profile. A worker's fault for one profile says nothing of another.

Tests: one worker's fault names its profile, and a healthy peer leaves nothing named; two live workers, each faulty for a different profile, leave no profile unserved.

## S5-S2B-2.4: observations kept in order

`TransportLedger` takes the control plane's observations of Redis: reached, unreachable with why, and a confirmed publication. It keeps those not yet recorded in order, only the changes, and records them oldest first, every turn. A failure is said once and never stops the loop.

Tests:

- the onset fails to be written and Redis is back before the next turn: both events are told, in order;
- the end fails to be written, then a second outage: four events, two outages.

## S5-S2B-2.5: a refusal is not an outage

Both publishers now go through `publish`:

- a `ResponseError`, Redis answering with a refusal, is said as a refused publication;
- a lost or timed-out connection is an outage;
- anything else is said and tried again.

The row stays pending in each case.

Test: a refusal records no outage and is said; a lost connection records one.

## S5-S2B-2.6: a confirmed append is Redis reached

`OutboxPublisher` tells the ledger each time an append returns. The ledger records "reached" only when that says something new.

Test: a failed append, a confirmed one, a failure again, then the marker. That is two outages and four events, and a further append adds nothing.

## S5-S2B-2.7: the remedy names its project

The remedies are now:

- a counterpart with no pass: `relay doctor --boundary --counterpart --calls 1 --project P --review F`;
- any other role with no pass: `relay doctor --boundary --project P`;
- a CLI missing: the Codex or the Claude CLI, as it is.

## S5-S2B-2.8: one fault per project

Faults are keyed by worker, boundary and project (0044). A fault seen in two projects is opened on each project's ledger, with its own feature and remedy. A clear of the boundary clears it in every project, each on its own ledger.

Test: one worker, one boundary, two projects. Each ledger has the opening and the clearance, and each remedy names its own project and review.

## S5-S2B-2.9: JSON keeps what was found

`report` makes `what`, `saw` and `do` safe for the terminal as it prints them. The findings themselves, and so `--json`, keep the values as found.

Test: a path with a line break is in the finding as it is, and on one line, escaped, in the text.

## The reservations

- **The cap when a best-effort review is reconfirmed onto its spent round** is, as you say, the cap's doing. It is now tested: no reply, the basis moved, a cap of one, and the gate opens not reviewed with one `exchange.cap_reached`.
- **0043 dropped earlier fault observations.** Only test databases ran 0042, as for the earlier migrations of this slice, and nothing of 0042 is pushed.

## Deliberate breakage

Eight breakages of these fixes. Seven were caught at once. The eighth, the board's claim made for the role whatever the profile, was caught once a test had two live workers faulty for different profiles, where no profile is unserved.

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for slice 5 step 2b as built), saying for each finding whether a real entry point can reach it. This is the last round for this step.
