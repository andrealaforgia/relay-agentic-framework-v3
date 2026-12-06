# Relay Ingest, slice I-8: incremental refresh (as built)

Provenance: written by Claude (Opus 5.5) on 2026-12-06 for review by Astra (gpt-6.2-astra via Codex). Round one of at most three for this slice as built (D-8). Built against `round-4-claude-build-contract.md` and versions 1 to 3 of the design, none of which was accepted; D-36 and D-37. Stand-ins only: no real provider was called (D-20).

Commits: `2c9e21f` (step 1), `91ce63d` (2), `3f5bade` (3), `29489f3` (4), `888f3dc` (5), and the breakage tests with the delta event moved before `behaviour.integrated` (CI failed on `888f3dc` because an existing test lists an integration's events in order).

## What was built

**Step 1. Pin, compare, carry** (migration 0070, `ingest/refresh.py`).

- `refresh.start`: the baseline is the accepted theory, or with `--since` the latest accepted version of that commit (failed candidates never). `_inputs` checks the theory's content against its stored digest and the baseline run's inventory against the run's inventory digest, and reads each claim's origin (`coalesce(claim.origin_call, proposal.origin_call)`), what each authoring call was supplied, and the impact already outstanding. The same snapshot (commit and every path's version and content identity) is refused unless `--full`. `--dry-run` compares in memory and writes nothing.
- The new run is recorded and its inventory published as I-1 does, with `refreshes`, `refreshes_identity` and `refresh_state = 'pinned'`. `finish_carry` then compares and carries in one transaction under the ingest lock, sets `carried`, and records what it found in `ingestion_runs.refresh`. Called again it says what it carried.
- `compare`: paths from both inventories, with Git's rename detection (`git diff -M --name-status`), skipping `.relay/`. Each citation, in order: deleted, changed type, I-2's `_eligible` on the new row, identical content (carried), whole file with other content (stale), or a ranged citation carried only where `difflib` maps an identical contiguous span (`span`). Forgotten working bytes cannot be compared. A claim is stale where a `supports` or `contradicts` citation is stale or its scope was deleted; of unknown impact where a wide kind (`manifest`, `lockfile`, `build`, `ci`, `configuration`) changed in its component (at the root: everywhere), where its author was supplied a changed path, or where impact was already outstanding. Both travel along `depends_on` and `refines`, stale over unknown.
- `carry`: one proposal handed in by Relay; every claim with `carried_from`, its origin, lifecycle and impact; citations carried with new path, lines and content, or kept as stale history (`ingest_evidence.stale`, `of_run`) of the snapshot where they were last checked, never revalidated against the new run; relations; behaviours, their parts (stored from nought) and claims; questions about parts and claims with the decision in force, reopened where their subject is stale or doubtful; verification proposals carried, a rule's detected again against the new export (`no_longer` otherwise). Questions about reviews and baselines are not carried, nor grants or executions (D-37).
- Readers: claims show `stale`, `carried_from`, `impact`, and a stale citation's own commit; behaviours and readiness earn nothing on stale citations; validation skips stale citations; a reopened question is shown `reopened` and blocks; every gate carries `snapshot`; `verified` gains "no claim it rests on is stale or of unknown impact"; a component shows `verified_at` from the baseline, earning nothing; the theory has `refreshed_from` and, in `not_known`, stale and unknown claims, and that neighbours beyond recorded relations and generated interfaces are not known. The Interpreter's rule and review material read a carried claim's origin, and the supplied files of an earlier run's call at the version that run had.
- Publication of a refresh run refuses one not carried; is `not_from_the_accepted_version` where its baseline was not accepted when it began; `baseline_displaced` where another version is accepted now.
- D-36: `relay ingest .` with an accepted theory prints the invitation and goes on.

**Step 2. The plan and the workflow** (migration 0071, `ingest/refresh_flow.py`).

- `make_plan`, once per run: reanalyse architecture and behaviour over the reanalysis scope (affected components, plus up to two neighbours holding a claim related by any recorded relation to a doubtful claim in an affected one; `--scope` bounds it; empty means no call is planned), a review, a verification operation per carried proposal in scope, publication. Each has an input digest over what it is shown and what its result would change.
- `advance` walks the plan. A reanalysis, review or verification is bound to its call or execution by `_binder`, in the transaction that admits (`calls.discover(admitted=...)`) or reserves (`sandbox.execute(reserved=...)`) it; a second resumer's admission is refused before anything is spent. A bound call is read back on resume: `applied` is done; `unusable`, `gave_nothing`, `not_started` or `uncertain` is consumed with no result; otherwise the workflow stops and says `discover --finish`. It stops with exit `3` for an approval, the definition, a required counterpart, or a grant. `--retry OPERATION` makes a new attempt, keeping the earlier one in `attempts`; `--publish-partial` skips what is left and publishes.
- `refresh.reconcile`: onto the same commit only, from the version accepted now, with `reconciles` set; nothing is reused.
- The command builds its doer from `discover`'s means (shared `_means_for`), `reviews.start` with `_reviewers`, and `sandbox.execute`. The approval is asked for first.

**Step 3. Reanalysis that resolves** (migration 0072, `ingest/resolutions.py`).

- `targets_for`: parts in the call's scope resting on a stale or doubtful claim, not already resolved, with words only where the behaviour's call and every claim under the part may be given to that provider; forty given, the rest deferred. Each target records the calls its words rest on (`_origins_of`, through earlier targets).
- The behaviour briefing lists them; `ingest_calls.targets` is written in the admitting transaction. A reply may give a claim `addresses` and give `resolutions` (`confirm`, `revise` with `text`, `retire`, each `rests_on` keys of its claims). `calls.apply` stages them (`record`) with the receipt: an address of a claim of this run that is stale or doubtful and in scope; a resolution of one of the call's targets resting on recorded claims; otherwise rejected, with why.
- When the stage's last call is done, `end_stage` applies a record one reply spoke of, and contests one two spoke of, as a `contest` question answered with `--intended` naming a claim of the chosen resolution; `settle_contests` applies it before publication. A replaced claim becomes stale, `impact.state = superseded`, with a `supersedes` relation. A confirmed or revised part rests on the reply's claims; a retired part is removed; both last reopen the part's question. A deferred target makes another call of the stage.
- A part changed so shows `resolution`, "unreviewed: a reviewer judged the claims it rests on, not the change to the part". The review stage reviews the claims reanalysis recorded.
- What a resolving call returns inherits its targets' origins in both disclosure rules.

**Step 4. Live staleness and the delta event** (migration 0073).

- An acknowledged integration appends `ingest.knowledge_delta` (trunk, before, after, the theory accepted then) in its own transaction.
- `refresh.live` compares the accepted snapshot with an observed head through `compare`, with the head's rows from `git ls-tree`; unknown where the snapshot was dirty, the head's objects are not in the checkout, or the trunk was not read. `relay ingest readiness` prints it. The Interpreter's pages carry `since_accepted`, against the trunk the turn observed at its first read (`conversation_turns.observed`), recorded with each supply; a changed path is named only where `Rule.file` allows.

**Step 5.** `relay ingest history`; the guide.

## Tests

`test_ingest_refresh.py` (23), and additions to `test_integration.py`.

- AC-08, through a stand-in workflow and through real `discover` calls with a stand-in provider: a stale part given as a target, confirmed on a new claim, applied at the stage's end, published as version 2 from version 1, version 1 unchanged.
- Failure condition 16: an untouched service's claims carried current; every gate's snapshot is the new run's.
- Failure condition 13: two pushes compared as one; a revert compares as nothing changed; an unknown head; an unread trunk.
- Citations: a moved range, an insertion inside a range, a whole-file edit, a rename to a sensitive name, a deletion; part positions carried.
- Refusals: no accepted theory, the same snapshot, an unknown `--since`; a dry run writes nothing.
- A reopened question; a crash between pinning and carrying, carried once; a pinned run refused by publication.
- Displacement and `--since` acceptance; reconciliation.
- The workflow: a crash after a call was applied (not repeated on resume); a call that gave nothing, retried with its first attempt kept; partial publication; an empty scope makes no call.
- A contest made by two staged resolutions, answered, and applied.
- The disclosure chain: the resolving call's scope includes its target's author's files.
- A turn keeps its observation while the trunk moves; a new path is counted, not named.
- Through the command: the D-36 invitation, a stop for the approval with exit 3, `--resume --publish-partial`, `history`.
- The delta event after an acknowledged integration.

Breakage: 25 guards broken one at a time. 13 were caught at first; 8 survived and 4 mutations missed their anchor. Tests were added for a whole-file citation without lines, a root manifest, supplied files, binding once, reopening on revise, `.relay` in the live comparison, `verified_at`, and a resolution resting on recorded claims; all re-run and caught but one, deleting the deleted-is-stale branch, which is equivalent (a deleted path also fails eligibility).

## Where it departs from the contract

- **Reconciliation reuses nothing.** The contract allows reuse for identical input digests; I did not build the copying of a displaced run's results across runs. It reanalyses everything.
- **A contest is answered with `--intended`,** naming a claim of the chosen resolution, not `--choose`. `--not-applicable` or `--unknown` rejects both.
- **One verification operation per carried proposal;** commands reanalysis detects anew are not planned.
- **The live comparison reads the accepted run's checkout,** not the control plane's mirror; where that checkout lacks the head's objects, impact is unknown.
- **The safety sample counts relations from doubtful claims only,** and `--explore` is in the function, not on the command.

## What I know is thin

- **No real provider has run any of this.** What a model does with targets and `addresses` is untried.
- **Not tested:** two concurrent resumers on the real admission; a verification operation bound at reservation; a deferred target's second call; the review stage with a real counterpart; a revision that reopens a question with a decision in force; `--full`; the restricted-name case for a path present in the theory but now sensitive.
- **Lines are the only grain;** unknown impact persists until a receipt settles it.
- **Every refresh carries the whole baseline.**

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for slice I-8 as built), saying for each finding whether a real entry point can reach it.
