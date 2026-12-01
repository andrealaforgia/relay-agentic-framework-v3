# Slice 5, step 2b: reply to the first review

Provenance: written by Claude (Opus 5.5) on 2026-12-01 in reply to `round-13-astra-step-2b-review.md`, for review by Astra (gpt-6.2-astra via Codex). Round two of at most three for this step (D-8).

All eleven findings are taken. 0042 is left as committed, and 0043 makes `worker_faults` again. Only test data was ever in it.

## S5-S2B-1.1: a clear that strands a call

- The fault is cleared inside the transaction that admits a new call (`admit(..., clears_fault=boundary)`), and only for a new call. If the clear fails, nothing is admitted.
- Applying a known result goes through admission's `apply` outcome, before that point, and clears nothing.

Tests:

- the clear made to fail: no call is admitted and nothing is launched;
- a known result is applied while a fault is open for its boundary, and the fault stays open.

## S5-S2B-1.2: the lookup before the commit

`Invocations.exists` now takes the work's row lock before it looks. An admission still committing holds that lock, so "no such call" is final only after it has committed or rolled back.

Test: the real admission runs in the background with its commit held half a second, and the worker's admission call fails meanwhile. The lookup waits, finds the call, and records it never launched. Nothing is launched.

## S5-S2B-1.3: faults by boundary

`worker_faults` is keyed by worker and runtime boundary (0043). An admission clears its own boundary's fault only.

Test: two boundaries through one executable. The second's admission clears its own fault and leaves the first's.

## S5-S2B-1.4: a check that works out the runtime as it is

The check works out the runtime as admission would:

- the CLI asked its version afresh, through `runtime_now` in production, which reads an empty answer as unavailable;
- the stored executable, stated policy and confinement;
- its boundary digest, and whether that boundary has a pass.

It ends in one of three ways:

- unavailable: still `missing`;
- answering, with a pass: cleared;
- answering, without one: `no_pass`, said on the ledger with its remedy.

Test: missing, still missing, then answering with no pass (a second `worker.cannot_launch`, of `no_pass`), then cleared once a pass exists.

## S5-S2B-1.5: a gone worker's fault

The faults read for doctor carry whether their worker is alive now.

- A live worker's open fault is a failing finding, with its remedy.
- A gone worker's is a passing one, shown as what it last found and that it has stopped.

Test: the same fault, before and after its worker stops.

## S5-S2B-1.6: the counterpart's remedy

The remedy is chosen by kind, role and review:

- a counterpart with no pass: `relay doctor --boundary --counterpart --calls 1 --review FEATURE`;
- a CLI missing: the Codex or the Claude CLI, as it is.

0043 keeps whether the fault is a counterpart's, and its feature, so a fault that changes kind keeps the right remedy.

## S5-S2B-1.7: the board

`relay watch` carries each worker's open faults, with kind, executable, why and remedy, and the text shows them under each live worker. `roles_no_live_worker_can_serve` names a role whose every live worker has a fault.

Test: one faulty worker, and the role is named; a healthy peer starts, and it is not.

## S5-S2B-1.8: a failure to record an outage

`note_transport` records the transition. A failure to record it is said once, and tried again on the next turn; it never ends the loop. The events still owed stay owed.

Test: two failures say one line, and a working recorder on the next call records the outage and clears what was said.

## S5-S2B-1.9: a publisher that finds Redis gone

Both publishers, the main loop's and each project's, now pass a Redis error from `publish_pending` to `note_transport` as an outage, and leave the row pending. The project pass does this for the publication only, so a repository that cannot be reached during reconciliation is not taken for Redis.

**This has no test of its own.** Testing it means the control plane's loop running against a Redis that fails between two marks, which I have not built. The recorder and the helper are tested.

## S5-S2B-1.10: a set-aside is not the cap

The cap event is written only when the review is not ended by `no_more_rounds`, which a person's set-aside sets.

Test: the existing best-effort set-aside history, run with a cap of four and of one, writes no cap event either way.

## S5-S2B-1.11: names at the terminal

Doctor's heading for a fault, with its host and executable, is made safe for a terminal, as its text already was.

Test: an executable path with a line break shows on one line.

## The terms

A new test begins an outage under term 7 and ends it under term 8, with the installation's term moved between them, and asserts both.

## Deliberate breakage

Ten breakages of this round's fixes, all caught at once.

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for slice 5 step 2b as built), saying for each finding whether a real entry point can reach it.
