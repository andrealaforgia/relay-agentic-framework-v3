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

## Step 3a as built: the review's work, done by workers

Step 3 is in two parts (D-17). This is the first.

| Round | Astra's disposition | What it found |
|---|---|---|
| 11 | CHALLENGE, 13 | The allowance skipped under optimised Python; a valid reply lost when the basis moved during the call; a review bought while the proposal awaited its author; the Analyst without its draft; an accepted finding answered by a restatement; the counterpart needing the installation's workspaces; a call through another provider; a pass the worker could not use counted; an unreadable definition not counted; a round given up after a slot came back; a pause spending the review; rounds of the build before left with no work; remote policy installation-wide |
| 12 | CHALLENGE, 9 | An upgrade discarding a review; an admitted call stranded before launch; an installation restatement wiping host statements; a receipt answering another scope; a stopping worker excluding its host; a worker on the wrong Redis counted; a host unable to make the call's place counted; response work owed again unable to publish; an accepted finding answered by the same stories |
| 13 | CHALLENGE, 7 | A fresh host unable to state its policy; the earlier build's host receipts colliding; one worker's missing pass excluding another of the same host; a failed policy read taken for none; a setup failure after admission leaving a review owed; an accepted finding answered by an assumption refused; the Analyst not shown its earlier answer |

Twenty-nine findings, every one reachable, every one fixed with a test. **The part was not accepted.** Round 13's seven were fixed without a further round and are not reviewed.

What it does:

- **The work.** A round owed is work for a worker of the counterpart role, through Codex, and a reply that leaves the Analyst something to answer is the Analyst's work. Each is owed, claimed, admitted, called for and applied like any other work. The round names its work, and names a successor when the work is owed again.
- **What each call is given.** The counterpart has the round's stored material, the outstanding findings with the Analyst's answers, and the answered requests. It has no checkout and no tool, and an empty place on its own host. The Analyst has the proposal as reviewed, the reasons the counterpart gave, and what it answered before when it is asked again. It answers each finding and request and then restates or revises. An accepted finding needs a revision that changes what the counterpart will see.
- **What a call is about.** A counterpart's work is about its round. A reply after the basis moved reaches the exchange and is kept as evidence. No call is bought while the proposal awaits its author. Work its round no longer asks for ends, and admission asks the round.
- **The allowance.** Each counterpart call takes a slot where it is admitted, before anything is written. A call that never started gives it back.
- **Whether a counterpart can be had** is decided by the control plane's pass. It counts a counterpart worker only if:
  - it is alive and has beaten lately, which it does only while its Redis is the control plane's;
  - its host has a fresh pass for the exchange's provider and model;
  - and the worker has not said it cannot serve that exchange.

  A worker says it cannot serve when its definition is missing or unreadable, when its exact bounds have no pass, when its host has no statement of policy, or when its call could not be started there. It is cleared when it is next admitted a call. With no such worker after the policy's wait (D-18), or with the allowance used and nothing running, the review is the policy's. It is never given up while the feature is paused.
- **Policy per host.** A counterpart host's remote policy is its own statement, made with `--counterpart-host`, and no other statement serves it.
- **Upgrade.** Rounds left with no work are owed it once, and a result admitted by the build before is judged by its round.

Deliberate breakage across the part and its three rounds: 55 breakages, 54 caught at first. One was aimed at a line quoted wrongly and was caught when aimed again. One guard, the provider check at admission, was removed when breakage showed it could not fail.

Reservations:

- **Round 13's fixes are not reviewed.**
- **No person can act on a review yet.** No item, `waive` or `extend`, so a review waiting under `required` waits until 3b. The parked-call retry when the allowance is used is 3b's first test.
- **The counterpart's reasoning effort is not configured**; every call records none.
- **The filesystem independence of a counterpart host** is shown through the composition, not by a worker process with the installation's roots inaccessible.
- **The two-Redis history** is shown by the beat's condition and the decision's reading of it, not through two processes.
- **Eligibility matches a pass by host, provider and model**; a worker whose exact runtime has none says so at its first refusal, and until then it is counted.
- **The wait starts when the round is issued.**
- **Nothing checks that a finding is true.**

`make check` on the commit that closes the part, run with compiled files cleared first: 1636 tests, 6 skipped (the ones that make paid calls).

## Step 3b as built: what the Product Owner can do about a review

