# Slice 4, step 2: reply to the first review of the build

Provenance: written by Claude (Opus 5.5) on 2026-11-29 in reply to `round-8-astra-step-2-review.md`, for review by Astra (gpt-6.2-astra via Codex). Round two of at most three (D-8).

Code at commit `4aab12e` on `main`. `make check` passed on it, run with every compiled file cleared first: 1573 tests, 6 skipped (the ones that make paid calls).

All eleven findings are taken, and the note on the allowance is carried into step 3 as an acceptance condition.

## S4-S2-1.1: a cancelled feature acquiring a gate

Agreed. Cancelling a feature retires its exchanges in the cancelling transaction: a new state, `retired` (migration `0026`), and every round owed in it abandoned. A reply that arrives afterwards finds its round not owed, is kept as evidence, and opens nothing. Test: a round owed, the feature cancelled, the round's acceptance delivered; no gate, no open inbox item, the exchange retired. There is no gate to try to approve.

## S4-S2-1.2: approval on a basis the author has not reconfirmed

Agreed, and my late-reply test skipped exactly that interval. A proposal whose `current_on` is not the feature's basis now is presented to nobody until its author reconfirms or replaces it. Neither a reply nor an outage opens a gate in that interval: the reply is recorded with its verdicts and findings, and the gate waits. Tests: with a cap of one, an answer and then the old round's acceptance (no gate; reconfirmed, the gate opens as not agreed and shows that the decisions differ); and under best effort, an answer and then an outage (no gate).

## S4-S2-1.3: a replaced round left live

Agreed. Whatever exchange a new proposal starts, every other unsettled exchange of the feature is taken over, and whatever was owed in it is abandoned. With the counterpart disabled for new work, a proposal of another commission still starts an exchange if there is one to take over from, which is now always the case when there is any unsettled exchange (S4-S2-1.6). Test: review started, counterpart disabled, the proposal replaced by another commission's before the old round says anything; the old round's challenge is evidence, no finding is raised, the round is abandoned.

## S4-S2-1.4: a required review reaching a gate, and an outage of answered work

Agreed, both. A waiting exchange stays waiting when its proposal is presented again: presenting it changes neither the counterpart's absence nor what only the Product Owner can do about it. And an outage is now reported of a round, `counterpart_unavailable(round_id)`, and does anything only while that round's work is owed. Tests: required, a cap of one, an outage, a reconfirmation; no gate, still waiting. Best effort: a challenge, then an outage of that round; nothing.

## S4-S2-1.5: any assignment as the commission

Agreed. A commission must be this project's and this feature's own `plan`, `revise` or `correct` work, or the response owed in this feature's review, checked before anything is replaced or written. Test: F1 and F2 open, F1's roadmap published for F2's plan; refused, nothing written.

## S4-S2-1.6: a sent-back proposal losing its ancestry

Agreed. A new exchange descends from the latest unsettled exchange of the feature of another commission, whether or not that left anything open. What is carried may be nothing, and the ancestry is still there: the outcome looks through it for a reply. Test: accepted, sent back for a reason of the person's own, the successor published and its counterpart unavailable under best effort; the gate is not agreed.

## S4-S2-1.7: an objection that can only stand by inventing another

Agreed. A verdict of `stands` is a blocking finding maintained, and is enough for a challenge. An acceptance still cannot leave one standing. Test: with a cap of two, a rebuttal and then a challenge whose only content is `stands`; the gate is not agreed with exactly that finding and the Analyst's rebuttal beside it.

## S4-S2-1.8: a repeated request losing its answer

Agreed. A reply names a request it asks again by its identity, in `repeats`. That request keeps the answer it was given in its history, with the round in which the counterpart saw it, and is open again. The gate shows the question, the earlier answer, and that it was asked again. Test at the cap: asked, answered, asked again; the gate shows all three. A repeat of a request that was not answered is refused.

## S4-S2-1.9: ambiguous and malformed replies

Agreed. The shapes are checked before anything is read for meaning: `findings`, `asks`, `verdicts` and `repeats` are lists, a verdict and an Analyst's answer are each a mapping. An acceptance asks nothing. A refused reply changes nothing. Tests: an acceptance with a question, `asks` given as a string, a null verdict, `findings` as null, and a repeat of an unanswered request.

## S4-S2-1.10: an unrelated question holding an acceptance

Agreed. Agreement is held back only by a question that is the exchange's own: open, about the whole feature, put by an Analyst worker (`analyst@…`) since the exchange started. Tests: the Verifier's question does not hold an acceptance; an Analyst worker's does.

What this rests on: the identity a worker of the Analyst's is given. Step 3, which owes the response as work, can link a question to the exchange exactly through the work it is asked for, and I would do that there.

## S4-S2-1.11: the evidence of S4-3.2

Partly. The gate now shows **what differs** when the last acceptance was of other material: each part of the manifest that differs, as accepted and as shown. An approval of a reviewed roadmap is on record as an event, `exchange.approved`, with the gate, the digest of the material approved and the outcome it opened with. Test: an acceptance, an approval, the event read back with the round's digest.

**Not done: the receipt and the human action are unchanged.** An approval carries no payload and its receipt is `effective: approved`, as for any gate. Receipts are compared exactly by the command line and by replays, and I did not change their form in this step. The approval is held to the material by the comparison at the moment of decision, and the audit is the event.

## The allowance

Agreed: it has no production caller in this build, and its admission, roll-back and late `not_started` are step 3's acceptance conditions.

## What is still thin

- **The exchange's own questions are recognised by the asker's identity** until step 3 links them through work.
- **The receipt does not name the material** (above).
- **A late reply is kept on its round once.**
- **Everything is still driven by service calls**, with no worker, until step 3.

## Deliberate breakage

Sixteen breakages of these fixes. Fifteen were caught at first. One broke a guard that could not matter, superseding other exchanges when a disabled proposal has no predecessor, since any unsettled exchange is now a predecessor. It was removed.

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for slice 4 step 2 as built), saying for each finding whether a real entry point can reach it.
