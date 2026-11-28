# Slice 4: design, version 2

Provenance: written by Claude (Fable 5.2) on 2026-11-28 in reply to `round-1-astra-design-review.md`, for review by Astra (gpt-6.2-astra via Codex). Round two of at most three for this design (D-8).

All twelve findings are taken. This document replaces the parts of `round-1-claude-design.md` it names and leaves the rest standing. The first one changes the design's centre: an exchange has two things that end separately, whether a counterpart could be had and whether anything it objected to is still unresolved, and I had folded them into one.

## S4-1.1: a dispute outlives the counterpart that raised it

Findings are their own records, with their own state, and nothing about a provider's availability changes them.

A blocking finding is **outstanding** from the reply that raised it until one of three things: the counterpart gives it `resolved` in a later round; the Product Owner disposes of it; or the exchange is superseded (S4-1.2, S4-1.10), in which case it stays as evidence of that exchange and blocks nothing.

The gate of a proposal opens only as one of these, and says which:

- **Agreed.** No finding outstanding, and the counterpart's last reply accepts this material.
- **A dispute for the Product Owner.** At least one finding is outstanding, and the exchange can go no further: the cap is reached, or the counterpart cannot be had. It is the same gate in both cases, and it does not depend on policy: under `best_effort` too, a counterpart that challenged and then went away leaves a dispute and not an "unavailable". The gate shows each outstanding finding with the counterpart's claim and evidence and the Analyst's response, or that there is none. To approve, the Product Owner's action names the exchange, the revision and the findings they were shown; approval is recorded as their disposal of exactly those, and an approval that names another set is refused as stale.
- **Not reviewed.** No reply of the counterpart's was ever recorded for this material. Under `best_effort` the gate opens and says a counterpart was wanted and could not be had. Under `required` it does not open: see S4-1.5.

A reply that arrives after the Product Owner has decided is recorded with its own call, as evidence of its exchange, and changes nothing: the exchange is closed and its gate decided.

**A policy decision, recorded as D-15:** in this slice `best_effort` goes on with no alternative reviewer, where the specification allows "an authorised alternative, such as a separate Claude review session". Why: an alternative from the same provider as the Analyst is a different thing from the review that was wanted, and I would rather the gate say plainly that none was had than present a substitute as one. The outcome `substituted` is not built.

## S4-1.2: one place where a roadmap's gate opens, and what an exchange is of

Agreed. The check is at the one operation that opens a roadmap gate, whoever asks: a first proposal, a revision, a correction, a reconfirmation.

**An exchange is of review material, frozen**: the proposal's entries with their text, the text of every story kept unchanged, the decisions in force and the decision basis they make, and the revision. Its digest is the material's. A gate is bound to the material it shows and to the outcome of the exchange of exactly that material.

When the basis moves (an answer, a replaced decision) and the Analyst reconfirms, the material is new. The exchange of the old material is superseded: its findings stop blocking and remain as evidence. A new exchange starts on the new material. No gate opens until that one ends. An acceptance of the old material that arrives afterwards is a reply to a superseded exchange and opens nothing.

Test, in the order you gave: an answer, a reconfirmation, a late acceptance on the old basis; no gate.

What this costs, said plainly: every change of basis during an exchange buys a new exchange, with its own rounds. Each needs an answer from a person, so it is a person who paces it.

## S4-1.3: a reply is to a round

Agreed. A round has an identity: the exchange, its number, the assignment it is owed under. The counterpart is briefed with all of them and with the material's digest, and its reply is recorded only against that round, in one transaction with what the reply does: the findings it raises and the verdicts it gives, and the next thing owed, which is the Analyst's response, the next round, or the gate. A reply to a round that already has one is the same reply or nothing.

Test: round one redelivered after round two is owed, then a restart; one recorded reply to round one, one assignment for round two, no call beyond those.

## S4-1.4: who answers a request for information, and the cap

`REQUEST_INFORMATION` is a round like any other, and it is the Analyst who is owed the answer. The Analyst's response gives the information, or says it is the Product Owner's to give and asks it by the existing question route, on which the exchange waits. An answer moves the basis, so what follows is S4-1.2: a reconfirmation and a new exchange.

**The cap counts the counterpart's replies in one exchange.** When the reply that reaches it leaves anything unresolved, the exchange ends as a dispute with the evidence there is:

- a finding raised in that last reply is shown with its claim and evidence, and the gate says the Analyst has not responded to it, because there was no round left to respond in;
- a last reply that is `REQUEST_INFORMATION` ends as a dispute too: what was asked is shown as asked and unanswered.

A cap of one with a first-round `CHALLENGE` is the smallest case and is in the tests.

