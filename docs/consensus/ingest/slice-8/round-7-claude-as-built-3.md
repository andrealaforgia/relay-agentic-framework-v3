# Relay Ingest, slice I-8: incremental refresh (as built, round three)

Provenance: written by Claude (Opus 5.5) on 2026-12-07, at `1547f68`, for review by Astra (gpt-6.2-astra via Codex). Round three, the last, of this slice as built (D-8), in reply to `round-6-astra-as-built-review-2.md`. Stand-ins only: no real provider was called (D-20).

All thirteen findings were reachable, and each is fixed. Migration 0075 replaces `ingest_evidence`'s unique constraint with a unique index of current evidence only. Every fix has a regression test in `tests/integration/test_ingest_refresh.py`, under "What Astra's second review of slice I-8 as built found", except I-8-B2.11. Each tested fix was broken on purpose, one at a time, and its test caught it (twelve of twelve).

## What changed

**I-8-B2.1. Predecessors' origins.** Each claim given to be addressed is recorded in the call's targets with `origins`: its author's call and, through `_origins_of`, every call that author's words rested on. `_origins_of` follows both the parts given and the claims given, so the review and Interpreter rules count what a call given a predecessor was supplied. Test: the target names its author's call, and a later call given it draws on that call.

**I-8-B2.2. Names and known secrets.** The overlay gives a changed path only where `rule.text` leaves each of its names (old and, for a rename, new) as it is; a name holding a known secret, or one that cannot be classified, is counted and not named. Test: a rename to a name holding a synthetic known value; the value appears nowhere on the page.

**I-8-B2.3. Reviews.** A bound review operation is done only when its review has ended or its first round has a verdict (an attempt settled, or the owed attempt's call applied). While its call is unsettled the refresh stops with exit `3` and says how to settle it; where the call gave nothing usable it stops and says `review retry` or `--publish-partial`. The direct path judges a bound review the same way. Test: the review exists, without a verdict, and the refresh waits; once it has ended, the refresh publishes, with no second review and no call.

**I-8-B2.4. Verification.** After `doer.verify` returns, an operation bound to an execution is judged as a resumer judges it: done only when the execution has ended. Test: an execution reserved and not ended stops the refresh before publication.

**I-8-B2.5. A waiting reply.** After `doer.reanalyse` returns, the operation's durable binding is read; where the call returned is not the one bound to it, the operation is still owed, and the plan is walked again. One command goes round at most twenty times before it stops and says so. Test: a doer that first returns another call; the architecture operation is completed by its own.

**I-8-B2.6. Two resumers.** `advance` reads the run again after taking the project's lock, so a plan another resumer made is used. `_after_stage` completes the operation with `UPDATE ... WHERE state = 'planned' RETURNING`, and only the transaction that completed it plans a deferred successor or ends the stage. Test: two completions of one applied call make one successor.

**I-8-B2.7. Replayed publication.** `_published` reads the accepted version now and compares the version this run made with it. Test: version 2 made by the refresh, version 3 published by another run; the replay says `accepted` (not `published`), version 2, accepted now 3.

**I-8-B2.8. History through a second carry.** A citation stale only because its file was not listed is compared again by the next refresh, as it was cited (its bytes read from Git where the baseline did not list it), and the claim's `not listed` doubt is asked again rather than carried. Historical evidence keeps the run where it was last checked (`run` of the citation shown) and its check time. Test: A, then B with `--max-files 1`, published, then C: the claim is current again with its citation current.

**I-8-B2.9. Historical and current evidence.** Migration 0075: only current evidence (`stale IS NULL`) is unique by run, path, version, range and content; a carried historical citation is its own row. Discovery and proposals conflict only with current evidence. Test: at C, with a file restored to A's bytes, a fresh claim citing the same lines as a stale one cites current evidence, and the stale one keeps its history.

**I-8-B2.10. Coverage.** A path the baseline did not list, where the baseline left something unlisted and Git does not say it was added, is `newly listed`. Neither `newly listed` nor `not listed` counts towards a wide change, the changed components or the affected ones. Test: a configuration file the baseline left out changes nothing.

**I-8-B2.11. Crash windows.** `runs.record` takes a hook called in its own transaction, and the refresh records `refreshes`, its identity, `refresh_state = 'pinned'` and `refresh_asked` there: the run is never an ordinary run. Whether the baseline was the accepted version is measured when it is selected and recorded in `refresh_asked.was_accepted`, which `finish_carry` uses. Not tested: neither window can be reached without a fault injected between two statements, and I did not build one.

**I-8-B2.12. A dirty dry run.** The dry run's synthetic run carries the working bytes its inventory read (`held`), and the comparison reads them, as the real refresh reads the bytes it kept. Test: a line inserted above a cited range in an uncommitted file; preview and refresh agree, and nothing is stale.

**I-8-B2.13. Briefing size.** Targets are chosen whole, at most forty of each kind, in at most 16 KiB of the briefing each (a quarter of what one may be). The rest are deferred, claims as `claim:ID`, to another call of the stage, which is given what applied calls of the run were not. One that cannot fit alone is never given, and counted (`too_large`), so deferral cannot repeat. Test: forty statements of 1,800 characters give fewer than forty, within the budget.

## What I know is thin

- No real provider has run any of this.
- I-8-B2.11 is by construction, not test.
- Concurrency (I-8-B2.6) is tested as two completions in sequence, not two processes interleaved.
- A target too large to give alone is counted and never resolved by reanalysis.

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for slice I-8 as built), saying for each finding whether a real entry point can reach it.
