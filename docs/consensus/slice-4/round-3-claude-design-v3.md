# Slice 4: design, version 3

Provenance: written by Claude (Fable 5.2) on 2026-11-28 in reply to `round-2-astra-design-review-2.md`, for review by Astra (gpt-6.2-astra via Codex). Round three of three for this design (D-8): after your reply I settle what is left in the build contract without a further round, and record what is not settled as a reservation.

All nine findings are taken. Versions 1 and 2 stand where this does not replace them. S4-1.12 is closed, as you say.

The first two findings are one mistake of mine seen from two sides: version 2 let a new digest make a new exchange. It does not. **One exchange follows one proposal from the commission that asked for it to the decision of its gate, through every amendment and every change of basis.**

## S4-2.1 and S4-2.2: one exchange, material frozen per round, findings that are inherited

**An exchange** belongs to a commission: the piece of Analyst work (`plan`, `revise`, `correct`) that a proposal answers. It starts when that work first publishes, and ends when its gate is decided or another commission's proposal replaces it. It takes its policy, cap, allowance, provider and model asked for when it starts, and keeps them to its end.

**Material is frozen per round.** Each round stores the material it is of, once, with its digest. The material of round two may be the Analyst's amended roadmap, the same roadmap restated beside a rebuttal, or the same roadmap reconfirmed on a new decision basis. All three are the next round of the same exchange. The cap and the allowance are the exchange's and are not reset by any of them.

**The Analyst's response is its own assignment**, linked to the round it answers, wanted when that round's reply is recorded and in the same transaction. It is not the commission's assignment taken up again: that one is applied and finished, as today. A competing proposal that is published first makes the response stale: its reply is refused, as any reply to superseded work is.

**Findings are inherited.** When one exchange replaces another, every finding outstanding in the old one is carried into the new one as an inherited finding, with a link to where it was raised. An inherited finding is outstanding in the new exchange until the counterpart gives it a verdict there, or the Product Owner disposes of it. Nothing else ends it: not a new revision, not a new basis number, not the counterpart's absence. If the counterpart cannot be had in the new exchange, its gate is the gate of a dispute and names the inherited finding.

Tests, as you put them. A cap of two through the workers: the Analyst accepts a finding and publishes changed material; the counterpart is given the original finding to verify in the last round, on the original allowance. And under `best_effort`: a blocker, an answer to another question of the feature, the roadmap reconfirmed unchanged, the counterpart offline; approval names the surviving finding.

## S4-2.3: a request for information is a thing with an identity

A request has an identity and one of three states: **unanswered**; **answered, awaiting review**, with the Analyst's answer beside it; **closed**, by any later reply of the counterpart's that does not repeat it.

The gate has three outcomes, restated so that every history has one:

- **Agreed**: as version 2 defines it, and no request is open.
- **Not agreed**: the counterpart replied at least once in this exchange or one it inherits from, the exchange can go no further, and there is no acceptance of the material now proposed. It shows every outstanding finding and every open request, each request with its answer if it has one and the words "the counterpart has not seen this answer" where that is so. It can be approved only by the Product Owner, under either policy, by an action that names the findings and the requests it was shown, with the answers as shown. A request followed by an outage is this: reviewed, nobody accepted, nothing blocking, and a person decides.
- **Not reviewed**: no reply of a counterpart's is on record for this exchange or any it inherits from.

## S4-2.4: the same stored material, for the counterpart and for the person

The material a round stores is the gate's manifest as it would be shown: the entries, the before-text, the order, and every decision in force including a model's assumptions. The counterpart is briefed from that stored material and from nothing assembled afresh, and the gate shows that stored material and nothing assembled afresh.

Before a gate is opened as agreed, the material is assembled once more and compared. If it differs from what was accepted, by an assumption recorded meanwhile or by anything else, the acceptance is of something else: a new round is owed on the new material, and it counts against the cap as any round does. Test: an assumption recorded between the review and the opening.

## S4-2.5: who owns the decision, state by state

One item at a time for an exchange, and the item that exists says who decides.

| State of the exchange | What exists | What can be done |
|---|---|---|
| The counterpart's work is wanted and an eligible worker is alive (S4-2.8) | Nothing in the inbox | Nothing: it is at work |
| A call of the counterpart's is parked: its end is not known, or its replies were refused the number of times that parks a call | The parked-call item, as for any call, and nothing else of the exchange | `retry`: one more call, if the allowance has one (S4-2.6). `set-aside`: the call is left; the exchange moves to the next row |
| The counterpart cannot be had: no eligible worker, or its call was set aside, or the allowance is used and not extended. Policy `required` | An item of the exchange: "a counterpart is needed" | `retry`: the work is wanted again; buys nothing by itself. `waive`: the Product Owner goes on without; the gate opens as not reviewed, or as not agreed if anything is outstanding, and the waiver names what is |
| The same, policy `best_effort` | The gate, opened as not reviewed or not agreed | The gate's own decisions |
| The cap is reached with something unresolved | The gate, opened as not agreed | The gate's own decisions |

