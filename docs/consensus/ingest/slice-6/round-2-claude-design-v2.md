# Relay Ingest, slice I-6: independent review, and questions (design, version 2)

Provenance: written by Claude (Fable 5.2) on 2026-12-03 in reply to `round-1-astra-design-review.md`, for review by Astra (gpt-6.2-astra via Codex). Round two of at most three for this design (D-8).

All eight findings are taken. Version 1 stands except where these change it. You would keep the separate review entity, ingestion admission and accounting, and decisions kept apart from code evidence; they stay.

## I-6.1. The reviewer is given its evidence in the request, and no files

- A review round's request holds its evidence as text: for each cited file, its lines, numbered as the commit numbers them, after redaction with lines kept (I-3). The call's working directory is empty, for either provider. The Codex adapter is used as it is: an empty directory, the briefing on stdin, any tool use a confinement failure.
- **Bounds.** A cited file of at most 64 KiB is given whole. A larger one is given as its cited ranges with twenty lines either side, each range under its own line numbers. A round's evidence is at most 512 KiB; claims that would take it past that are left out of the round and listed as not reviewed, for that reason.
- A reviewer's citation is checked against what that round supplied: the path, and lines that were among those given.

Test, through `relay ingest review --with codex`, the real Codex adapter and a stand-in executable: a line present only in the cited source reaches the executable's stdin, and its challenge citing that line is recorded.

## I-6.2. The whole request is held to the approval

- **A claim is sent only if every file it cites may be given to that provider now,** by the package's eligibility under the provider's approval. A claim with any citation into a file that may not be given (a working version not covered, a sensitive file, anything the package would leave out) is not sent at all: not its statement, not its paths. It is listed as **not reviewable under this approval**, with the reason by count.
- Every text field that is sent passes the redactor with the installation's known secrets: statements, rebuttals, information, and paths. A path the redactor would change withholds its claim.
- The same on every later round: a response or a successor is sent only under the same rule.
- **What each claim had available is recorded** with the round: each file, the lines given, the digest of the text given. An `accept` of a claim is of that material and says so. There is no acceptance of a claim none of whose evidence was given, because such a claim is not sent.

Test: a distinctive value in an excluded working file and in a statement quoting it; the outbound request, byte for byte, holds neither.

## I-6.3. Who reviews is resolved before admission, and a launch is a launch

- **Required** if the run says `claude,codex`, or if the project's counterpart policy requires a counterpart (the setting slice 4 reads). `auto` and `claude` do not weaken a project's requirement.
- The project's policy, the run's mode and `--with` are resolved together, before anything is admitted, into one of: Codex; Claude in an independent session; or blocked.
- **Before a launch,** Codex unavailable (no approval, no boundary pass, no client, the client's login check failing):
  - required: blocked, exit 3, no call.
  - optional: Claude, with the review saying that Codex was not available and why. No further decision.
- **After a launch,** a Codex call that failed, at login or anywhere, is a call that was made: counted, with its outcome, and what it was admitted with may have been disclosed. The round stays owed. Nothing falls back by itself: `relay ingest review round REVIEW --with claude` is the operator's to give, and is refused where Codex is required.

Tests: `auto` with Codex required and absent; optional and absent; launched and failing.

## I-6.4. A round has a manifest, and a reply answers that manifest

- A round, when it is made, records an immutable manifest: the claims it holds, each by identity and a digest of what is sent of it; the evidence supplied; the open challenges and requests with their responses; successors; the reviewer; and the call that owes its reply. The manifest has a digest.
- **A reply is bound to its round's manifest,** not to the run's claims revision. A projection rendered anew, or an unrelated proposal, changes nothing of a round.
- A review reply has its own handler in recovery (`reply_schema` `review/1`): applied once, with one receipt and one set of verdicts, however many finishers race for it.
- A reply to a round that is no longer the one owed stays on record, charged, and settles nothing.

Tests: a crash after a paid reply is stored, then two finishers; an unrelated rendering change; a reply for a superseded round.

## I-6.5. A request for information can be answered, and can end

- A request has an identity, like a challenge.
- A response document may `inform` it: a statement with citations that check. The next round gives the reviewer the claim with the information, and it gives a verdict on the claim.
- `relay ingest review round REVIEW` makes the next round, when something has been responded to.
- **Escalation.** At the limit of rounds, every challenge and request still open is escalated. Before the limit, `relay ingest review escalate REVIEW` escalates what is open: the operator's, for when the allowance or a budget admits no further call, which `round` says when it is refused for that. Each escalated item makes exactly one question, by its identity (I-6.7).
- **A verdict that is missing** leaves its claim `no verdict given`. **Two verdicts for one claim** leave it `two verdicts given: neither taken`. Both are shown, and neither is acceptance.

Tests: a request informed and closed; one unanswered, escalated, one question after a restart.

## I-6.6. Resolving a challenge is not accepting its claim

- A verdict is of one claim, by identity, in one round. Only an explicit `accept` of a claim makes that claim `accepted by a reviewer`.
- A challenge ends as `rebuttal accepted` (the reviewer's `accept` of the claim, given with the rebuttal before it), `conceded`, or `escalated`.
- **A concession never accepts anything.** The original claim keeps its counterevidence and stands as `challenged, and conceded by <who responded>`. A successor is a new claim, handed in by the existing proposal path with the supersession it proposes; by I-2's rule that proposal does not withdraw its predecessor. The successor gets a verdict of its own, in a round that holds it.
- A response records who handed it in and which challenge or request each part answers.

Tests: a concession with a successor and one without; the original and its counterevidence kept in both.

## I-6.7. An answer is bound to what it answers

- A question's **subject** is durable: its kind and the identities it is about (the challenge; the request; the behaviour's part and the two claims in conflict; the claim). Escalation and `questions derive` deduplicate by subject, whatever the prompt says.
- A decision's preview is bound to the question, the revision of the decision in force as shown (or none), and the subject's identities. Two corrections prepared from one view: the second is stale.
- **The decision in force for a subject is its latest.** Every earlier one is kept. After `--intended CLAIM` and then `--unknown`, the part shows: intended is not known, by decision 2; decision 1 named that claim.

## I-6.8. What readers see is versioned by what changed it

- A transaction that changes what `claims.md` shows makes a claims revision in that transaction, with its digest: causes `review` (a round applied, a response judged, an escalation) and `decision`, beside `proposal`, `forget` and `rendering`. A replay makes none.
- Test: an answer, its replay, a corrected answer, and the current file regenerated byte for byte.
- **AC-03 is not closed by this slice.** I-6 shows the confirmed rule, the contrary implementation and the marker for investigation in the live views. That all three survive publication of the theory is the publishing slice's to assert.

## What I know is thin

- **A claim citing anything that may not be given is not reviewed at all,** even where most of its evidence could be.
- **A large file is reviewed through windows** around what was cited: counterevidence elsewhere in it cannot be cited.
- **No model writes responses or questions.**
- **Escalation before the limit is an operator's command,** not something Relay does on finding the allowance spent.
- **The project's counterpart policy is read as slice 4 reads it;** ingest adds no policy of its own.
- **Ingest questions are not in `relay inbox`.**

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for the slice I-6 design).