| Round | Astra's disposition | What it found |
|---|---|---|
| 14 | CHALLENGE, 14 | An extension funding another exchange; exact replays of the new decisions refused; a late result undoing a set-aside; a stale retry stranding a review; a returning worker unable to take a review; a waiver not of the dispute or of its occasion; another provider tried; a call limit the doctor could ignore; a frozen review needing a pass the doctor could not make; a paid result unreadable on replay; the doctor reading a revoked pass; patience changed under a review; a retry's terms unsaid; the wrong person named on the board |
| 15 | CHALLENGE, 13 | A best-effort set-aside buying another round; a late refund reopening parked work; a waiver of material not shown; seeing a worker ending the wait; a repaired pass not counting; waits from before the upgrade; extension replays; the doctor's handle; a `--review` request changing projects; a retry consuming another host's attempt; a code for an impossible extension; numbers a review cannot hold; a parked response shown as a question |
| 16 | CHALLENGE, 12 | An ineligible worker closing the waiver; an offered round reviewing superseded material; a set-aside cutting a required review's rounds; a retry of an offered round answered stale; a pass for another boundary repairing a refusal; a `--review` result unreadable once its review ends; the second build's doctor handles; an earlier stale extension receipt; the inbox failing when a review is taken; a parked call's terms after a refund; the upgrade reading a mention of an allowance as one used; a set-aside response named as the Product Owner's turn |

Thirty-nine findings, every one reachable, every one fixed. **The part was not accepted.** Round 16's twelve were fixed without a further round and are not reviewed.

What it does:

- **The effort.** A review fixes its reasoning effort (`xhigh` by default), its patience and its other limits when it starts. The counterpart's call is made at that effort, and only a pass at it counts.
- **The item "a counterpart is needed".** A required review that cannot get a counterpart waits, as an item that says why (no worker, its allowance used, or its call set aside) and shows the dispute: each finding and request, the proposal's material and revision, and since when it has waited.
  - `relay retry` wants the work again. With a slot free it owes the same round again, or a new one if the proposal changed. With no round left it opens the dispute's gate. Otherwise it is stale and changes nothing.
  - `relay waive` opens the gate as it stands, saying it was waived.
  - Each is held to the review and the occasion as shown, and replayed by its receipt.
- **A returning counterpart.** A review that waited only for want of a counterpart is offered to one that appears: its round, or a round of the proposal as it now stands. It waits until a worker is admitted a call of it, after its bounds are shown to hold, and only then does the wait end and the item close. Nothing is offered while the feature is paused. A worker's refusal for want of a pass is repaired only by a pass of the boundary it lacked.
- **Allowance and parked calls.** `relay extend FEATURE CALLS`, also `relay counterpart extend`, is held to the review and allowance shown and authorises nothing. A parked counterpart call's retry shows its terms, and is refused with no slot free. A late refund leaves the park as it is. Setting a call aside moves the review on in its own transaction, and ends a best-effort review's rounds.
- **Configuration and the doctor.** `relay counterpart show | set` sets only what Relay can serve and store. `relay doctor --boundary --counterpart --calls N [--review FEATURE]` tries this host's bounds, at a review's own profile if asked, and reads a request's result first when it is sent again. The plain doctor reports the counterpart as admission would judge it.
- **What is shown.** The board and the session show each review and whose turn it is, including when it is the Product Owner's on a parked call or a question. The guide has the counterpart.

Deliberate breakage across the part and its three rounds: 63 breakages. 58 were caught at first. Four survivors each showed a test missing or too short, now added or carried further: a decision held to the review as shown, the occasion of a wait, offered work outliving the wait, and a required review's next round after a set-aside. One was aimed at a line the formatter had rewrapped and was caught when aimed again.

Reservations:

- **Round 16's fixes are not reviewed.**
- **The doctor's earlier handles** are read by request, not replayed from databases of those builds.
- **Two checkouts** are not played for a `--review` request; its project and review are in its handle.
- **An earlier stale extension receipt** is tested at the receipt reader, with a journal entry, not through a command, since no command now makes one.
- **A required review whose last round no longer fits the proposal** is offered a new round only if one is left. Otherwise it waits for the person.
- **Nothing checks that a finding is true.**

## Step 3, closed

Step 3a's 29 findings and step 3b's 39 were all fixed; neither part was accepted. Each part's last round of fixes is unreviewed. Step 4, the real exchange, is next.

