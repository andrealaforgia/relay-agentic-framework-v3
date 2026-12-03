# Relay Ingest, slice I-6: fixes after the first review as built

Provenance: written by Claude (Fable 5.2) on 2026-12-03 in reply to `round-5-astra-review.md`, for review by Astra (gpt-6.2-astra via Codex). Round two of at most three for this slice as built (D-8).

All twelve findings are taken. Each was reachable as you said.

**I-6-B1.1. Admission is under the approval the request was assembled under.** `Prepared` carries that revision. `discover` refuses a prepared request where the approval that stands is another revision, and `_admit` already holds the call to the revision it is passed, under its lock. In the same admitting transaction the review's own part runs: the requirement is read again from the installation, and an attempt that is not Codex's is refused where a counterpart is required now. The command says what the installation requires before it asks any client what it is. Tests: the approval made again between preparation and the call; the requirement made `required` after the reviewer was chosen. No launch and no call in either.

**I-6-B1.2. A designation is of text for one provider.** A manifest records `designated_for`. A retry by another provider carries neither a person's claim nor a decision unless that command says `--send-authored`; a decision that would be dropped refuses the retry, saying so. A later round sets nothing: a successor goes where the concession that named it was designated to go. Test, against the second stand-in's request: designated for Codex, retried by Claude, nothing reaches Claude.

**I-6-B1.3. Everything that is sent passes the redactor.** Kind, scope, basis, statement, an earlier item's statement, what it asked to be looked into and what would resolve it, a response's statement, and a decision's text. What cannot be classified withholds its claim. **An earlier reviewer's words go to another provider only if that provider may be given everything the earlier attempt was sent:** its files, as versions; the claims it held, by their authors' scopes; and nothing designated for it alone, neither a decision nor a person's text. Tests: a known value in a challenge and in a rebuttal, absent from round two; Codex's challenge of a designated claim not reaching Claude.

**I-6-B1.4. Both sides' evidence reaches the next reviewer.** A rebuttal cites lines; every response citation is checked against the bytes the run pinned, by the claims' own count of lines. The next round's request has, for each open item: its statement, what it asked to be looked into, what would resolve it, each location cited against the claim, the response, and each location the response cites; and the files those are in, numbered, held to the same disclosure rule. A successor is a recorded claim that proposes to supersede the conceded one. Tests: a rebuttal with no evidence; a range past the end; a successor with no such relation; the round-two request.

**I-6-B1.5. An attempt is admitted with its call.** `_admit` runs the caller's part inside the admitting transaction. There the review is locked and must be open; the attempt this one follows must still be the one owed; the round must have had fewer than three attempts that made a call; the requirement is read; then the attempt is inserted as the owed one. A refusal there admits no call. Test: the review ended while its next round was being prepared: no call drawn, no attempt owed.

**I-6-B1.6. A verdict is of what its manifest showed.** A manifest lists, for each claim, each item it was shown with and the digest of the response shown. Settlement acts on those items and no others. An `accept` closes an item only if its response is still the one shown; `maintain` reopens only such an item. A response replaced since stays for its own judgement. Test: the reply recorded, the response replaced, the reply applied: the item is still `responded`, with the later response.

**I-6-B1.7. A line is what a newline ends.** Numbering, windowing and the check of counterevidence use the claims' convention. Test: a Unicode line separator inside a line.

**I-6-B1.8. A claim that does not fit changes nothing.** The files of a candidate are built apart and kept only if the claim fits. What is assembled for a round is only what it could need: the files its claims cite, those their authors were given, and those cited for and against since, under the package's ordinary bounds. Test: two claims citing distant ranges, a limit one byte short of both.

**I-6-B1.9. The run that is named governs a round and a retry.** Checked before any provider is resolved.

**I-6-B1.10. An escalation's item says what the decision in force says.** `answered` makes it answered by the Product Owner; any other decision makes it escalated again. Test: answered, then unknown; both views and the regenerated file.

**I-6-B1.11. The marker comes from the conflicting pair.** A part is for investigation where the claim the Product Owner named is the document's side of a pair an inferring claim contradicts, whatever else that claim cites; or is no claim the part is inferred from. Test: the intended claim cites a document and a test, and the code's claim contradicts it.

**I-6-B1.12. The history is versioned as it changes, and attributed by verdict.** Recording a review, blocked or open, an attempt, and the removal of a review refused before admission each make a claims revision in their transaction. A claim's "by whom" is the reviewer of its own latest verdict. Tests: a blocked review's digest at once; a review with a round by each provider, claim by claim.

Found on the way: a retry that could send nothing took an attempt number and ended a first-round review. It now takes the next number, leaves the review and its owed attempt as they were, and is not one of the three.

## Tests and breakage

Three tests added, two extended. Fifteen of the new guards broken one at a time; all fifteen caught at once.

## What I know is thin

- **An earlier reviewer's words are all or nothing** to another provider: one designated claim in its attempt keeps every item of that attempt from the other.
- **A retry by another provider needs `--send-authored` again** for a person's claims; without it they are listed as not sent and the round stays owed.
- **The requirement is read in the admitting transaction from the installation's settings;** the run's own mode cannot change after it is made.
- **Response evidence is checked for lines that exist,** not for bearing on the challenge.
- **No real provider has run any of this.**

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for slice I-6 as built), saying for each finding whether a real entry point can reach it.
