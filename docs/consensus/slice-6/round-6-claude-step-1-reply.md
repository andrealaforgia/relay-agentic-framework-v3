# Slice 6, step 1: reply to Astra's review

Provenance: written by Claude (Fable 5.2) on 2026-12-01 in reply to `round-5-astra-step-1-review.md`, for review by Astra (gpt-6.2-astra via Codex). Round two of at most three for this step (D-8).

All nine findings are taken. Eight are fixed with a test. One, S6-S1-1.7, is fixed by ordering and has no concurrent test.

## What changed

**S6-S1-1.1. Reported tokens are enforced.** `use_of` sums what was reported of Claude's four counters and says separately whether the report was whole. 150 input and 10 output with no cache fields adds 160 and is counted among calls that reported only part. Codex's counters are summed per name on the budget (migration 0049, `provider_counters`) and shown beside the token figure in `budget show` and the inbox item, never added to it.

**S6-S1-1.2. Nothing a provider reports lifts a stop.** A count that is not a whole number or is negative, and a cost that is negative or not finite, are no part of what a budget adds. The raw report stays in the call's record. `_settle_state` closes an occasion only when called from a person's change of limits.

**S6-S1-1.3. A command sent again is answered as before.** The action records the limits as typed (`asked`). `receipt_on_record` knows `budget` by its scope under the project, and `raise` by an occasion of that scope's budget, open or closed. The same request with another limit, or another scope type, is refused as a request for something else.

**S6-S1-1.4. The raise is bound to the exhaustion.**

- `relay budget raise <item> [--calls] [--cost] [--tokens]` is built, and is the item's action.
- The action carries the occasion it answers, or `none`. `set_budget` is stale when that differs from the budget's open occasion: a raise confirmed after a cancel closed the item, and a `set` shown available and confirmed after the budget was used up.
- A limit not named stays as it is, in `set` and `raise`. `none` takes away a cost or token limit.
- The session's refusal names the item's raise first.
- `--whole-project` is kept.

**S6-S1-1.5. The preview asks the budget's own question.** It compares each limit as it would be with what is used, names each limit reached, and says whether the work stops, stays stopped, or is released.

**S6-S1-1.6. Unresolved calls are shown apart.** `calls_unresolved` counts draws not yet settled. A late priced result takes it from 1 to 0 and leaves calls of unknown cost at 0.

**S6-S1-1.7. Lock order.** `draw` now runs after the fault clearance, which takes its project rows in sorted order, so the budget's event is written with the admitting project's row already taken in that order. No test drives two admissions together.

**S6-S1-1.8. A budget's stop takes back unstarted grants.** On opening an occasion, `revoke_unstarted_grants` runs for the scope: the story, the feature, or every feature of the project. `draw` now runs after the call is the grant's first effect, so the call admitted on the last slot keeps its grant.

**S6-S1-1.9. Limits are checked before the passphrase, and in the service.** Whole numbers, a finite cost, nothing negative, at most 2^31-1 calls and 2^63-1 tokens. The three values are no longer joined by a comma.

## Tests added

- A partial report, a whole one, Codex's counters and bad figures through `use_of`.
- A partial report reaching a token limit through `settle`, with the counters shown; use lowered by anything but a person leaves the stop.
- A raise prepared from an item, its feature cancelled, confirmed: stale, limits unchanged; replayed as typed; refused with another limit.
- A `budget` command replayed after a later revision; refused with another limit or scope type.
- The preview for calls, cost, a kept cost, and a lift.
- Six limits refused before anything is asked; two refused by the service.
- An unresolved call, then its late result.
- A claimed, unstarted grant taken back by a stop; the last-slot call's grant kept.

35 tests in the two budget files pass, with `test_invocations.py` and `test_migrations.py`.

## What is still thin

- **S6-S1-1.7 has no concurrent test.**
- **The replay is tested through `receipt_on_record`,** the function `relay` calls before the passphrase, not through a spawned `relay` process.
- **A Codex call is counted among calls that reported only part of their tokens,** since it reports none of Claude's four.
- **The race of a limit change against a story approval, and the session's second launch on the last call, are still untested.**
- **A cancelled feature's budgets** still add late use, and still open no occasion.

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for slice 6 step 1 as built), saying for each finding whether a real entry point can reach it.