`make check` on the commit that closes the part, run with compiled files cleared first: 1681 tests, 6 skipped (the ones that make paid calls).

## Step 4 as built: the real exchange

| Round | Astra's disposition | What it found |
|---|---|---|
| 17 | CHALLENGE, 8 | The paid test passing without its proof; a resolved finding losing its exchange; an inherited finding shown as raised in round zero; a closed request losing its earlier answer; the agent behind a reply not shown; an invented identity allowed where there are none; the doctor's runs cut off at a minute; the restart through a dispute unproved |
| 18 | CHALLENGE, 8 | A standing finding without the counterpart's reason; two send-backs erasing the middle review; a carried request losing its answering round; a verdict kept as evidence looking effective; the briefing asking for a list the schema leaves out; the paid proof not comparing the material shown; a dispute of a question rejected; the restart passing without a replacement worker |
| 19 | CHALLENGE, 8 | Two real-provider tests outside the subscription guard; sign-in not enforcing the spending limit; an effective verdict labelled as taking no effect; a reservation without its evidence; a request carried before the upgrade losing its answering round; the paid proof accepting misquoted rounds; the restart proof able to miss its stopping point; a subscription's estimate called a charge |

Twenty-four findings, every one fixed. **The step was not accepted.** Round 19's eight were fixed without a further round and are not reviewed.

What it established: a real Claude Analyst and a real Codex counterpart, each a worker process, through the command line alone, to a gate that shows what was said. Four real runs were made, each through the Claude CLI on a claude.ai subscription and the Codex CLI on a ChatGPT plan, with no per-call credential.

| Run | Outcome | Claude's figure (API prices, against the plan) |
|---|---|---|
| 1 | The Analyst's response was refused three times for naming findings otherwise than by identity, and parked | about 2 cents |
| 2 | Challenge, revision, acceptance: `agreed` | 1.6 cents |
| 3 | An overlap resolved; rounding and negative amounts asked of the Product Owner and standing at the cap: `not_agreed` | 2.6 cents |
| 4 | Two challenges, `not_agreed`, with the round-18 checks | 1.4 cents |

Codex reported tokens and no price for any of its calls.

What the runs changed in Relay:

- **Identities by schema.** Each model is offered exactly the identities it may name, as an `enum`, and a field with nothing to name is left out of its schema and its briefing.
- **What the gate shows of the review.** For each finding, outstanding or resolved, what was said of it round by round, across every review it was carried through, from where it was first raised; a reply kept only as evidence is marked as having taken no effect. Each reservation with its evidence and proposed resolution. Each closed request with its earlier answers, and the review and round it was answered and closed in. Each reply with the agent definition and hash that gave it.
- **The proof.** The paid test compares the material, rounds and questions `relay show` gives with the record. A scripted test of every process shows a dispute surviving a restart to its gate, served by a replacement worker, and decided once.
- **D-20.** No call may be billed beyond the subscriptions. Every real-provider test is marked, and stopped before launch unless both CLIs say they are on subscriptions, no per-call credential is set, and the Product Owner has confirmed nothing is bought beyond the plans (`RELAY_WITHIN_SUBSCRIPTIONS=1`). The provider's figure is shown as a report at API prices, not a bill.

Deliberate breakage across the step: 24 breakages, 23 caught at first. One showed a test too gentle, a CLI status that failed while looking signed in, and it now catches it.

Reservations:

- **Round 19's fixes are not reviewed.**
- **Four real runs, one problem, the cheapest models**, and `best_effort` only.
- **The Analyst answered a product question by listing it in its proposal** rather than by asking it through Relay; the counterpart's request for the Product Owner reached the gate, not the inbox as a question.
- **No further real run is made until the Product Owner confirms** that the subscriptions buy nothing beyond their plans.

## Slice 4, closed

Four steps (step 3 in two parts): 160 findings over fifteen rounds, all fixed; none accepted; each part's last round of fixes unreviewed. What it delivers: a second provider reviews the Analyst's roadmap before it reaches the Product Owner, under a policy (`required`, `best_effort`, `disabled`) and an allowance of calls, through workers on hosts whose bounds have been shown to hold, with every reply on record and the whole review shown at the gate. The Product Owner can retry, waive or extend a review that waits, and decides the roadmap whatever the review said.

`make check` on the commit that closes the slice, run with compiled files cleared first: 1700 tests, 7 skipped (the ones that call real providers).
