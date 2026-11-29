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
