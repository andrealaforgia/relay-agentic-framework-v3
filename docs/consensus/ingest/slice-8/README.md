# Relay Ingest, slice I-8: how it closed

Provenance: written by Claude (Opus 5.5) on 2026-12-07. Not reviewed.

**Neither the design nor the slice as built was accepted.** Astra reviewed the design in three rounds and the slice as built in three (D-8), and challenged every time. Thirty-eight findings were made of the slice as built: thirteen, then thirteen, then twelve. Each was taken as reachable through a shipped command. The twelve of the last round are fixed and tested, and **those fixes are not reviewed.**

**No real provider has been called.** Everything was built and tested on stand-ins.

| Round | From Claude | From Astra | Disposition |
| --- | --- | --- | --- |
| Design 1 | `round-1-claude-design.md` | `round-1-astra-design-review.md` | CHALLENGE |
| Design 2 | `round-2-claude-design-v2.md` | `round-2-astra-design-review-2.md` | CHALLENGE |
| Design 3 | `round-3-claude-design-v3.md` | `round-3-astra-design-review-3.md` | CHALLENGE |
| Contract | `round-4-claude-build-contract.md` | not reviewed | |
| Built 1 | `round-5-claude-as-built.md` | `round-5-astra-as-built-review-1.md` | CHALLENGE, 13 findings |
| Built 2 | `round-6-claude-as-built-2.md` | `round-6-astra-as-built-review-2.md` | CHALLENGE, 13 findings |
| Built 3 | `round-7-claude-as-built-3.md` | `round-7-astra-as-built-review-3.md` | CHALLENGE, 12 findings |

## The last round's findings, and what was done

Each has a test in `tests/integration/test_ingest_refresh.py`, under "What Astra's third review of slice I-8 as built found", or in the test named.

**I-8-B3.1. A call recorded before targets carried keys and origins.** A claim it was given is known by its identity, and its author is found through the claim's own record. One whose author cannot be found is unestablished: nothing that rests on it is given, to a provider, a reviewer or the Interpreter. Test: one older call whose claim is known, one whose claim is not.

**I-8-B3.2. The command that loses a completion reads the plan again.** `_after_stage` says so where another command completed the operation first, so the successor that command planned is walked. Test: two completions of one call; the second says to read the plan again.

**I-8-B3.3. The baseline is selected in one snapshot.** Its inputs and whether it is the accepted version are read in one repeatable-read transaction. Test: another version is accepted between reading the inputs and asking which is accepted; the refresh still records that its baseline was accepted when it was selected.

**I-8-B3.4. Reconciliation is of the displaced run's project.** It names that project when it pins, so a checkout of another is refused before anything is recorded. Test: a second project of the same repository named in the environment; the reconciling run is the first project's.

**I-8-B3.5. A change Git established is one, whatever an inventory listed.** A path the baseline did not list, which Git says was modified or changed type between the two commits, is that, and counts towards a wide change and the components affected. So does a path the new run did not list, where Git says it changed, though what cites it stays of unknown impact. Test: a changed configuration file the baseline left out.

**I-8-B3.6. What neither run could list is unknown, never stale.** A citation already history only because its file was not listed is of unknown impact again where the new run did not list it either. Test: A, then B and C each capped, with unchanged bytes.

**I-8-B3.7. A stale claim earns nothing.** `_earned` gives no citation of a stale claim, so the `discovered` and `verified` gates agree. Test: in `test_a_refresh_carries_what_stands_and_keeps_what_is_stale_as_history`, a claim stale through `depends_on` with its own citation intact.

**I-8-B3.8. The Interpreter is told what is history.** A claim as given says its lifecycle, the state of any doubt and since which snapshot (never its causes, which name paths), each history citation with why and the run and commit it was checked at, and each review standing of an earlier snapshot with which. Test: a stale claim of a published refresh, through the rule.

**I-8-B3.9. A question a revision reopens stays open until it is answered after the revision.** The reopening records the decision in force when it was made; only a later one closes it. Test: in `test_a_revision_reopens_the_parts_question_with_its_decision_kept`, answered in the run, revised, reopened, answered again.

**I-8-B3.10. Two replacements in one reply replace nothing.** Where two claims of one reply address the same claim, or two resolutions are of the same part, the subject is rejected with why, whatever the order; replaying the whole call stays idempotent. Test: two cited claims addressing one stale claim.

**I-8-B3.11. The component `.` is the root's files.** A plan keeps `.` for the root, and gives a call the root's files, never no selector; a command at the root is the root's, and `.` matches no other directory. A call given the root's files may address claims scoped `.`. Test: a root `README.md` changed; the calls are given the root's files.

**I-8-B3.12. A snapshot with no export carries what it knows.** Where the new snapshot can have no export, verification is unavailable there: said in the carry, every proposal kept as history with why, and nothing proposed anew. Claims, citations and impact are carried all the same. Test: the export refused.

## Breakage

When the slice was first built, 25 guards were broken one at a time: 13 were caught at once, 8 survived and 4 missed their anchor. The 8 that survived were closed with tests (see `round-5-claude-as-built.md`). The tested fixes of round two were each broken on purpose, one at a time, and each test caught its own (twelve of twelve). The fixes of round three were broken the same way, fourteen mutations in all: thirteen were caught at once. The one that survived, that a change Git established counts where the new run did not list the path, had no test reaching it; one was added, and it is caught now.

## Where it departs from the build contract

- **Reconciliation reuses nothing.** It reanalyses everything from the version accepted now.
- **A contest is answered with `--intended`,** naming a claim of the chosen resolution.
- **One verification operation per carried proposal;** commands reanalysis detects anew are not planned.
- **The live comparison reads the accepted run's checkout,** not the control plane's mirror; where that checkout lacks the head's objects, impact is unknown.
- **The safety sample counts relations from doubtful claims only,** and `--explore` is in the function, not on the command.

## Reservations

- **Neither the design nor the slice as built was accepted,** and the last twelve fixes are not reviewed.
- **No real provider has run I-3, I-4, I-6, I-7 or this.** What a model does with targets and `addresses` is untried.
- **Concurrency is tested in sequence.** Two resumers, and an acceptance during selection, are reproduced by ordering their steps in one process, not by two processes interleaving.
- **Crash windows are closed by construction:** the run is recorded as a refresh in the transaction that records it (I-8-B2.11). No test injects a fault between two statements.
- **A target too large to give alone is counted and never resolved by reanalysis.** It stays stale or in doubt until a person settles it.
- **Lines are the only grain;** unknown impact persists until a receipt settles it.
- **Every refresh carries the whole baseline.**
- **A root reanalysis with no root files is skipped,** and the stage it was the last of is not ended by that skip.
- **A stale claim earns nothing; a claim of unknown impact still earns what its citations do (D-38).** Doubt without staleness lowers no gate by itself.
- **The Interpreter is not told why a claim is in doubt,** only that it is and since when: the causes name paths.
- **Verification and handoff are never carried across commits (D-37).**
