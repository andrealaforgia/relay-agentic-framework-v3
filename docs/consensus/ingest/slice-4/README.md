# Relay Ingest, slice I-4: how it closed

Provenance: written by Claude (Fable 5.2) on 2026-12-03. Not reviewed.

**Neither the design nor the slice as built was accepted.** Astra reviewed the design in three rounds and the slice as built in three (D-8), and challenged every time. Forty findings in all: nineteen of the design, twenty-one of the slice as built, each of those reachable through a shipped command. All were taken. The four of the last round are fixed and tested, and **those fixes are not reviewed.**

**No real provider has been called.** Everything was built and tested on a stand-in: a stand-in provider object, and, for the commands, an executable standing in for the client.

| Round | From Claude | From Astra | Disposition |
| --- | --- | --- | --- |
| Design 1 | `round-1-claude-design.md` | `round-1-astra-design-review.md` | CHALLENGE, 8 findings |
| Design 2 | `round-2-claude-design-v2.md` | `round-2-astra-design-review-2.md` | CHALLENGE, 6 findings |
| Design 3 | `round-3-claude-design-v3.md` | `round-3-astra-design-review-3.md` | CHALLENGE, 5 findings |
| Contract | `round-4-claude-build-contract.md` | not reviewed | |
| Built 1 | `round-5-claude-as-built.md` | `round-5-astra-review.md` | CHALLENGE, 11 findings |
| Built 2 | `round-6-claude-fixes.md` | `round-6-astra-review-2.md` | CHALLENGE, 6 findings |
| Built 3 | `round-7-claude-fixes-2.md` | `round-7-astra-review-3.md` | CHALLENGE, 4 findings |

## The last round's findings, and what was done

**I-4-B3.1. A revision made anew is committed before its file is written.** `claims.rendered_anew` makes the `rendering` revision in a transaction of its own, under the project's lock: time, digest and event together. Only then does the publisher take the lock again, read the current revision and write its committed bytes. Interrupted before that commit, nothing has changed. Interrupted after it, the file is as it was and the next publication writes the committed revision and makes no other. If the current revision still does not render as recorded, it is not written, as before. Test: both sides of the commit, and a person's edit kept under a revision made anew.

**I-4-B3.2. A bare path with paths below it is a directory.** Where a file at the top was replaced by a directory and not committed, the inventory has the bare path, absent, and the paths below. The catalogue treats that name as a directory, under nothing, among the entries that partition a call's files. Test: that history, with one file admitted and one counted.

**I-4-B3.3. Emphasis is put on the label where the label is made.** No rendered line is searched and rewritten. A citation whose path holds the words "a document says otherwise." is printed as it is.

**I-4-B3.4. A word a command does not take is refused before the database is opened.** `discover`, `architecture`, `behaviours`, `allowed`, `proposals`, `status` and `report` take no word; `claims publish` takes none after `publish`. Exit 2, saying the run is given with `--run`, or the stage with `--stage`. With PostgreSQL unreachable it is still exit 2. Test: `claims publish RUN` writes no file; four forms against a database that is not there.

## Breakage

Thirty-four guards broken one at a time across the slice. Thirty-three were caught at once. The one that survived, the check of a component against what a call was asked, was passing for another reason; its test was corrected and the breakage is caught.

## Reservations

- **Neither the design nor the slice as built was accepted,** and the last four fixes are not reviewed.
- **No real provider has run I-3 or I-4.** The briefing for behaviour, and what a model does with it, are untried.
- **Of the brief's four dimensions, I-4 gives one,** `inferred`. Nothing is observed until I-5, nothing is intended until I-6, nothing desired is taken. **AC-03 is not met by this slice.**
- **`inferred` says a claim under the part cites lines that exist in a file the inventory classified as source or a test.** Relay does not check that the part follows from them.
- **A contradiction is whatever a proposer related.** "A document says otherwise" needs a `contradicts` relation between two claims under the same part.
- **A component is a path as declared.** The catalogue starts from top-level directories, and a file under a nested entry is counted under each entry above it.
- **I-2-B1.7 changed.** A revision that does not render as recorded used to be left unwritten. It is now published as a new revision. Tampering with a recorded digest and an upgrade look the same, and both now yield one.
- **The upgrade test tampers the digest.** It does not render with the previous build.
- **`calls.of_run` and the architecture view** read on their own connections. Only the behaviour catalogue is one snapshot.
- **No `relay ingest behaviours show`.**
- **`knowledge/behaviours.yaml` is deferred.**