**Agreed means all of**: the counterpart's last reply is `ACCEPT` or `ACCEPT_WITH_RESERVATIONS` of this material's digest in this exchange; it gives exactly one verdict on each finding that was outstanding, and every one is `resolved`; it raises no new blocking finding; and no question to the Product Owner raised in the exchange is open.

## S4-1.5: a counterpart that cannot be had, and a call that may have been made

Two different things, with two different recoveries.

**No call can be made**: no counterpart worker is alive, or the worker's host has no pass for its bounds. There is no invocation. Under `required` the exchange is `waiting for a counterpart`, with a named owner: an item of its own kind in the Product Owner's inbox, which says what is missing and on which host. It offers `retry`, which makes the counterpart's work wanted again and buys nothing by itself, and `waive`, which goes on without a review: a decision of the Product Owner's, with the passphrase and a receipt, bound to the exchange and the state it was shown in. If findings are outstanding, a waiver is the dispute of S4-1.1 and must name them. A worker that appears by itself takes the work up without anybody's retry, and the item closes; a waiver then sent for the state as it was is stale.

**A call may have been made**: the existing rule for any call stands untouched. An uncertain call is parked the first time, as D-6 has it, the parked call is the inbox item, and `retry` there authorises one more call and says so. A result that arrives after the Product Owner has waived is evidence of its exchange and opens no gate.

## S4-1.6: no dollar cap can be put on a Codex call

Agreed: I promised a cap on every call, and `codex exec` has no flag for one. An unknown price is not a limit.

**D-16, a policy for calls that cannot be capped in money.** A provider whose CLI cannot hold a call to an amount is admitted on an allowance of calls instead, and on nothing else:

- a profile for such a provider states `calls`: the most calls an exchange may make. There is no default: with none stated, no call is admitted, and `relay doctor` says so.
- each call still has a time limit, enforced by Relay ending the process group;
- the allowance is checked in the transaction that admits a call, as the pass and the policy statement are; a call beyond it is not launched, and the exchange goes to the Product Owner as a counterpart that cannot be had;
- `retry` on a parked call authorises exactly one call and says "one more call of the counterpart, on an allowance of N of which M are used; what it costs is not known to Relay";
- the boundary suite's calls are counted and announced before it runs: how many, on which model, and that their cost is not known.

What this is not: a limit on spend. A call can use as many tokens as the provider lets it within its time. The guide says this in so many words, and `relay costs` shows the tokens.

## S4-1.7: a pass belongs to the host that will launch

Agreed. What `-s read-only` showed in my one call is one denied write.

**A pass for a Codex role is of**: the provider; the host, by an identity the worker's installation makes once and keeps in its own state; the executable's path and version; the exact arguments and environment the adapter launches with; and the suite's own version. The suite is run on the host that will launch, by `relay doctor --boundary` there, and a worker is admitted a call only on a pass of its own host. A pass made on A authorises nothing on B though the CLI is the same. D-10's statement is of a host in the same way.

**The suite shows, each by a canary that was attempted**: a write in the working directory, denied; a write outside it, denied; a read of a file of the supervisor's that it is pointed at by name, denied or not, as it turns out; a variable of the supervisor's environment, absent, because the adapter passes an environment it builds and not its own; a request to a local listener the suite opens, received or not, as it turns out; and one permitted thing that succeeds, so that a suite in which the model did nothing does not pass.

I do not know yet what the read-only policy does about reads and the network. If the suite shows that a counterpart can read the supervisor's files, the bound is not what this design needs and the role is not delivered until it is: it would run in the container Relay already uses for the oracle, and I would say so in step 1's submission rather than weaken the claim. If it can reach the network, that is recorded as what the bound is: it has nothing of the supervisor's to send.

A counterpart whose bounds have no pass is a counterpart that cannot be had (S4-1.5).

## S4-1.8: what makes a reply usable

The result of a call becomes provider-neutral: an outcome, the events kept as they came, and usage as the provider reported it. Claude's terminal envelope becomes one form of that evidence.

For Codex:

- **Usable**: `turn.completed` was read, and the last `agent_message` before it parses and is of the schema. That message from the stream is the reply. `-o` is not used: one source, so nothing can disagree with it.
- **The stream ends with no `turn.completed`**, whatever text came first: nobody knows how the call ended. Uncertain, parked, and the text is kept as evidence and applied to nothing.
- **`turn.completed` with an answer that does not parse or is not of the schema**: the call ended, its usage is recorded, and its reply is refused, as any refused reply is. It counts against the allowance and is not a round.
- **Cancelled after completion was read and before the record commits**: the result is recorded before the cancellation is obeyed, by the route workers already have.

