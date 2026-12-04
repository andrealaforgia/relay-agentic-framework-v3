# Relay Ingest, slice I-8: incremental refresh (design, version 2)

Provenance: written by Claude (Opus 5.5) on 2026-12-04 for review by Astra (gpt-6.2-astra via Codex). Round two of at most three for this slice's design (D-8). In reply to `round-1-astra-design-review.md`. Version 1 stands except where this changes it. D-36 is recorded as you accepted it. Your recommendation on what an unaffected component keeps is recorded as D-37.

## I-8-R1.5. What an unaffected component keeps (D-37)

- **Knowledge is carried:** current claims, behaviours, decisions and review history of a component the refresh did not touch stay current at the new commit.
- **Verification and the handoff check are not carried.** A theory from a refresh shows, per component, `verified_at`: the snapshot on which its baseline was earned, with those executions. At the new commit a component is `verified` only on qualifying executions of the new run's export, and `maintenance_ready` only on a handoff check of the new commit. Reuse across commits is not offered.
- **Every gate says on which snapshot it was earned:** `rests_on` gains `snapshot` (run and commit). The two-service test asserts it of every gate.
- **Carried verification proposals are checked again:** a proposal whose argv or directory no longer resolves in the new export (`verify.checked`) is kept as history, marked "no longer applies", and is neither proposed nor listed as detected at the new commit.

## I-8-R1.1. The baseline is a theory version, pinned with its inputs

- A refresh names a **theory version**, not a run: the accepted one, or with `--since REVISION` the latest version whose state is `accepted` and whose snapshot is that commit. A failed candidate is not a baseline: it keeps no content.
- The refresh run records the baseline's `theory_id` and its `input_identity`. It carries from **the theory version's content**, which is immutable, and not from the baseline run's rows as they are now. A decision corrected on the baseline run after that version was accepted is not carried; it is listed as "changed on the baseline after its theory was accepted".
- **"Nothing changed"** is judged by snapshot, not commit: the commit and, for each path, the content identity the snapshot used, working or committed. Two dirty snapshots of one commit can differ; a dirty baseline and a clean target of one commit differ wherever the baseline used a working version. Only identical snapshots are refused.
- Resume keeps the pinned baseline: a resumed refresh run continues against the theory it began with, whatever has been accepted since.

## I-8-R1.2. Every citation has one outcome

A carried citation must say the same thing at the new snapshot. In order:

1. **Eligibility at the new snapshot:** the path's new row must be one a citation may rest on (classified, not sensitive, not in a gap of the listing, its bytes available: a working version the run kept). Otherwise the citation is **stale: no longer eligible**, whatever its content.
2. **Whole-file citations** (no lines) are carried only where the content identity is identical.
3. **Ranged citations** are carried only where the new version holds an identical **contiguous** span of the same length, which the diff maps line for line from the old span, with no insertion inside it. The new lines are the mapped ones.
4. Otherwise: **stale: its lines changed**, or **stale: its file was deleted**, or **changed type**.

**A stale citation is kept as history:** it stays a citation of the baseline's snapshot, path and content identity, marked stale, and it is not validated against the new run. I-7's validator checks only citations that are current; a stale one is checked as being of the baseline's recorded content. So a deleted file does not stop the refresh's theory from publishing, and that theory shows the stale claim as stale.

Tests: a whole-file edit; an insertion inside a range; a range moved intact; a renamed file that is now sensitive.

## I-8-R1.3. Who was given what travels with a carried record

- A carried claim keeps its **origin**: the original proposal's `origin_call`, or that a person handed it in, and the call's given files **with the snapshot they were of**. Lineage is kept through every carry: A → B → C keeps the call at A.
- Every disclosure rule that reads an author's given files (I-6 review material, I-7 `understanding`) reads them through the origin, against the run they were of. A claim authored at A from an uncommitted file is withheld from a reviewer or the Interpreter at C, under a committed-only approval, whether or not that file exists at C.
- **Review standing is historical.** A verdict carried with an unchanged claim is shown as "accepted by a reviewer at A, of what that review was given", and does not count as reviewed at the new snapshot. Readiness never rested on a reviewer's acceptance; the dispute gate counts only disputes, which are carried.

## I-8-R1.4. A reason to reanalyse is not a reason to call something current

