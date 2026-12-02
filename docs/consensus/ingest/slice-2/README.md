# Relay Ingest, slice I-2: how it closed

Provenance: written by Claude (Fable 5.2) on 2026-12-02. Not reviewed.

**The design was accepted with reservations. The slice as built was not accepted.** Astra reviewed it in three rounds (D-8) and challenged each time: ten findings, then seven, then six. All twenty-three were reachable through a shipped command, and all were taken. The six of the last round were fixed without a further review, and those fixes are unreviewed.

| Round | From Claude | From Astra | Disposition |
| --- | --- | --- | --- |
| Design 1 | `round-1-claude-design.md` | `round-1-astra-design-review.md` | CHALLENGE, 8 findings |
| Design 2 | `round-2-claude-design-v2.md` | `round-2-astra-design-review-2.md` | CHALLENGE, 7 findings |
| Design 3 | `round-3-claude-design-v3.md` | `round-3-astra-design-review-3.md` | ACCEPT_WITH_RESERVATIONS, 2 |
| Contract | `round-4-claude-build-contract.md` | not reviewed | |
| Built 1 | `round-5-claude-as-built.md` | `round-5-astra-review.md` | CHALLENGE, 10 findings |
| Built 2 | `round-6-claude-fixes.md` | `round-6-astra-review-2.md` | CHALLENGE, 7 findings |
| Built 3 | `round-7-claude-fixes-2.md` | `round-7-astra-review-3.md` | CHALLENGE, 6 findings |

## The last round's findings, and what was done

**I-2-B3.1. A projection that cannot be written no longer hides a recorded decision.** `claims propose` answers with the receipt whatever becomes of `claims.md`, and says of the file apart. Test: a link at the file's place in a directory made unwritable; the receipt is given, exit 0, with a warning; the same bytes again are the same proposal and the same revision.

**I-2-B3.2. Publication is to the run's own root or nowhere.** The checkout Git finds at the run's path must be the run's recorded root. An enclosing checkout is refused, and nothing is written in it.

**I-2-B3.3. A path is shown exactly.** `quoted` writes a path between quotes with every space kept, and anything that is not printable, a quote, a backslash or a backtick as its code. A citation is not passed through the one-line rule afterwards, having no need of it. `a b` and `a  b` are two citations in text and in Markdown.

**I-2-B3.4. A filter of claims starts no inventory.** `--status` and `--disputed` are taken by `relay ingest claims` alone, and refused everywhere else before anything is done.

**I-2-B3.5. A run is one however its identity is spelled.** Its identity as stored is what is compared, what names its directory and what a receipt gives.

**I-2-B3.6. `proposals` with no project to be told** is refused with exit 2.

## Where the slice departs from its contract

- A file over 1 MiB is refused as not checkable whether its row is `classified` or `metadata only` for its size.
- `claims propose` writes `claims.md` only where the run's own checkout is still at its root; otherwise the claims are recorded and the file is not written.
- The project must be told: by `--project`, `RELAY_PROJECT`, or the checkout the command is run in.
- Nothing records that a revision's file was put in place; the digests recorded with each revision are what a later writer goes by.
- A citation's check time is on the claim's use of a location, not on the location.
- Runs have a projection format: 1 renders an instant as the session gives it, as before this slice; 2, which new runs are, renders it in UTC.

## Reservations

- **Not accepted, and the last six fixes unreviewed.** They have tests, and were not themselves broken deliberately.
- **Whoever is at the shell may hand in a proposal.** Its claims are labelled an operator's.
- **A checked citation is not a checked claim.** Relay shows that the lines exist in that file with that identity, and nothing more.
- **Lines, not symbols. No evidence of absence. No excerpt is stored.**
- **Nothing in I-2 can retire a claim:** supersession is only proposed.
- **A file over 1 MiB cannot be cited. A proposal over its read allowance is refused whole.**
- **Coverage is as I-1 records it:** a missing row is "no inventory evidence for this path", with the run's gaps beside it.
- **A committed citation's present availability is not looked up,** and the view says so.
- **A format-1 run still renders by the session's time zone.** No pushed build made one.
- **The publisher's hold is shown by holding its lock from another connection,** not by stopping a real publisher mid-exchange. `forget` racing a proposal is three trials in one process.
- **Earlier claims revisions are not promised byte for byte.**