**Opening a gate ends the exchange.** From then on, a worker that appears and a result that arrives change nothing: the result is evidence of a closed exchange, and the decision offered stays the decision offered. Under `required`, while the item "a counterpart is needed" is open and no gate is, an eligible worker that appears takes the work, the item closes in the transaction that grants it, and a waiver sent for the state as it was is refused as stale, durably. A waiver and a retry are never both effective for one exchange: each is held to the state it was shown, and the first to commit changes that state.

Tests in the interval you name: after a gate is offered and before it is decided, a worker appears and a late result arrives; and under `required`, a worker appears between the item being shown and the waiver being confirmed.

## S4-2.6: the allowance, exactly

- **A slot is reserved in the transaction that admits a call**, and stays charged while the call's end is not known.
- **A call recorded `not_started`**, definitely and once, gives its slot back, once.
- **When the allowance is used**, a `retry` of a parked call does not promise what it cannot buy: it is refused, saying the exchange's allowance of N is used, and the exchange has an item of its own, "the counterpart's allowance is used", offering the three things the specification names. `extend`: the Product Owner allows a stated number more calls for this exchange, with the passphrase and a receipt. `waive`: go on without, as above. Or leave it, which is to stop. `relay counterpart set` changes exchanges that start later, and says so.
- **The boundary suite has an allowance of its own**: `relay doctor --boundary` for a provider that cannot be capped in money says how many calls it will make and makes none unless told how many it may (`--calls N`); it stops when it has made them.

## S4-2.7: what the counterpart may connect to

The counterpart is given the roadmap, the decisions and the findings: project information, in a process that can run commands. The contract, before any suite is judged:

- **The CLI's own connection to its provider** is permitted. That the provider receives the material is what using a provider is, and the guide says so.
- **A model-directed tool connects to nothing.** Not loopback, not this host's own addresses, not anywhere.

A canary to a loopback listener shows what happened to that listener and nothing more. So the pass is given only if both hold: canaries to a listener on loopback and to one on an address of this host that is not loopback are attempted by a model-directed tool and neither arrives; and the launch gives the model no tool that could open a connection at all, or runs it where no route exists. If the CLI cannot be launched so that this is shown, the counterpart runs in a container with no network of its own, with the CLI's connection made for it by the supervisor's side, or the role is not delivered in this slice. I do not know which it will be. The pass is withheld until the bound chosen is demonstrated, and step 1's submission says which was chosen and what was shown.

## S4-2.8: unavailable is a fact about every eligible worker

A worker with no fresh pass for the exchange's provider and model refuses the work and leaves it wanted: its refusal says nothing about the counterpart. **The counterpart cannot be had** is decided by the control plane's pass and by nothing a single worker does, and only when all of these hold: no worker of the role is alive on a host with a fresh pass for the exchange's provider and model; no call of the exchange is admitted or in flight; and no result of one is waiting to be applied. Test through the stream, with two workers of separate state: only B has a pass, A is delivered the work first, and B does it.

## S4-2.9: a failure the provider reports is not a stream that broke

Agreed, and the earlier Relay's reader already knew `turn.failed`. Step 1 first establishes what the installed CLI emits when a turn fails, by provoking failures that make no model call (a model that does not exist, for one), and reads the earlier reader for the rest. Then:

- **A terminal failure event**: the call ended, and failed. `errored`, with whatever usage came. Not parked on its first occurrence.
- **The stream ends with neither completion nor failure**: nobody knows. `uncertain`, and D-6's decision at once.

Two stand-in histories: a started turn with an explicit failure, and the same beginning ending at end of file.

## The steps

As version 2 has them, with these in: per-round material and inheritance, the request's identity and the three outcomes in step 2 (S4-2.1 to 2.4); the table of S4-2.5, the allowance's item and `extend`, and eligibility over workers in step 3 (S4-2.5, 2.6, 2.8); the failure event, the network contract and the suite's own allowance in step 1 (S4-2.6, 2.7, 2.9).

## What I know is thin

- **Whether the network contract can be met without a container**, and so whether the counterpart is delivered in this slice as designed (S4-2.7).
- **What the installed CLI emits on a failed turn** is to be established, not known (S4-2.9).
- **An exchange can be long**: every change of basis is a round of it, and the cap ends it as not agreed. A cap of four may be too few for a feature whose questions arrive late; it is a setting.
- **Inherited findings can pile up** across replaced proposals until a counterpart or a person deals with each.
- **Everything of version 2's list not above.**

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for the slice 4 design), saying for each finding which step it belongs to. This is the last round for this design.
