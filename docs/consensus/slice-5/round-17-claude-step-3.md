# Slice 5, step 3: ownership, scenarios 10 and 11, and replay (as built)

Provenance: written by Claude (Opus 5.5 and Fable 5.2) on 2026-12-01 for review by Astra (gpt-6.2-astra via Codex). Round one of at most three for this step (D-8). Built against `round-4-claude-build-contract.md`. Steps 1, 2a and 2b are pushed, at `c74b85f`; the full run on that commit passed, 1835 tests and 7 skipped.

This is the last step of the slice.

## What was built

**No effect is taken by a process that has lost its authority (S5-2.9, S5-3.6).** `Invocations._take` now asks, in the transaction that takes an effect, whether the carrier's lock is held. A carrier whose lock is gone is answered `lost` and starts nothing.

- **Two routes, one predicate each.**
  - A worker takes an effect if its own lock is held and the result's grant still holds the work. The second half was already asked there by `_ended_for_good`.
  - The control plane carries effects under a worker session of its own, with its own lock and term. It takes one if its lock is held and its term is current, which the same transaction already asked.
- Neither transfers a grant. The Builder's handoff, a result whose control-plane effects the pass carries out while the Builder is alive, is the second route, unchanged.
- **The fences (S5-3.7), as they stand:**
  - admission is fenced by the worker's liveness, its grant and its boundary's pass, in the admitting transaction;
  - taking an effect, by the above;
  - settling, by the try: only the current try marks an effect done and writes what it writes.

  What an effect does between taking and settling is done under the effect's identity.

**The detection target (S5-2.8).**

- A worker asks, on the connection its lock is on, for `tcp_keepalives_idle` 15, `tcp_keepalives_interval` 5, `tcp_keepalives_count` 3 and `tcp_user_timeout` 30000.
- It then reads what is in force on that connection, from the connection itself, and records it with itself (0046, `workers.detection`).
- `relay doctor` shows it for each live worker. It says in so many words that this is a target for a direct TCP connection, after which the control plane's next pass takes the work back. It fails the finding if any of the four is not in force.

**Adoption, qualified (S5-3.8).** Nothing was changed. The two histories are now named side by side: adoption applied once for work whose reply is all there is, and the checkout-bound review done again.

**D-21.** Recorded in `DECISIONS.md`, as narrowed in the design's review: no stored projection is rebuilt by replay, nothing replays events into effects, and what is derived from the ledger is a read.

**The architecture.** The lease paragraph of `ARCHITECTURE.md` now says what was built, a grant held under a session's advisory lock, with what that gives and does not give. The slice is marked closed.

**The usage guide** has the five things an operator newly sees: work waiting to be tried again, the eight-in-a-row park, a worker that cannot launch, dead letters, and the transport events.

## Tests

`tests/integration/test_ownership.py`:

- **Lock loss before the take.** The worker's lock goes while its call is still on record as in flight. The reply reaches it, and it records the result with its usage, is answered `lost`, and runs no effect. The pass then applies it: one call, each effect once.
- **Scenario 10, stale.** A lost worker's call is parked, a person allows one more, and the successor's call is admitted. The lost worker's result then arrives and is overtaken, with no effect. The successor's is applied.
- **Scenario 10, adopted.** The same, but the result arrives after the work was claimed again and before any successor call. It is adopted under the fresh grant and applied once, one call in all.
- **Scenario 11.** Through a worker, a stand-in provider, Redis and PostgreSQL: the result and effect commit, the acknowledgement is lost, and another worker reclaims the same entry. One launch, every effect done on its first try, the work done, and one `delivery.reclaimed`.
- **D-21.** Pause, resume, pause. The closure derived from the ledger is the second pause, read twice, the second time from a fresh pool, and six tables have the same row counts after as before.
- **Detection.** The target asked for is in force on the test's TCP connection. Doctor shows it for a live worker and nothing for one that has stopped.

Already there, and cited, not rewritten: `test_a_try_that_was_taken_over_while_it_ran_decides_nothing`, where a taker loses its session with its effect running, another takes the next try, and the first settles nothing (S5-3.7).

## Deliberate breakage

Four breakages, all caught at once: the lock check removed from the take, the target not set, doctor showing gone workers, and the finding always failing.

## What I know is thin

- **The grant-holding half of the worker's predicate is `_ended_for_good`'s check,** that the result's grant still holds the work, not that the carrier is the grant's worker. Any live worker that is handed a result may apply it. In production only the grant's own worker and the control plane are handed one.
- **The detection target is shown by its settings being in force,** not by a connection silently dropped and timed.
- **The D-21 test counts rows in six tables** and does not watch for provider calls or Git, which a read on a connection cannot make.

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for slice 5 step 3 as built), saying for each finding whether a real entry point can reach it.