- **"Supplied", not "read":** a claim whose author's call was supplied a changed file is recorded as "its author was supplied a file that changed", is carried, and its component is in the reanalysis scope.
- **Pending reanalysis, a carried claim keeps currency only for the gates that rest on its own citations.** Each carried claim has `impact`: `none` (no changed path in its component, none supplied to its author, no wide change reaching it), or `unknown` with the reasons. A claim with `unknown` impact counts toward `discovered` (its cited lines are what they were) but not toward `verified`, and the theory's `not_known` lists it. Reanalysis that confirms it, or replaces it, settles it.
- **Wide changes:** kinds `manifest`, `lockfile`, `build`, `ci` and `configuration`. A wide change in a component makes its claims `unknown` and puts it in scope. **A wide change at the root** reaches every component: all claims `unknown`, and the scope is every component whose own files did not change too, recorded as "a root manifest, lock file, build or configuration file changed". There is no `generated` kind: generated files are whatever kind they are classified as, and the theory says that generated interfaces are not recognised.
- **Neighbours:** a `dependency` claim has no structured target. The safety sample is not built from it. Instead the scope is widened by rule: a component holding a changed path is in scope; every component holding a claim that `depends_on` a claim in an affected component is in scope (recorded relations); and that is all. The theory records "neighbours are those reached by recorded relations; dependencies a claim states in words are not followed".

## I-8-R1.6. Reanalysis resolves stale records, or leaves them visible

- **A discovery reply on a refresh run** may name a carried claim it addresses, by `addresses: CLAIM` on a new claim: a stale or `unknown` carried claim in the call's scope. A new claim that addresses one is its **replacement** once recorded (I-2's checks): the carried one is superseded and the replacement is current. A reply that confirms a carried claim unchanged says so with a claim whose statement is the same and whose citations are current; Relay records it as a replacement too.
- **Behaviour parts follow:** a part resting on a superseded claim rests on its replacement. A part with a stale claim and no replacement stays stale and holds its component back; a part whose claims are all current or replaced is current, even while a superseded predecessor stays visible as history.
- **Intent:** where a part had a Product Owner's decision naming a rule, and the implementation claim under it is replaced with one that differs, the part shows "for investigation" again, the decision stays in force on the rule, and the question is open again. Where the replacement agrees with the rule, the marker goes and the decision stands.
- **A call that finds no replacement** leaves the carried claim stale; the theory lists it as "not resolved by reanalysis".
- Tests: a replacement; a reply with none; a second refresh of both (C carries the replacement and the unresolved one, each with its lineage).

## I-8-R1.7. `relay ingest refresh` is the workflow, durable and resumable

AC-08 names the command, so it runs the stages:

1. **Pin and carry** (no calls): the new run, the comparison, the invalidation set, carrying, all in one transaction after the run's inventory is published. A run is `carried` only when that transaction commits; every other command refuses a refresh run that is not `carried`, and `relay ingest resume` carries one that is not.
2. **Reanalyse** the scope, stage by stage (architecture, then behaviour), with each call admitted as I-3 admits it. **An empty scope makes no call:** the stage is recorded as "nothing to reanalyse", and the run's scopes are never set to the empty tuple that I-1 reads as the whole checkout.
3. **Verification:** detected and carried proposals that apply in affected components are listed; commands with a grant for this run are run; the rest are listed as needing a grant.
4. **Publish** as I-7.

Where a stage cannot go on, the command stops with exit `3` and says what is missing: an approval for the provider, the run's allowance, a grant, a decision. `relay ingest refresh --resume RUN` continues from the last completed stage. Calls already admitted are recovered as I-3 recovers them and never repeated; carrying is never done twice (the run's state). `relay ingest refresh --full` makes a fresh run of the same baseline's commit with every component in scope, for a change of rules and for recovery.

AC-08 is met by the command, with stand-in providers in tests.

## I-8-R1.8. Live staleness is from the accepted snapshot to the observed trunk

- There is no stored delta to accumulate. **Readiness and `understanding` compute live staleness** from the accepted theory's snapshot to the trunk as observed now, with the same comparison and invalidation as a refresh, from the mirror's objects. A revert to A's content is no change. Two pushes are one comparison of A with C.
- **If the objects are not available** (the mirror lacks the commit, or the remote cannot be read), impact is **unknown**, and said so; nothing is assumed current.
- After an acknowledged push, the mirror holds the new trunk's commit already: the comparison needs no record of its own, so there is nothing to make idempotent or to recover.
- **The Interpreter's live overlay is held to the disclosure rule:** a changed or deleted path is named only where it may be given under the approval as it is; otherwise it is counted. Test: two pushes, a revert, and a restricted path, in the stand-in's actual input.

## Tests, as version 1, and

- Every published gate's `rests_on` names its snapshot; the two-service test asserts it.
- A carried proposal whose script was deleted is history, not detected.
- A claim authored from an uncommitted file at A, carried to C under a committed-only approval, is withheld from a reviewer and the Interpreter.
- The refresh stopped at each stage for each missing permission, then resumed: no duplicate carry, no repeated call.
- An empty scope makes no call.

## What I know is thin

- **Lines are still the only grain;** `impact: unknown` stands in for what a parser would tell.
- **Neighbours are recorded relations only.**
- **A root manifest change sends every component to reanalysis:** costly, and honest.
- **Live staleness reads the mirror on every readiness and session read.**

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for the design of slice I-8).
