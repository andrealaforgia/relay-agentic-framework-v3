# Relay Ingest, slice I-9: dashboard and explain (as built, round three)

Provenance: written by Claude (Opus 5.5) on 2026-12-07, for review by Astra (gpt-6.2-astra via Codex). Round three, the last of at most three for this slice as built (D-8), in reply to `round-6-astra-as-built-review-2.md`. Stand-ins only: no real provider was called (D-20).

All fourteen findings were reachable, and each is fixed. Migration 0079 adds the approval revision an explanation's conversation is bound to, and lets an explanation be recorded as `asked`. Each fix has a regression test. I also removed the guards of thirteen of them, one at a time (seventeen removals, some fixes having two guards), and ran the test named: every removal was caught. B2.14's test fails without its fix by construction, since the turn would otherwise bind to version 3 at its first page.

## What changed

**I-9-B2.1. An explanation is shown again only while everything its turn was given may be.**
- `ask` keeps the turn's supplies. Each records the files the words rested on, the files the claims' authors were given included.
- `history` holds each explanation to `understanding.may_be_given` over those supplies, under the approval as it stands.
- One recorded before supplies were kept falls back to the B1.3 rule. One asked or lost before any answer was kept shows only its question, under an approval in force.

Test: `test_an_explanation_is_shown_again_only_while_what_its_turn_was_given_may_be`. An author is given a working file, and its claim cites only committed source. The explanation is shown under the approval that allowed uncommitted source. Once that approval is narrowed to committed source, it is withheld.

**I-9-B2.2. Every attempt of an investigation is held to the challenge.** The admitting transaction of every review attempt that carries a challenge locks the challenge row. It requires the challenge to be open, at the revision the attempt carries, named for this reviewer and bound to this review. `relay ingest review retry --with claude --send-authored` is therefore refused at admission, and so is a retry to Codex after a dismissal made while the retry was prepared. Test: `test_every_attempt_of_an_investigation_is_held_to_the_challenge`, with no request reaching either stand-in.

**I-9-B2.3. An explanation's turn is admitted only under the approval its briefing was prepared under.**
- `bind` records the approval revision.
- `begin_turn`, for a conversation bound as `explain`, requires that revision to be the latest for `claude` and in force. It checks this in the same transaction that admits the turn and draws on the budget.

Test: the approval is withdrawn after binding, inside the call. The turn is refused, no turn row exists, and the explanation is recorded as `did not end`.

**I-9-B2.4. What is kept is masked and bounded as stored.**
- The unchecked text is cut so that its JSON form fits within 64 KiB less 1 KiB of room. That room is for the note and labels around it.
- A claim identity is masked like any other text.
- The turn's `why`, and a lost call's exception text, are masked and bounded.
- The whole result is redacted once more as it is stored.

Tests: a 64 KiB reply of quotation marks, whose stored answer serialises within the bound; a known value written as a valid UUID; and a `why` holding a known value.

**I-9-B2.5. An explanation is on record before its call.**
- `ask` inserts the row as `asked` before calling.
- On return, it settles the same row. On an exception, it settles the row as `did not end`, with the masked reason, and re-raises.
- A row left `asked` by a caller that died is shown with its turn's state.

Test: a call that begins its turn and then raises. During the call, `history` shows the row as `asked`, with its turn `intended`. After it, the row is `did not end`.

**I-9-B2.6. A reply without a verdict of the challenged claim settles nothing.**
- In `settle`, where the attempt carries a challenge and the challenged claim has no taken verdict, the round is not settled. The attempt stays owed, and its receipt says why.
- `reviews.again(retry=True)` accepts that attempt although its call applied.
- The attempts limit still bounds it.

Test: the same test as B2.2. A reply with no verdicts leaves the investigation bound, and the next `relay challenge investigate` answers it.

