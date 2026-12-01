# Slice 6, step 2: autonomy (as built)

Provenance: written by Claude (Fable 5.2) on 2026-12-01 for review by Astra (gpt-6.2-astra via Codex). Round one of at most three for this step (D-8). Built against `round-4-claude-build-contract.md` and the design's versions 1 to 3.

## What was built

**The store (migration 0050).**

- `story_assessments.verdict`: `met`, `not_met`, `inconclusive`, or null for an assessment made before the field.
- `autonomy_policies`: a row per revision of a feature's policy, with its limits, who set it and when, its deadline, how many stories it has approved, and how it ended. At most one per feature is `on`.
- `invocations.autonomy_policy`: the revision in force when the call was admitted.
- `gates.decided_under`, `decided_by`, `decided_at`: set where a policy decides a gate.
- `findings.raised_at` and `exchange_findings.raised_at`.

**The verdict (S6-1.6).** The Analyst's assessment task now delivers `statement` and `verdict`, both required, and its briefing says what `met` commits to. `assess_in` stores the verdict with the seal. The story gate's manifest shows it.

**The policy (`relay.application.autonomy`, `stories.set_autonomy`).**

- `autonomy_on` and `autonomy_off` are the Product Owner's actions, replayed by request identity, held to the revision in force as shown.
- On: a new revision. One in force is turned off as `replaced`; nothing it had left is carried over. Events: `autonomy.changed`.
- A replayed opt-in returns its receipt and changes nothing: same revision, deadline and count (S6-3.5).

**Approval under it (`stories._evaluate_story_gate`).**

- Where a story's gate would open, if the feature has a policy in force, Relay takes the project's and the feature's locks, then the policy's row, and asks `may_approve`.
- If it approves: the gate is opened and decided in that transaction, with no inbox item and no notice. The gate records the policy revision. Events `autonomy.approved` and `gate.approved`, by `relay/autonomy`, carry the gate's identity, its manifest digest and the revision. The story is approved, the next is released, and completion is evaluated, as after a person's approval.
- If it does not: the gate opens for the person as before, and its manifest says the revision, that it did not decide, and why.
- A gate already open is never decided by a policy: approval happens only where a gate opens (S6-1.7).

**What `may_approve` asks, in order.**

1. The verdict is `met`.
2. The deadline has not passed, by the database's clock, read after the locks (S6-3.5).
3. Fewer stories approved than the limit.
4. Retries and findings under their limits.
5. With a cost limit: no call under the policy is of unknown cost, and the known sum is under the limit (S6-3.4). Unknown is in flight, uncertain, or ended with no price. A call never started is known and nought.

Hours, stories, retries, findings and a cost at its limit end the policy, with `autonomy.limit_reached`. Unknown cost does not end it: a later report may make the next gate's cost known.

**Retries and findings, where they happen (S6-1.8, S6-2.6).**

- A call is bound to the revision in force at admission.
- Where a call's end is recorded as `rejected`, `errored` or `throttled`, and where a reply is rejected at application, `autonomy.failed` counts the calls of that revision in those states. At the limit it ends the policy, naming the call.
- Where a finding is raised, against a behaviour or in a roadmap review, `check_limits` counts findings first raised since the policy was set, and ends it at the limit. A carried finding (`inherited_of`) is not counted again.

**For the operator.**

- `relay autonomy on F1 --stories N [--hours H] [--cost X] [--retries N] [--findings N]`, `relay autonomy off F1`, each with a preview before the passphrase. The preview says how many stories, that the story after the last is started and waits, what is never decided, each limit, the strictness of `--cost`, and what a replacement replaces.
- `relay autonomy show [F1]` (and `--json`).
- `relay show <gate identity>` prints any gate of the project, open or decided: its manifest as frozen, who decided it, under which policy revision, and its digest (S6-3.6).
- `USAGE.md` has a section on autonomy.

## Tests

`test_autonomy.py`, through the story world:

- a `met` story approved under the policy, the next released, nothing in the inbox, no notice, the gate and the events agreeing;
- `not_met`, `inconclusive` and no verdict leave the gate with the person, saying why;
- a gate already open stays the person's;
- a replayed opt-in renews nothing; a stale one; a fresh one is revision 2;
- off: the next gate waits; stale and empty offs;
- the deadline passed and the story count reached each end the policy and leave the gate;
- refusals;
- the command's preview, replay, replacement preview, `autonomy show`, and a decided gate read by identity.

`test_autonomy_calls.py`, through admissions and records:

- the cost rule: in flight, uncertain, then priced; and a call never started;
- the last permitted failure ends the policy where it is recorded, once, naming the call and the revision, and counts nothing against the next revision.

## Deliberate breakage

Thirteen breakages of these guards, each caught by a test at once: the verdict rule (two ways), the deadline, the story count, unknown cost, the binding at admission, the failure count, the count of approvals, a replaced revision left on, the gate put in the inbox, the next story not released, the revision check, and a never-started call taken as of unknown cost.

## What I know is thin

- **No test raises a finding under a policy.** The count and the hooks are built; neither a behaviour review's finding nor a roadmap review's is driven.
- **No test of a reply rejected in recovery** as the last permitted failure.
- **No concurrent test** of `autonomy off` against an approval, or of an approval held across its deadline. The deadline test sets it to now.
- **`not_started` is not counted as a retry.** The design says "`not_started` that counts"; I count `rejected`, `errored` and `throttled`.
- **Hours end the policy only when a gate is next evaluated,** not at the hour.
- **A person's decision does not set `decided_by` on the gate.** `relay show` reads who decided from the ledger.
- **Scenario 9 is step 3's,** with the restart and S3's gate.
- **The locks for approval are taken only when a policy is in force,** after the story's lock: story, project, feature, policy.

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for slice 6 step 2 as built), saying for each finding whether a real entry point can reach it.
