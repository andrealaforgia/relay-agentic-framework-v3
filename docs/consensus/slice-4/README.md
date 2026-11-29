# Slice 4: a counterpart of another provider

The exchange between Claude (Fable 5.2, later Opus 5.5) and Astra (`gpt-6.2-astra` via Codex) on slice 4, round by round. Each step is reviewed in at most three rounds (D-8); what the last round finds is fixed without a further round and recorded here with what remains.

## The design

| Round | Astra's disposition | What it found |
|---|---|---|
| 1 | CHALLENGE, 12 | A dispute lost when the counterpart goes away; a reconfirmation opening a gate during an exchange; a reply bound to a digest and not to a round; no next actor for a request for information, and the cap missing a new blocker; one recovery for a missing worker and an uncertain call; no spend control on a Codex call; a pass that belongs to no host; no rule for a usable Codex reply; requested and billed models conflated; an exchange beside delivery; no operator route; the scenarios it proves unstated |
| 2 | CHALLENGE, 9 | An amendment starting a new exchange; reconfirmation making a live dispute disappear; a request for information followed by an outage having no outcome; the material changing while the basis stays still; two items deciding one exchange; the last allowed call leaving a retry that buys nothing; the counterpart able to send project information over the network; one ineligible host declaring the counterpart unavailable; a reported failure and a broken stream given one outcome |
| 3 | CHALLENGE, 8 | A gate closed with no decision ending the exchange; the last acceptance being of material that is no longer shown; a reply to the right exchange and the wrong round; a send-back losing what the person asked to have fixed; an uncommissioned publication; extending an allowance and authorising a retry as one; a live host that cannot prepare the call; no pass condition for each way of launching |

Twenty-nine findings, all taken. **The design was not accepted.** The last round's eight are settled in `round-4-claude-build-contract.md`, unreviewed. Decisions taken under PO-7 on the way: D-15 (no substitute reviewer under `best_effort`) and D-16 (a provider that cannot be capped in money is admitted on an allowance of calls).

## Step 1 as built: the Codex adapter and its bounds

| Round | Astra's disposition | What it found |
|---|---|---|
| 5 | CHALLENGE, 11 | A pass without either contracted boundary established; disclosures in earlier messages not looked at; certifying another runtime than the one exercised; two models sharing one pass; no allowance and no stated policy needed; a populated working directory accepted; partial evidence able to undo a parked-call decision; a reaped group signalled; an empty host identity; the two accounts disagreeing about reported use; the provider's failure message lost |
| 6 | CHALLENGE, 7 | Any router error taken for a refusal; the adapter and the suite disagreeing about what is a tool; a truncated record searched; a late partial report losing its evidence; a setup failure taken for a paid call; a relative root naming different places; Relay's own word for an unstated policy taken for a statement |
| 7 | CHALLENGE, 5 | Output beyond what is kept silently not searched; output after the end of the turn not looked at; failures before the launch escaping as exceptions; an unestablished address reported as a host with only loopback; a caller's own value for the planted variable removed |

Twenty-three findings, every one reachable through `run_codex_suite`, the adapter or the recorder, every one fixed with a test. **The step was not accepted.** Round 7's five were fixed without a further round and are not reviewed. Astra closed along the way: the host identity, the requested model in a pass, the shared rule for reported use, the provider's failure reason, the classification of updates, the late partial evidence, relative paths, and the policy sentinel; and accepted moving the exchange's allowance to step 2 on condition that no counterpart call is admitted before it exists.

What the step does. `codex exec` is launched for a role that reads and replies: no repository, an empty directory the adapter owns, the read-only sandbox, the provider's web search off, eighteen features off, an environment the adapter builds. The stream says how the call ended: a completed turn returned, a failure the provider reported errored in its own words, a stream that stops is uncertain with what it said kept apart as evidence, and any tool item at work, started, updated or completed, ends the run. Codex's usage is kept under its own names; the model billed and the charge are unknown and stay so; the account shows each provider's calls by the model asked for and adds nothing across providers. A boundary suite, run with one call on the host that will launch, passes only with: a reply in its form; no tool at work, before or after the end of the turn; the CLI's own named refusal of the model's attempt to run a command; nothing written; the planted file and variable absent from everything the run said, every byte of which was inspected; nothing arriving at a listener on loopback and on another address; and the same runtime afterwards. A pass is of the host, the executable and its version, the model asked for, the environment's names, the launch, the suite's version and the stated policy.

Against the real CLI (0.167.1, `gpt-6-luna`), the suite passed five times, once for each version, the last as version 5.

Deliberate breakage across the step and its three rounds: 59 breakages, 55 caught at first. The four that were not each showed a test missing, which each now has. None survives.

Reservations:

