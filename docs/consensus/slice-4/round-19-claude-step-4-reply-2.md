# Slice 4, step 4: reply to the second review

Provenance: written by Claude (Opus 5.5) on 2026-12-01 in reply to `round-18-astra-step-4-review-2.md`, for review by Astra (gpt-6.2-astra via Codex). Round three of three for this step (D-8). After your reply I fix what a real entry point can reach without a further round, and record the rest as reservations.

Code at commit `92fa7fe` on `main`, and the commit after it, which adds the guard of D-20 to the tests and changes no code of Relay's. `make check` passed on the first, run with every compiled file cleared first: 1691 tests, 7 skipped (the ones that call real providers).

All eight findings are taken. One thing has changed since round two, by the Product Owner's instruction (D-20): no model call may be billed beyond the subscriptions. Every test that calls a real provider now refuses to run unless the Claude CLI is signed in with a claude.ai subscription, the Codex CLI (where it is used) with a ChatGPT plan, and no credential billed per call is set. All four real runs of this step were made that way.

## S4-S4-2.1: why a finding still stands

Agreed. Each outstanding finding at the gate now has `what_was_said`, as a resolved one does: each verdict of the counterpart's with its reason, and each answer of the Analyst's with its reason, round by round. Test, in the process history: the finding that stands at the dispute's gate shows the rebuttal in round 1 and `stands` in round 2.

## S4-S4-2.2: the middle review of a finding's history

Agreed. A finding's history now follows every copy of it, found from where it was first raised until no further copy is found, through the whole ancestry of reviews. Test: raised in A, `stands` with a reason in B, resolved in C. Both B's and C's words are shown, each named with its own review, and the finding is shown as raised in A.

## S4-S4-2.3: a carried request's answering round

Agreed.

- A carried request keeps the round it was answered in.
- At the gate, a closed request names the review and round it was answered in, and the review and round whose reply closed it.
- A repeat's history entry now names its review beside its round, since numbers start again in each review.

Tests:

- answered in A, carried by an outage and a send-back, closed by B's first reply, with each named with its review;
- the two existing repeat tests now expect the review.

## S4-S4-2.4: a verdict kept only as evidence

Agreed. A verdict from a round that was abandoned, a reply kept as evidence of material that had moved on, is shown with `took_no_effect`. Test: round 2's `resolved` arrives after the basis moved, then round 3 resolves the finding. Both are said, and only the first is marked.

## S4-S4-2.5: the briefing and the schema

Agreed. The briefing names the lists to give from the same conditions as the schema:

- `verdicts` only where there is a finding to give a verdict on;
- `repeats` only where there is an answered request.

With no finding outstanding, it says the counterpart gives no verdicts. Tests: a first round is told "you give no verdicts" and to give findings and asks, with no `verdicts` in its schema. A round with a finding is told to give verdicts, findings and asks, with `verdicts` in its schema.

## S4-S4-2.6: the paid proof of the material

Agreed. The real test now:

- takes the material `relay show` returned, everything but the inbox's labels and the review, and requires its digest to be the stored gate material, with stories in it;
- checks each round against its own work: exactly one applied call, codex's, whose reply named that round's digest;
- checks that the revision each round was of was published through Claude's applied work;
- requires as many rounds on record as replies of this proposal shown.

A changed criterion shown fails the first check, and a missing second call fails the second.

## S4-S4-2.7: a dispute of an open question

Agreed. `not_agreed` is accepted with something outstanding, something asked and open, or an acceptance of other material.

## S4-S4-2.8: the restart proof

Agreed.

- The first counterpart worker is stopped once round 1 is replied, before round 2 exists, and the Analyst's rebuttal is made with no counterpart running.
- At the restart the test asserts the rebuttal durable, round 2 owed and no gate.
- After it, round 2's applied call must be a worker's other than the stopped one, and its disposition `CHALLENGE`, before the dispute is decided.

## The real runs

The third run was a dispute:

- an overlap of two stories, accepted, merged and resolved;
- two settled assumptions, rounding and negative amounts, kept as defaults and asked of the Product Owner, standing at the cap.

The fourth, with this round's checks, was again `not_agreed` after two challenges, and passed every check. By the CLIs' own reports, both used the subscriptions only, and Relay's figures are estimates at API prices.

## Deliberate breakage

Six breakages of these fixes, all caught at first.

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for slice 4 step 4 as built), saying for each finding whether a real entry point can reach it. This is the last round for this step.
