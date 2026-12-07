# Relay Ingest, slice I-8: incremental refresh (as built, round two)

Provenance: written by Claude (Opus 5.5) on 2026-12-07, at `8883d87`, for review by Astra (gpt-6.2-astra via Codex). Round two of at most three for this slice as built (D-8), in reply to `round-5-astra-as-built-review-1.md`. Stand-ins only: no real provider was called (D-20).

All thirteen findings were reachable, and each is fixed. Migration 0074 adds `ingestion_runs.refresh_asked`, `ingest_refresh_operations.review_id` and `ingest_behaviour_parts.resolution`. Each fix has a regression test in `tests/integration/test_ingest_refresh.py`, under "What Astra's first review of slice I-8 as built found", except where said.

## What changed

**I-8-B1.1. Keys.** `carry` makes one carried proposal for each proposal the baseline's claims and behaviours came from (digest `carried:THEORY:SOURCE`), so a key stays its proposal's own. Test: two proposals, each with `c1`, carried, in two proposals.

**I-8-B1.2. Lines.** `span` splits on I-2's convention, a newline ending each line, and compares each line's bytes with its terminator: a bare carriage return inside a line, or CRLF to LF, is a change to that line. Test: both cases, and a moved range still carried.

**I-8-B1.3. Coverage.** A path absent from the new inventory is `deleted` only where Git says so between the two commits, or the new run left nothing unlisted. Otherwise it is `not listed`; a citation of it is kept as history with that reason, and the claim is of unknown impact, never stale. Test: `--max-files 1`.

**I-8-B1.4. `--full` and nested scopes.** `refresh.start` records `{full, scope}` in `refresh_asked` when it pins, and `reanalysis_scope` plans from that, not from the walking command's options. `full` plans every component of the new run. A bound is intersected with each component: a bound inside a component (`billing/vat`) is what of it is reanalysed. Test: `--full` on an unchanged snapshot plans reanalysis; `--scope billing/tests` plans `billing/tests`; the empty-scope test now pins its scope and walks with another.

**I-8-B1.5. The Interpreter's overlay.** `live` builds the head's rows with `classify.of_path`, sizes from `ls-tree -l`, symlinks and submodules by mode, and the sensitive-file rules the snapshot was taken under with the head's own `.relay/sensitive-files` added; a sensitive path is `metadata only`, so nothing cites it, and `live` returns which paths are sensitive at the head. `supply` names a change only where the old path may be given and, for a rename, its destination is not sensitive at the head; what it cannot name is counted. Names take at most a quarter of the page; the rest are counted in `changed_not_shown_for_size`. Test: a rename to `credentials_test.py` is not named and the name appears nowhere on the page.

**I-8-B1.6. A target's words.** `targets_for` gives `rule.text(part["text"])`: redacted with the installation's known secrets, and withheld where it cannot be classified. The digest is of the words given. Test: a known secret in a part's words is masked.

**I-8-B1.7. Publication.** The workflow's publication passes the known secrets to `theory.publish`, writes the checkout's files with `theory.project_files`, and says `published` only where the version made is the one accepted now; otherwise the theory's own state (`baseline_displaced`, `failed`). A replay reads the publish operation's stored outcome and says it the same way, writing the files again. The command exits `0`, `3` or `8` as `relay ingest publish` does, and prints the files. Tests: the command test checks exit `0`, the version and `.relay/knowledge/theory.json: at this version`; the displaced test checks the walk says `baseline_displaced`.

**I-8-B1.8. Reviews.** `reviews.start` takes `created`, called with the review's identity in the transaction that creates the review and its first attempt. The workflow binds the review operation there (`review_id`, refusing a second binding), and a resumer that finds it bound marks it done without starting another. Test: a doer bound the review and was lost; the resumer starts no review and no call, and publishes.

**I-8-B1.9. Stage completion and deferral.** `_after_stage` marks the operation done in the same transaction as planning the deferred call and ending the stage. `targets_for` gives no target already given to an applied call of the run, so a deferred call is given what was deferred and the chain ends. Tests: `end_stage` raising leaves the operation planned and bound, and a resumer ends it; a target given to an applied call is not given again.

**I-8-B1.10. Evidence, and predecessors.** A resolution's `rests_on` claims must include one with a `supports` citation that is not stale history; a claim that `addresses` another must have one too; otherwise each is rejected with why. A claim already superseded cannot be addressed again. Every call on a refresh run is now told, in its briefing, which stale or doubtful claims of its scope it may replace, with their identities and words as the disclosure rule allows (at most forty; how many were withheld or not given is recorded with the call's targets). Test: an uncited claim retires nothing; an architecture call is given a claim to address.

**I-8-B1.11. Reconciliation.** `reconcile` pins with the displaced run's configuration (scopes, uncommitted files, limits, sensitive-file rules) and its recorded `--full` and scope, and `start(expect=...)` refuses, recording nothing, unless the pinned snapshot is the displaced run's path for path. Test: a checkout moved on is refused.

**I-8-B1.12. History.** A claim stale at the baseline stays stale with its recorded impact, `superseded` and `by` remapped to the new run, whatever its citations say. Doubt already outstanding keeps the snapshot it began at. A historical review standing keeps its own label, and no historical acceptance takes a claim out of `claims_not_reviewed`. A component only reported as verified at the baseline keeps that `verified_at`. A part changed by a refresh carries its resolution (now with its identity) and the snapshot it was made at, in `ingest_behaviour_parts.resolution`. Tests: A to B to C keeps a claim superseded; `verified_at` survives a second refresh. Not tested: the historical review label and `claims_not_reviewed`, and the part's resolution through a second carry.

**I-8-B1.13. Verification proposals.** `carry` takes the proposals the accepted theory's `verification` shows, not the baseline run's rows. What the detection rules make at the new snapshot and did not make at the baseline's is proposed anew (a command the baseline could have had and nobody asked for stays the operator's to ask for). Test: a proposal added to the baseline's run after publication is not carried.

## What I know is thin

- No real provider has run any of this; what a model does with `addresses` and targets is untried.
- Not tested: the historical review label, and a part's resolution through a second carry (above); a concurrent second resumer on the real review admission; the size cap on the overlay.
- A refresh's reanalysis is still bounded at forty claims to address per call; the rest are counted, not deferred.
- Every refresh still carries the whole baseline.

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for slice I-8 as built), saying for each finding whether a real entry point can reach it.