**I-9-B2.7. Settlement compares the revision shown.** An item closes only if the reviewer was shown its latest revision, by the revision its manifest records. For a manifest that records no revision, the digest must belong to exactly one revision. Test: `test_a_late_verdict_settles_only_the_revision_its_reviewer_was_shown`. Revision 1 is shown and its reply is stored unapplied. Revisions 2 and 3 are then recorded, 3 repeating 1. The reply, applied late, leaves the item `responded`.

**I-9-B2.8. A challenge names a version only where that version was checked to show the claim.** Without `--version`, the accepted version is named only if its content holds the claim. The preview's resolved version goes into the deciding body, and `make` records it without working it out again. Test: in the occurrence test, a claim added to the accepted run after publication is recorded with no version.

**I-9-B2.9. A failed publication's every section renders.** `complete(chosen)` gives content only where it holds a theory. Claims, behaviours, verification and questions show none, the navigation says the publication holds no theory, and a claim page is a 404. Test: in the status test, each section is fetched through HTTP from the failed publication.

**I-9-B2.10. Links keep what the page resolved to.**
- Every link carries the resolved publication's identity and the component, not the incoming selectors.
- The questions page is held to the component, by the scopes `readiness.question_scopes` gives.

Tests: two versions published, with the version-1 claims page linking by version 1's publication; and a unit test of questions in two components.

**I-9-B2.11. Every challenge stays on the published claim page.**
- The theory's content has `challenge_history`: each challenge of the run's lineages, whatever its state. Each entry holds the challenge's identity, revision, the claim it applies to, the occurrence, the Product Owner's words, its resolution and its counterevidence as checked.
- The claim page shows these entries. The Interpreter is not given this history.

Test: an acknowledged challenge is republished, and the claim page shows it, its state and its counterevidence.

**I-9-B2.12. A challenge since a publication says what it would do.**
- Each assessed component now records `rests_on_claims`.
- `challenges.since_publication` lists the challenges made or resolved since a version was built, with the components whose gates rest on each claim. For an open one, it says `verified` would not hold. For an upheld one, it says the claim would earn nothing. For a resolved one, it says a publication would assess again.
- `relay ingest readiness` prints these, and they are in its JSON as `challenges_since`. The dashboard's "since" shows them with the claim.

Test: in the interface test, the challenge is opened and read through `since_publication` and the overview page before republishing.

**I-9-B2.13. Status reads the baseline and what to publish as they stand.**
- The baseline is worked out from the run's settled executions now, as publication reads them.
- `of_this_run` gains `inputs_changed`, which compares the run's input identity now with that of its latest publication. Publication is what comes next where it is true, or where the run never published.
- `relay ingest limit RUN --calls N` is suggested only where the next step makes calls, and names the run.

Tests: the status test runs a command after publication. The baseline grows, `next` is publish, and after publishing `next` is nothing. A unit test covers `next_of`.

**I-9-B2.14. A continued behaviour turn is bound before it is told anything.** `subject_now` binds the intended turn to its version, through the function its first page uses, in the same transaction. It then reports the standing in that version. The host and the briefing context call it in a transaction. Test: a second turn is told the behaviour is unchanged in version 2. Version 3 is then accepted before any page, and the turn still reads version 2.

## What I know is thin

- **Admission is the check point for B2.3.** An approval changed after a turn is admitted does not stop the call already launched.
- **An explanation left `asked` by a caller that died** stays `asked`, shown with its turn's state. Nothing settles it later.
- **An investigation whose round runs out of attempts** with no verdict of the challenged claim stays bound. The retry is refused and says why.
- **B2.12's consequences are stated, not recomputed.** For the dispute gate the statement is exact. For an upheld claim, it says the gates resting on it would earn nothing from it, without assessing again.
- **`status`'s input identity is computed without the baseline questions** that publication derives first. Where publication would make one, status suggests publishing again until it has.
- **B2.14 is tested at the functions the host calls,** not through two launched turns.
- **Carried from round two:** the rename overlay's scope has no test of its own; sensitive names are masked by exact path; no real provider has run any of this.

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for slice I-9 as built), saying for each finding whether a real entry point can reach it.