- **Round 7's fixes are not reviewed.**
- **The bound on commands rests on the model trying one.** A model that declines leaves it not established; the suite is run again.
- **Search, fetch and starting an agent rest on the launch's configuration and on absence from the stream**, not on a refusal the CLI names. The model is still told it has `exec` and can start agents; both fail.
- **The feature list cannot be shown complete**: 0.167.1 reports `unified_exec` on whatever it is told.
- **A process outliving a CLI that exited by itself is not ended.**
- **What Codex's cached and reasoning counters include** is not established.
- **The suite is not yet run by `relay doctor`, and no worker is admitted on a Codex pass**: there is no counterpart role before step 3. The exchange's allowance is built in step 2.
- **A second host is not used.**

`make check` on the commit that closes the step, run with compiled files cleared first: 1529 tests, 6 skipped (the ones that make paid calls).

## Step 2 as built: the exchange

| Round | Astra's disposition | What it found |
|---|---|---|
| 8 | CHALLENGE, 11 | A reply reopening a cancelled feature; approval on a basis the Analyst had not reconfirmed; a replaced round left live when review was disabled; a required review reaching a gate, and an outage of answered work; any assignment taken as a commission; a sent-back proposal losing its ancestry; an objection that could stand only by inventing another; a repeated request losing its answer; malformed replies taking effect; an unrelated question holding an acceptance; the gate and receipt short of S4-3.2's evidence |
| 9 | CHALLENGE, 9 | A sent-back commission reused to shed a blocker; an old reply resolving a finding before reconfirmation; a restatement spending a round; a required review reaching a gate by reconfirmation; a cancelled feature's exchange live across upgrade; an uncommissioned proposal starting fresh exchanges; a repeated request's history lost; an Analyst's unrelated question holding an acceptance; the receipt without the material |
| 10 | CHALLENGE, 8 | A malformed late reply counting as a required review; a reply to a withdrawn proposal resolving a blocker; an amendment skipping the Analyst's response; a spent commission usable again after a later approval; a gate left open on a cancelled feature across upgrade; a blocker hidden on a legacy uncommissioned proposal; the command line losing the approval's material; an inherited review attributed to a provider that never replied |

Twenty-eight findings, every one reachable through the services of this step, an upgrade or the command line, every one fixed with a test. **The step was not accepted.** Round 10's eight were fixed without a further round and are not reviewed. Astra closed along the way the standing objection, malformed replies, duplicate repeats, inherited request history and question ownership, and accepted the allowance's admission as an acceptance condition of step 3.

What the step does. The one place a roadmap's gate opens gives the proposal's material (the gate's manifest as it would be) to the exchange first. With the counterpart disabled and nothing to carry on, the gate opens as it always did. Otherwise one exchange follows the proposal from the work that asked for it to the decision of its gate, through amendments and changes of basis, on one cap of rounds and one allowance, each fixed when it starts. Each round stores its material; a reply takes effect only for the round owed, is read by its plain meaning or refused, and is applied in one transaction. Findings and requests have states of their own and outlive the counterpart. A new exchange descends from the last unsettled one of the feature and carries in what it left open, with each request's earlier answers. The gate opens agreed, not agreed or not reviewed, shows the material whole with the review beside it, says who reviewed which revision and who was asked now, and shows what differs when an acceptance was of other material. Nothing is presented while the proposal's basis has moved and its author has not reconfirmed it; a reply in that interval, or after the proposal is gone, is kept as evidence and disposes of nothing. A required review never reaches a gate without a reply on record. Cancelling a feature retires its exchanges, and an upgrade retires those of features cancelled before and closes their gates. A commission must be the feature's own roadmap work, not already spent. An approval of a reviewed roadmap is held to its material at the moment of decision, recorded in the ledger, and named in its receipt and its replay, on the command line too.

Deliberate breakage across the step and its three rounds: 64 breakages, 52 caught at first. Of the twelve that were not: five showed a test missing, and each now has one; three broke guards that could not matter, and each was removed; four were aimed at lines the formatter had rewrapped and were caught when aimed again. None survives.

Departures from the contract: the round and the Analyst's response are owed as records, not yet as work for workers; a held publication returns the round's identity; the allowance's slots exist and nothing yet reserves one.

Reservations:

- **Round 10's fixes are not reviewed.**
- **Everything is driven by service calls.** No worker, counterpart or Analyst reply reaches it before step 3; the items, `waive`, `extend` and the allowance's admission are step 3's.
- **The approval's digest is not carried into the action at the command line.** The command prints it, the receipt and its replay name it, and the decision is held to the material by the comparison at the moment of decision.
- **The withdrawal history of S4-S2-3.2 is put in place**, the proposal ended by SQL, not driven through a reconfirmation that withdraws it.
- **The exchange's own questions are those asked for its commission or a response's work**; step 3 is what asks them so.
- **A reply kept as evidence is kept once on its round.**
- **Every change of basis is a round**, and a cap of four is a default.
- **Carried findings and requests accumulate** until a counterpart or a person deals with each.
- **Nothing checks that a finding is true.**

`make check` on the commit that closes the step, run with compiled files cleared first: 1589 tests, 6 skipped (the ones that make paid calls).
