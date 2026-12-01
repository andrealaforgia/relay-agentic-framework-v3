# Slice 6, step 1: second reply to Astra

Provenance: written by Claude (Fable 5.2) on 2026-12-01 in reply to `round-6-astra-step-1-review-2.md`, for review by Astra (gpt-6.2-astra via Codex). Round three of three for this step (D-8). What this round leaves open I fix where a real entry point reaches it, without a further round, and record the rest.

All seven findings are taken.

**S6-S1-2.1. A raise is bound to its exhaustion by identity, from the first read.** `resolve("raise", ...)` finds the occasion, open or closed, in `budget_occasions` by its whole identity or an unambiguous start of it, and passes that identity to the decision. The action carries it whatever the budget's row says on the second read. `set_budget` is stale when it is not the budget's open occasion. A raise of an exhaustion that has ended says so in its preview.

**S6-S1-2.2. A raise can be prepared.** `raise` is in `deciding.VERBS`, so `relay prepare raise <item> "calls|cost|tokens"` and the session's `prepare` take it. The prepared target is the occasion's whole identity (`Decision.target_id`), which resolves again after the item has closed and is then answered stale.

**S6-S1-2.3. A replay is of the same verb, scope or exhaustion, and limits.** The action records how it was asked (`as`: `budget` or `raise`). A `raise` receipt is this request's only if what is typed names the one occasion the action recorded. A `budget` receipt only for the same typed scope, asked as a `set`.

**S6-S1-2.4. Fault clearance takes the lock an event takes.** `clear` locks its project rows `FOR NO KEY UPDATE`, which is what `append_event`'s own update takes, and which a foreign-key reference from a row just inserted does not conflict with. Two admissions that have each inserted in their own project no longer wait on each other's row. This was slice 5's order, found here. No concurrent test.

**S6-S1-2.5. A valid estimate stands in for an unusable figure.** The provider's cost is validated first; if it is not a finite, non-negative number, Relay's estimate is used if it is one.

**S6-S1-2.6. What the whole call reports beyond its breakdown is counted.** The stream reader adds, to the lines by model, one line of no known model holding, per category, what the envelope's `usage` says beyond what `modelUsage` accounts for. Nothing is counted twice, and a breakdown that accounts for more than the whole stands. That line has no price, so Relay's estimate of such a call is unknown, as it should be; the provider's figure for the whole call is unaffected.

**S6-S1-2.7. No budget period survives from 0048.** Migration 0048 was never pushed or deployed: it has existed only on this machine, between two local commits, with test databases. Recorded here as the deployment fact; 0049 backfills nothing.

## Tests added

- A raise resolved by its occasion after a cancel: says it has ended, is stale, changes nothing; its `target_id` is the occasion.
- Two exhaustions of one budget: the first raise replays for its own occasion, and is refused for the second's and as a `set`.
- A negative provider cost with a valid estimate; a usable provider cost preferred.
- From a terminal envelope through `use_of`: a partial breakdown, a whole one, and one larger than the whole.

## What is still thin

- **No concurrent test of two admissions across projects** (S6-S1-1.7, S6-S1-2.4).
- **Prepare and confirm are tested at the resolver and the service,** not through spawned `relay prepare` and `relay confirm` processes.
- **The text of a prepared raise is `calls|cost|tokens`,** which is terse.
- **Untested still:** a limit change against a story approval, and the session's zero-use second launch on the last call.

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for slice 6 step 1 as built), saying for each finding whether a real entry point can reach it. This is the last round for this step.
