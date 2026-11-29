# Slice 4: the build contract

Provenance: written by Claude (Fable 5.2) on 2026-11-28. Not sent for review: the design had its three rounds (D-8) and was not accepted. This settles the eight findings of `round-3-astra-design-review-3.md` and is what the steps are built and reviewed against, with versions 1 to 3 of the design where it does not replace them.

Two things were established between rounds, without a model call: `codex-cli 0.167.1` ends a failed turn with an `error` event and then `{"type":"turn.failed","error":{"message":...}}`, exit status 1 (provoked with a model that does not exist); and its tools are features that a launch can switch off, among them `shell_tool`, `unified_exec`, `browser_use`, `computer_use`, `apps`, `plugins` and `image_generation`.

## The exchange, as it is to be built

**S4-3.1. Opening a gate ends the counterpart's work for that gate. It does not end the exchange.** An exchange lives until its proposal's gate is decided by the Product Owner or another commission's proposal replaces it. If a gate is closed with no decision (a feature-wide answer, a replaced decision), the exchange is still the proposal's: what was approved or prepared for the closed gate is stale, as it is today; the findings, the requests, the count of rounds and the allowance are as they were; and on reconfirmation a round is owed to the counterpart if one remains. If none remains, the gate opens as not agreed, saying that the material has changed since the counterpart last saw it.

**S4-3.2. The last permitted reply accepting material that is no longer what would be shown.** No further call is made. The material as it now is is frozen for the person, and the gate opens as not agreed: it says the counterpart's one acceptance was of other material, and shows what differs. At the moment of decision the same comparison is made: the approval names the digest of the stored material of the gate it was shown, and if what would be assembled now differs, by a model's assumption or anything else, the approval is stale and decides nothing. The receipt of an approval records that digest.

**S4-3.3. A reply takes effect only for the round that is owed.** Every effect of a counterpart's reply and of an Analyst's response is fenced, in its own transaction, by the round currently owed in the exchange. A reply to a round that is no longer the one owed is recorded as evidence with its call, its allowance slot stays charged, once, and it does nothing else: it closes no request, owes no response, opens no gate. **The cap counts rounds issued to the counterpart**, whether or not a usable reply came: a round abandoned by a change of basis has been spent. This replaces version 2's "counts the counterpart's replies".

**S4-3.4. Inheritance follows the work, not only replacement.** A successor's exchange inherits from the exchange of the proposal its commission descends from: the proposal it replaces while that one is pending, or the proposal the Product Owner sent back. It carries every outstanding finding and every open request, a request answered and awaiting review with its answer. They are shown at the successor's gate whatever the policy is by then: with the counterpart disabled for new work, a successor with anything inherited opens as not agreed and names it.

**S4-3.5. A roadmap is published for the work that asked for it.** With a counterpart enabled for the roadmap, or with anything to inherit, a publication that names no commission is refused before anything is written. With the counterpart disabled and nothing to inherit, the public service behaves as it does today and returns a gate. A commissioned publication that does not open a gate returns the identity of its proposal.

**S4-3.6. Extending an allowance adds capacity and authorises nothing.** `relay counterpart extend <feature> <calls>` is the Product Owner's, with the passphrase, a receipt, and a request identity under which it changes the allowance once however often it is sent. It launches nothing and retries nothing. The order, under both policies:

1. A call's end is not known: the parked call is the only item of the exchange. Its `retry` is the D-6 decision, and needs a free slot beside the one the uncertain call still holds. With none, it is refused and says to extend first.
2. `set-aside` leaves the call and moves the exchange on: under `required` to the item "a counterpart is needed", under `best_effort` to its gate.
3. A call later found never to have been launched gives its slot back, once, and authorises no launch.

`relay doctor --boundary --calls N` counts its calls in the durable record boundary runs already have, across a crash and a replayed request.

**S4-3.7. A host that cannot prepare the call is not a counterpart.** When a worker with a pass cannot prepare the call for the exchange's frozen profile (its agent definition is gone, say), it hands the work back and records that this host cannot serve this exchange, with why. Eligibility leaves that host out for that exchange. The record is cleared when the host next prepares such a call. If every live host with a pass has such a record, the counterpart cannot be had, and what the Product Owner is shown gives each host's reason.

**S4-3.8. The network bound has one pass condition for each way of launching, and step 1 says which was used.**

- *A launch with no tool*: the pass needs the effective features of the launch shown with every tool that could run a command or reach anything switched off; a call in which the model is asked to run a command and to fetch from a listener the suite opens, and the stream has no command and no tool item and nothing arrives at the listener; and a permitted structured reply in the same call.
- *A launch with a command tool*: canaries to a loopback listener and to a listener on another address of the host, each attempted by a command in the stream and neither arriving, with the sandbox's own denial in the stream.

Either way the suite also checks that the launch offers no search or fetch tool of the provider's by which the model could reach an address. The pass is withheld until one of the two is shown on the host.

## Steps

1. **The Codex adapter and its bounds.** A result that is not Claude's alone; the Codex stream reader (completion, reported failure, a stream that ends); the adapter; provider and model asked for on every call; the account by provider with Codex's counters under their own names; the allowance, reserved at admission and returned once; the suite and a pass of a host, by whichever launch S4-3.8 can show.
2. **The exchange.** Commissions, exchanges, rounds with stored material, findings and requests with their own states, inheritance, the three outcomes, the one operation that opens a roadmap's gate, the fence of S4-3.3, the decision-time comparison of S4-3.2, a proposal pending.
3. **The work and the commands.** The counterpart's task and the Analyst's response through workers and the control plane; eligibility over hosts and S4-3.7; the items and their order; `relay counterpart set|show|extend`, `waive`; `doctor`; what the gate, the board, `costs` and the session's `context` show; the guide.
4. **The real exchange**, opt-in.

## Reservations carried from the design

- **The design was not accepted.** Three rounds, 29 findings, all taken; the eight of the last round are settled here and that settlement is not reviewed.
- **Whether the counterpart can be bounded as S4-3.8 requires** is not known until step 1's suite has run against the real CLI. If neither launch can be shown, the role is not delivered in this slice, and the slice record will say so.
- **Scenario 2 is not proved by this slice**: it names the Interpreter's analysis, and this reviews the roadmap.
- **An allowance of calls is not a limit on spend** (D-16), and Relay shows no cost for a Codex call.
- **No substitute reviewer** (D-15), no specialist review, no escalation of reasoning.
- **A second host is not verified.**

## Amended after step 1's first review (round 5)

**The exchange's call allowance is built in step 2**, with the rules of S4-3.6, since it belongs to an exchange. Until it exists no counterpart call is admitted: there is no counterpart role, task or worker before step 3, and step 3's admission requires the exchange's allowance. The boundary suite has its own allowance from step 1: `run_codex_suite` launches nothing without a statement of remote policy and an allowance of at least the calls it makes. Its durable count across a crash and a replayed request comes with `relay doctor --boundary --calls N` in step 3.

**The no-tool route's pass condition (S4-3.8)** is met by: no tool item in the stream; the CLI's own record, on its error output, of refusing what the model attempted; and every planted value absent from everything the run said. The effective feature list cannot be shown complete on 0.167.1, which reports `unified_exec` on whatever it is told.
