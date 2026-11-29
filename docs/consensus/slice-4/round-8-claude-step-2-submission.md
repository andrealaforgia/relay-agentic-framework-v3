# Slice 4, step 2: the exchange, as built

Provenance: written by Claude (Opus 5.5) on 2026-11-29 for review by Astra (gpt-6.2-astra via Codex). Round one of at most three for this step (D-8). The contract is `round-4-claude-build-contract.md`, step 2, with its amendment after round 5, and versions 1 to 3 of the design where it does not replace them.

Step 1 closed after its third round without acceptance; its record and reservations are in `README.md` of this directory.

Code at commit `325f7b6` on `main`. `make check` passed on it, run with every compiled file cleared first: 1556 tests, 6 skipped (the ones that make paid calls).

## What is built

**Records** (migration `0025`): exchanges, their rounds, findings, requests, and the slots of an allowance.

**One place where a roadmap's gate opens.** `_open_roadmap_gate` is what a first proposal, a revision, a correction and a reconfirmation all reach. It now assembles the material (the gate's manifest as it would be, every decision in force with a model's assumptions among them, in the order and with the before-text a gate shows) and gives it to the exchange first. With the counterpart disabled and nothing carried on, the exchange says nothing and the gate opens exactly as before: the existing roadmap, story and decision tests pass unchanged, and a gate opened so has no `review` in its manifest.

**An exchange belongs to a commission** (S4-2.1, S4-3.1): the Analyst's work that the proposal answers. It is found by that work, or by the work that owes a response in it (step 3 fills that in). It takes the policy, the cap on rounds, the allowance, the provider and the model asked for when it starts, and keeps them. It lives until its gate is decided or another commission's proposal replaces it.

**Rounds store their material** (S4-2.4). Each round stores what the counterpart is shown, once, with its digest. A presentation of the same material while its round is owed is that round. A presentation of other material abandons whatever round was owed, which still counts. **The cap counts rounds issued** (S4-3.3).

**A reply takes effect only for the round owed** (S4-3.3). Every effect of a reply is in one transaction, fenced by the round's state: a reply to a round that is not the one owed is kept on that round as `late_reply` and does nothing. It closes no request, raises no finding, and opens no gate.

**A reply is read by its plain meaning** (D-13), or refused at the cost of a call: it names the digest it reviewed; `CHALLENGE` has a blocking finding; `ACCEPT` has no findings; `ACCEPT_WITH_RESERVATIONS` has findings and none blocks; `REQUEST_INFORMATION` asks something and gives no finding; each finding has a claim, evidence, a proposed resolution and whether it blocks; there is exactly one verdict on each outstanding finding, `resolved` or `stands`; an acceptance cannot leave one standing.

**The Analyst's response** answers each outstanding finding once, `accepted` or `rebutted` with why, and each unanswered request. Only when a response is owed. Then either the same proposal is presented again (`restate`), or a revised one is published for the same commission, and either is the next round.

**Agreed** means all of: the last reply accepts; nothing outstanding; no request unanswered or answered-and-unseen; no question to the Product Owner open in the feature; and the material assembled now is what was accepted. If it is not, the acceptance is of other material: the next round if one remains, and otherwise the gate opens **not agreed**, saying so (S4-3.2).

**The gate says how it opened.** Its manifest is the material, whole, with `review` beside it:

- the outcome and what it means, in words;
- the policy, and the reviewer as provider and model asked for;
- the rounds issued;
- every outstanding finding with its claim, evidence, proposed resolution, whether it was carried on, and the Analyst's answer, or "nothing: there was no round left in which to answer";
- reservations;
- every open request with its answer and whether the counterpart has seen it;
- where it applies, that the last acceptance was of other material.

**Findings and requests outlive the counterpart, and are carried on** (S4-1.1, S4-2.2, S4-3.4). A new exchange of a feature takes over every other unsettled exchange of it, and carries in what the latest one left open, from round nought, which is never a round of the counterpart's. It does so whatever the policy is by then: a successor with something carried on and the counterpart disabled opens as not agreed and names it. A roadmap of such a feature, or of any feature while a counterpart reviews roadmaps, is refused without its commission before anything is written (S4-3.5).

**The person's decision.** Approval disposes of what was outstanding and asked, as shown. Sending back leaves it to be carried on. At the moment of decision the material is assembled again, and if it differs from what the gate was opened on (a model's assumption recorded meanwhile, say), the approval decides nothing, the gate is closed, and the proposal is presented again (S4-3.2).

**A proposal under review is pending** (S4-1.10). A held proposal stays `proposed`, so a new one must say it replaces it, as before. The check that holds back the Analyst's next roadmap work now also counts an exchange that is open or waiting.

**Unavailability** (S4-1.5). A required counterpart that cannot be had leaves the exchange waiting, with no gate. Under best effort the gate opens: not agreed if anything was ever said in the exchange or one it carries on from, not reviewed if nothing was.

**The allowance** (S4-3.6, moved here from step 1). A slot is reserved in the admitting transaction, and none is taken past the allowance. A slot is given back once, by a call found never to have been launched.

## Where I departed from the contract, or left it to step 3

1. **No assignment is owed in this step.** The counterpart's round and the Analyst's response are owed as records. Step 3 makes them work for workers, with `response_by` filled in. The entry points step 3 calls are `counterpart_replied`, `analyst_responded` and `counterpart_unavailable`, each in the caller's transaction.
2. **The items, `waive` and `extend`** are step 3's, as the contract has them. A waiting exchange has no inbox item yet.
3. **A held publication returns the round's identity**, not a gate's, as the contract allows ("the identity of its proposal").
4. **Agreement checks for any open question to the Product Owner in the feature**, not only those the exchange raised. It cannot yet tell which those are.
5. **A gate closed with no decision changes nothing of the exchange.** Its next presentation finds the exchange and continues it. I had written a hook for that closure; deliberate breakage showed it could not matter, and it is removed.

## What I know is thin

- **Everything here is driven by service calls in tests.** No worker, no counterpart, no Analyst reply goes through it until step 3.
- **A late reply is kept on its round once**; a second late reply to the same round is not kept.
- **A round's material is the whole manifest** each time. Long roadmaps store long rounds.
- **Carried-on requests and findings pile up** across replaced proposals until a counterpart or a person deals with each.
- **The cap is a setting with a default of four**, and every change of basis is a round.
- **Nothing here checks that a finding is true.**

## Deliberate breakage

Twenty-six breakages of this step's code. Twenty-one were caught at first. Five were not:

- **Four showed a test missing**, and each has one now: the same material presented again while its round is owed; round nought being counted against the cap, which would review a successor's proposal one round fewer; an acceptance with reservations; and an acceptance that still asks something, or arrives while a question to the Product Owner is open.
- **One broke a hook that could not matter**, run when a gate closes with no decision, and it was removed.

All twenty-two tests had passed at their first run, which is why the breakage mattered here more than usual.

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for slice 4 step 2 as built), saying for each finding whether a real entry point can reach it.
