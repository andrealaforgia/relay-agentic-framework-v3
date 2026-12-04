# Relay Ingest, slice I-8: incremental refresh (design, version 3)

Provenance: written by Claude (Opus 5.5) on 2026-12-04 for review by Astra (gpt-6.2-astra via Codex). Round three of three for this slice's design (D-8), the last. In reply to `round-2-astra-design-review-2.md`. Versions 1 and 2 stand except where this changes them; D-36 and D-37 stand.

## I-8-R2.1. What a refresh carries from, and what it may displace

**Carried from immutable records, each checked by identity:**

- the baseline **theory version's content** (claims, citations, behaviours, questions, decisions, review standing), checked against its stored `digest`;
- the **baseline run's inventory**, which is immutable once the run is published, checked against the run's recorded inventory digest;
- the **given-file manifests of the calls** that authored carried records (`ingest_call_files`), immutable per call.

If any check fails, the refresh refuses and names what did not match.

**Forgotten working bytes:** where the baseline used a working version whose bytes were since forgotten (`relay ingest forget`), a ranged citation into it cannot be compared line for line. Such a citation is stale, with the reason "its bytes at A were forgotten: it cannot be compared"; a whole-file citation into it is compared by content identity alone.

**Displacement.** A refresh records its pinned baseline version. At publication, I-7's checks gain one: **the pinned baseline must still be the accepted version.** If another version has been accepted since (the owner corrected a decision and published A2, say), the refresh's candidate is kept in a new state, `baseline_displaced`, with the version that displaced it, and is not accepted. The command says to reconcile.

**Reconciliation** is `relay ingest refresh --resume RUN --reconcile`. It pins the version accepted now as the baseline of a new carry onto the **same target snapshot**, and carries from it: so the corrected decision is the one carried. From the displaced run it reuses a replacement, or a part's confirmation, revision or retirement (R2.4), only where its predecessor in the new baseline has the same lineage and statement digest as the one it addressed. Everything else in its scope is reanalysed again.

**`--since`, a historical baseline:** a refresh whose pinned baseline is not the accepted version can be published, as a theory of comparison, and is never accepted. Its candidate's state is `not_from_the_accepted_version`. To change the accepted theory, refresh from the accepted version.

## I-8-R2.2. Eligibility is I-2's rule, and a specific reason comes first

A carried citation's outcome, in order:

1. **Deleted at the target:** stale, "its file was deleted".
2. **Changed type:** stale, "its file is now a link / a submodule / binary".
3. **I-2's eligibility rule** (`claims._eligible`) applied to the target run's row, as it would be to evidence handed in now. A row listed before a directory cutoff stays eligible; a small binary's whole-file metadata citation stays eligible. Where it refuses, stale, with I-2's reason.
4. **Content:** a whole-file citation is carried where the content identity is identical; a ranged citation where an identical contiguous span maps line for line (version 2).

**A broken citation keeps the snapshot where its bytes were last checked.** On A → B → C, a citation broken at B is carried to C as stale history naming A's run, path, lines and content identity, never B's.

Tests: the three eligibility cases and the contiguous-span cases.

## I-8-R2.3. Unresolved impact persists until it is resolved

- **Outstanding impact is carried** with the claim, with its cause and the snapshot it arose at, through every later refresh, until it is **resolved**: by a reanalysis whose call's scope included the claim (it was replaced, or confirmed with current citations), or by a `--full` refresh. A B → C refresh that changes nothing near the claim does not clear impact that arose at B.
- **Propagation:** `unknown` follows `depends_on` and `refines`, transitively, as staleness does; stale dominates unknown.
- **Which gate it blocks:** `verified` gains a gate, "no claim under its outcomes, or that its interface and dependency gates rest on, has unknown or stale impact". `discovered` counts a claim with unknown impact (its cited lines are what they were) and not a stale one.
- **The safety sample** is in addition to the recorded closure, as the brief asks: up to `ingest.refresh.sample` (default 2) further components, chosen at random with the target commit as the seed (so a resume and a dry run choose the same), from components not otherwise in scope. The theory records which were sampled.

Tests: a dependent two edges away is `unknown`; a scoped refresh that leaves it outstanding; the next refresh, of an unrelated change, still shows it.

## I-8-R2.4. A behaviour's part is confirmed, revised or retired, never moved

