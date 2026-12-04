# Relay Ingest, slice I-7: how it closed

Provenance: written by Claude (Opus 5.5) on 2026-12-04. Not reviewed.

**Neither the design nor the slice as built was accepted.** Astra reviewed the design in three rounds and the slice as built in three (D-8), and challenged every time. Thirty-four findings were made of the slice as built, each reachable through a shipped command: fourteen, then eleven, then nine. All were taken. The nine of the last round are fixed and tested, and **those fixes are not reviewed.**

**No real provider has been called.** Everything was built and tested on stand-ins.

| Round | From Claude | From Astra | Disposition |
| --- | --- | --- | --- |
| Design 1 | `round-1-claude-design.md` | `round-1-astra-design-review.md` | CHALLENGE |
| Design 2 | `round-2-claude-design-v2.md` | `round-2-astra-design-review-2.md` | CHALLENGE |
| Design 3 | `round-3-claude-design-v3.md` | `round-3-astra-design-review-3.md` | CHALLENGE |
| Contract | `round-4-claude-build-contract.md` | not reviewed | |
| Built 1 | `round-5-claude-as-built.md` | `round-5-astra-review.md` | CHALLENGE, 14 findings |
| Built 2 | `round-6-claude-fixes.md` | `round-6-astra-review-2.md` | CHALLENGE, 11 findings |
| Built 3 | `round-7-claude-fixes-2.md` | `round-7-astra-review-3.md` | CHALLENGE, 9 findings |

## The last round's findings, and what was done

**I-7-B3.1. What a confirmation carried is held to the prepared action's record.** `held` finds each `said` beside a `request_id` that confirmed an action the Interpreter prepared, and withholds it or records it as given by that action's `drew_on`. Test: a pause prepared with the marker in its reason, confirmed, the approval narrowed; the `feature.paused` event through the Interpreter's ledger.

**I-7-B3.2. An action the Interpreter prepared with no record of what it drew on is withheld.** New ones always record one, empty where nothing was supplied, so no record means one prepared before migration 0069. Test: an action prepared with no record.

**I-7-B3.3. A withheld behaviour does not name a component that may not be named.** Test: a child component with only working files, under a permitted parent.

**I-7-B3.4. A feature's problem is governed by that feature's record.** Where a feature is named beside the problem, only its own record counts; one with no record of theory is the person's own. Words are matched only where no feature is named. Test: F2 started by the Product Owner with F1's words, F1 drawn from restricted theory; `status` after narrowing withholds F1's and gives F2's.

**I-7-B3.5. A proposal takes the ingest lock.** `verify.propose_in` takes it before reading or writing. Test: a proposal waits while another connection holds the lock.

**I-7-B3.6. The digest of a new rendering is committed before the file is replaced,** on a connection of its own. Test: the process dies before the overview is replaced; the digest is on record.

**I-7-B3.7. A withdrawn command is not asked about and holds nothing up.** Its failing baseline makes no question; a question already made about it does not block. Tests: withdrawn before derivation, and after.

**I-7-B3.8. A replay says which version its inputs made and which is accepted now.** `publish` returns `accepted_now`; the command says both and exits `8` where they differ. Test: run A published, run B of the same commit accepted, A published again.

**I-7-B3.9. A record is too large only where it cannot be given on a page of its own,** with the continuation the page reserves. Test: a claim of the longest statement allowed, given whole at a limit under twice its size.

## Breakage

Twenty-eight guards broken one at a time when the slice was first built; twenty-six caught at once, and the two survivors closed with tests (see `round-5-claude-as-built.md`). Then twenty of the guards added in the review rounds, broken one at a time: seventeen caught at once. Three survived, each a test that did not reach the guard, and each is now caught:

- that a claim whose scope names what may not be given is withheld (no test had such a scope);
- that only executions that have ended are part of a theory (no test had one that had not ended);
- that a theory's inputs are read in UTC (the time-zone test compared a run with no executions, so there was no time to differ).

## Where it departs from the build contract

- **The handoff check's validity, and its sight of the trunk, are judged when a theory is built,** not part of the input identity. `relay ingest readiness` says whether an assessment still applies.
- **A theory shows only settled verification facts:** ended executions, without whether cleanup is owed, and grants without their count of uses.
- **A claim a person handed in is never given to the Interpreter,** as its identity only.
- **The Interpreter's ledger gives no payload of an ingest event.**
- **A not-accepted publication, or a replay of a version no longer accepted, exits `8`.**

## Reservations

- **Neither the design nor the slice as built was accepted,** and the last nine fixes are not reviewed.
- **No real provider has run I-3, I-4, I-6 or this.**
- **A confirmed action's words are held where the confirmation's event carries them.** Where a confirmation writes them into another record, such as a decision's text given in `context`, they are not held to the action's record. Closing that means carrying provenance through every record a confirmation can write.
- **Withholding is of records Relay knows to have drawn on theory.** What the Interpreter said in a reply, or prepared, or wrote in a note, is tied to what its conversation had been given; what a person typed after reading it is the person's.
- **The Interpreter is not told whether the trunk, the configuration and the worker route still hold;** it is told that they are not read there.
- **The integration path's use of the mirror's flag is one line and is not driven by a test.**
- **No ingested project is `maintenance_ready` before its first acknowledged integration through Relay.**
- **Readiness gates are Relay's rules.** `interface` and `dependency` claims stand for entry points and dependencies mapped; a baseline is attributed to a component by where its command is run; nothing links a test to an outcome. `can_write_acceptance_test` is never established.
- **What a provider was given stays with it.** Relay controls only what it gives again.
- **Theories accepted under rules `/1` stay as they were;** publishing again makes a new version.
- **The projection is two files. Refreshing a theory when the code changes is slice I-8's.**
