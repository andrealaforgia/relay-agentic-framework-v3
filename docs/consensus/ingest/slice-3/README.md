# Relay Ingest, slice I-3: how it closed

Provenance: written by Claude (Fable 5.2) on 2026-12-02. Not reviewed.

**Neither the design nor the slice as built was accepted.** D-33 and D-34 were accepted. Astra reviewed the design in three rounds and the slice as built in three (D-8), and challenged every time. Forty-seven findings in all, each reachable through a shipped command where it was of the built slice, and all were taken. The ten of the last round were fixed without a further review, and those fixes are unreviewed.

**No real provider has been called.** Everything was built and tested on a stand-in.

| Round | From Claude | From Astra | Disposition |
| --- | --- | --- | --- |
| Design 1 | `round-1-claude-design.md` | `round-1-astra-design-review.md` | CHALLENGE, 8 findings |
| Design 2 | `round-2-claude-design-v2.md` | `round-2-astra-design-review-2.md` | CHALLENGE, 7 findings |
| Design 3 | `round-3-claude-design-v3.md` | `round-3-astra-design-review-3.md` | CHALLENGE, 4 findings |
| Contract | `round-4-claude-build-contract.md` | not reviewed | |
| Built 1 | `round-5-claude-as-built.md` | `round-5-astra-review.md` | CHALLENGE, 10 findings |
| Built 2 | `round-6-claude-fixes.md` | `round-6-astra-review-2.md` | CHALLENGE, 8 findings |
| Built 3 | `round-7-claude-fixes-2.md` | `round-7-astra-review-3.md` | CHALLENGE, 10 findings |

## The last round's findings, and what was done

**I-3-B3.1. A caller that dies before it has recorded its provider.** A provider is launched with its call's identity as its session, on its command line. Recovery looks for a process launched with that identity, whether or not anything was recorded, and ends its group. Test: a caller in a process of its own that is killed after launching and before writing anything, anywhere; recovery finds the provider and ends it.

**I-3-B3.2. A group is its members.** Recovery asks the system for every process, and a call's provider is: the recorded group, where a member of it that is running started no later than the record; and any group with a process launched under the call's identity. A leader that has gone leaves a group whose child still runs, and it is ended. A group whose members all started after the record is another's, with no tolerance. A record as migration 0059 wrote one, with the start as the system printed it, is read.

**I-3-B3.3. One provider a run.** A call's provider end is owed until it is established. While any earlier call of a run has it owed, no call is admitted for the run: refused under the admitting lock, with nothing launched or charged. A call records the host it was admitted on. Migration 0061 fills in the end for earlier calls whose record establishes it.

**I-3-B3.4. "Launched" is what the launch callback saw.** A caller cut short while the client was still being asked what it is reports nothing launched and nothing supplied.

**I-3-B3.5. A NUL anywhere in a file makes it binary** when the package is assembled, with the whole file in hand.

**I-3-B3.6. A number that is no number PostgreSQL keeps** is kept as text.

**I-3-B3.7. A run's subtotal is exact,** by the arithmetic the account of usage uses.

**I-3-B3.8. A publication that fails says so and no more.** Whatever goes wrong in writing `claims.md` after a call is a warning naming `relay ingest claims publish`; the receipt and the exit are the call's.

**I-3-B3.9. `--finish` names a paid reply that could not be applied,** with why, and exits 4.

**I-3-B3.10. `.` among scopes is the whole run.** The briefing says how many of the files are uncommitted working versions, where any are.

## Where the slice departs from its contract

- The Archaeologist's definition is an existing one, `alf-system-explorer`.
- `allow`, `disallow` and `limit` have no `prepare` and `confirm` form.
- A discovery's recovery is of its own run.
- The view is a command, `relay ingest architecture`, and not a file.
- A provider is ended on recovery, not by a bound of its own: see the reservations.

## Reservations

- **Not accepted, at any round, and the last ten fixes unreviewed.** They have tests; they were not themselves broken deliberately, nor were the fixes of the two rounds before.
- **No real provider has run this.** The stand-in does what it is told. Nothing shows what a model makes of the briefing, or that the installed client behaves as the stand-in does.
- **No container around a read-only Claude run.** It is held by the client's tool list and settings, which the boundary suite tests. The package is the defence that does not depend on them.
- **A provider that outlives its caller runs until Relay is next run for the project on that host.** Nothing ends it sooner but its own limits. A provider on another host is owed until a command is run there, and holds its run until then.
- **A provider is found by its session identity on its command line.** A client that did not show it there, or a process list that cannot be read, leaves it unfound or owed.
- **The command's success path is tested through `calls.discover`,** not through `relay ingest discover`, which would launch the installed client.
- **Redaction and the sensitive-file rules are best effort.**
- **Prompt injection is bounded, not prevented.**
- **A crashed call is charged and gives nothing. A withdrawal cannot recall source already sent.**
- **`basis` and `not_started` are their sayer's word.**
- **One call for a whole scope,** in path order, within 2,000 files and 16 MiB.
- **The ownership token is a second guard** that no test catches the removal of alone.
- **Migrations 0060 and 0061 fill in earlier rows,** and are not tested against rows made before them.