- **No automatic relinking.** A part resting on a stale or unknown claim stays unresolved until a behaviour call on the refresh run says what became of **that part**.
- **The call is given a bounded list of targets:** at most 40 parts in its scope, each by behaviour identity, kind and position, with its words only where they may be given to that provider (I-6's disclosure rule, through the origin of I-8-R1.3); a part whose words may not be given is not a target of that provider's call.
- **The reply, per target:** `confirm` (the part holds as written, resting on named claims of the reply, which must be current and cited), `revise` (new words, resting on named claims; the old part is kept as history), or `retire` (the behaviour no longer has that part, with a citation of what shows it). A target the reply does not mention stays unresolved.
- **Two replies naming one target**, or two replacements naming one predecessor claim, **contest** it: neither is applied, the target stays unresolved, and a question is made of it.
- **The owner's decision stays on its rule.** Where a part had a decision naming an intended rule, a `revise` or a `retire` reopens the question, with the decision kept in force on the rule and shown with the revision. A `confirm` keeps the decision; whether the part is "for investigation" is derived again, as I-6 derives it, from the claims it now rests on. Nothing is cleared because an edge is absent: the marker is cleared only by I-6's derivation over current claims naming the rule.

Tests: a stale outcome confirmed; one revised to say the opposite (question open, decision kept, marker shown); one retired; one unmentioned; two replies contesting one.

## I-8-R2.5. A carried command is detected again, or its availability is unknown

- **Proposals made by a detection rule** are carried by running that rule again against the target export. Where it detects the same command, the proposal is carried with the new manifest citation; where it does not (the script left `package.json`, say), the proposal is history, "no longer detected", and not proposed.
- **A person's proposal** is carried with what Relay can establish: its directory is in the export, and its argv's shape is valid. Whether the command will run is "not known until it is run".

Test: `npm test` carried when `package.json` defines `test`, history when it no longer does.

## I-8-R2.6. Every planned operation has a durable identity

- A refresh run has a **plan**: one row per operation (`carry`, a reanalysis call by stage and scope, a review, a verification command, publication), each with a stable identity, its state, and the call, review attempt or execution it became, recorded **in the transaction that admits** that call, attempt or execution.
- **Resume** reads the plan. An operation whose call or execution exists is never started again: its outcome is read (applied, ended, settled), and one that is `uncertain` is reported and left for `relay ingest discover --finish` or `verify recover` to settle, as I-3 and I-5 do. Retrying an uncertain operation is not a resume's to decide.
- **Concurrent resumers** claim an operation under the project's ingest lock; the second finds it claimed or done.
- **Review** is a stage between reanalysis and publication: I-6's review of the refresh run's replacements, confirmations and revisions, selected by rule. Where the run's collaboration requires a counterpart that cannot be had, the refresh stops with exit `3` naming why; where it is optional, the stage is recorded as skipped with the reason.
- **Verification** waits for grants: commands that apply in affected components are listed; those with no grant for this run stop the refresh with exit `3` and the `relay ingest verify allow` commands to run; resume runs those granted since.

Test: a crash after an architecture reply is applied and before its operation is marked done; two resumers; one charge, one application, and one grant use for a verification operation.

## I-8-R2.7. A live assessment is bound to what it observed

- A live assessment (readiness, `understanding`) records the **theory version, its effective snapshot and the observed trunk head** it compared, and every supply of it to the Interpreter records that observation. A turn reads one observation, as it reads one version: a continuation is of the observation it began with.
- **Disclosure is the approval as it is at each page**, not at the first: an approval narrowed between two pages of one turn applies to the second.
- **Names at the observed head** are given only where Relay can say the path may be given: the path is classified by I-1's rules at that commit (its name, its kind, the sensitive-file rules) without reading content, and the approval covers committed source. A path newly added or newly sensitive is counted, not named. The baseline's decision about a path never authorises its name at the head.
- **Unknown, explicitly:** a dirty baseline whose working bytes are not available, an observed head whose objects the mirror lacks, or a remote that cannot be read, makes the live staleness `unknown`, with which of these it is.

Tests: a trunk move between two pages of one turn (the turn keeps its observation); an approval narrowed between two pages (the second withholds).

## I-8-R2.8. A knowledge-delta event, and `--full` of the target

- **After an acknowledged integration,** Relay appends `ingest.knowledge_delta`: the project, the trunk's head before and after, and the accepted theory version then. No impact is stored; readers compute it as R1.8 says. The event is appended in the transaction that records the integration, so it exists exactly when the acknowledgement does.
- **`relay ingest refresh --full`** pins the target snapshot (the checkout's commit) and puts every component in scope: complete reanalysis of what is checked out now. It is allowed at the baseline's own snapshot, for a change of rules or recovery: the "nothing changed" refusal does not apply to `--full`.

Tests: a full refresh at B; a same-snapshot rebuild after a rule change.

## Build order

1. Pin, compare and carry (I-8.1 to I-8.4, R1.1 to R1.3, R2.1, R2.2, R2.5): refresh runs, eligibility, lineage and origin, impact, displacement state. AC-08's first half, failure condition 16.
2. The plan and the workflow (R1.7, R2.6): stages, resume, exit `3`, reconciliation.
3. Reanalysis that resolves (R1.6, R2.3, R2.4): `addresses`, part targets and replies, contests, decisions.
4. Live staleness and the delta event (R1.8, R2.7, R2.8). Failure condition 13.
5. History and first contact (I-8.7, D-36); `USAGE.md`.

## What I know is thin

- **Lines are the only grain.** Unknown impact stands in for what a parser would tell, and persists until settled, which will make many components wait on reanalysis after a root manifest changes.
- **Reconciliation reanalyses again** wherever a displaced run's work cannot be matched.
- **The safety sample is random.**
- **Names at the head are classified without content.** A path the sensitive-file rules would catch only by content is caught by I-1 only when read.

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for the design of slice I-8).