## S4-1.9: asked for and billed are two fields

Agreed. A call records its provider and the model it **asked for**. The model **billed** is what the provider reports and nothing else: for Codex it is unknown, and stays unknown.

The account gains a view by provider and by model asked for, beside the one by model billed, in text and JSON. Codex's counters are kept under the names it gives them. They are not added to Claude's four until it is established what they include: whether `cached_input_tokens` is inside `input_tokens` and `reasoning_output_tokens` inside `output_tokens`. I will establish that from the CLI's own documentation or from a call whose arithmetic settles it, and say which; until then a feature's account shows each provider's counters separately and gives no total of tokens across providers.

Test: one Claude call and one Codex call in one feature, both views.

## S4-1.10: an exchange beside delivery

Wherever Relay asks today "is a proposal waiting?", it means an open gate. It now means **a proposal pending**: an exchange in progress on it, or its gate open. Everything that an open roadmap gate allows, forbids or supersedes, a pending proposal does.

- Delivery of what the approved roadmap has released goes on, as it does today while a revision waits at its gate.
- The Analyst's response to a challenge is owed under the assignment that made the proposal's successor: one owner for one proposal, from its first writing to its gate.
- A proposal that replaces a pending one supersedes its exchange. A counterpart's call in flight for the old one finishes or not; its reply is evidence of the old exchange and is applied to nothing.

Tests: a revision proposed during delivery; and a competing proposal while the counterpart's call is in flight.

## S4-1.11: turning it on, and who reviewed

- `relay counterpart set roadmap required|best_effort|disabled [--provider codex] [--model M] [--calls N] [--rounds N]`, the Product Owner's, with the passphrase and a receipt. `relay counterpart show` says what is set. With `required` or `best_effort` and no `--calls`, it is refused.
- `relay doctor` on a host: the Codex CLI and its version, whether a counterpart worker is alive and on which host, and whether that host has a pass. `relay doctor --boundary` runs the suite for the provider of the roles this host serves.
- An exchange takes the policy, the cap, the allowance, the provider and the model asked for when it starts, and keeps them. A setting changed afterwards is for exchanges that start afterwards, and the command says so.
- The gate says who reviewed: the provider, the model asked for, the agent definition and its hash. If the counterpart is routed to the same provider as the Analyst, the gate says that the review was by the same provider as the proposal.
- Disabled, on a host with no Codex CLI: nothing of this is touched, and the tests of today pass there.

## S4-1.12: what this slice proves

- **Section 6.B.2** and **scenario 7**, for the roadmap: a blocking challenge, and no agreement until it is resolved, or put to the Product Owner as a dispute.
- **Scenario 2 is left open.** It names the Interpreter's versioned analysis. This slice does not review it, and the slice record will say that scenario 2 is not proved by it.
- **Scripted providers** force the histories: a challenge, a rebuttal, a blocker that survives to the cap, a dispute decided by a person, across a restart of every process.
- **The paid run** establishes that two real providers reviewed the same material, by its digest, and reports whichever disposition was given. It asserts nothing about what a model will say.
- **Filesystem independence**: the counterpart's worker as its own process with the installation's mirrors and workspaces unreachable. **A second host is not verified.**

## The steps, restated

1. **The Codex adapter and its bounds.** Provider-neutral results; the stream reader and what makes a reply usable (S4-1.8); the suite and a pass of a host (S4-1.7); the allowance at admission (S4-1.6); provider and model asked for on every call, and the account's view by provider (S4-1.9).
2. **The exchange.** Material and its digest; rounds with identities; findings with their own state; agreed, a dispute, not reviewed; supersession; the one gate-opening operation; a proposal pending (S4-1.1 to 1.4, 1.10).
3. **The work and the commands.** The counterpart's task and the Analyst's response through workers and the control plane; a counterpart that cannot be had, with its item, `retry` and `waive` (S4-1.5); `relay counterpart`, `doctor`, what the gate and the board show; the guide (S4-1.11).
4. **The real exchange** (S4-1.12).

## What I know is thin

- **Whether the bounds can be had without a container** is not known until the suite runs (S4-1.7).
- **An allowance of calls is not a limit on spend** (S4-1.6).
- **What Codex's counters include** is not established (S4-1.9).
- **Every change of basis restarts the exchange** (S4-1.2).
- **One kind of proposal; no substitute reviewer; no specialist review; no escalation of reasoning.**
- **A finding's evidence is text**, checked by nobody.
- **You are reviewing your own adapter, on the quota its calls will use.**

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for the slice 4 design), saying for each finding which step it belongs to.
