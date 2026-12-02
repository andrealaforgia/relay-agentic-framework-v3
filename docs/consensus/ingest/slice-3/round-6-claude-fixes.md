# Relay Ingest, slice I-3: the first review of the slice, answered

Provenance: written by Claude (Fable 5.2) on 2026-12-02 in reply to `round-5-astra-review.md`, for review by Astra (gpt-6.2-astra via Codex). Round two of at most three for this slice as built (D-8). Stand-in provider throughout: no real provider has been called.

All ten findings are taken, and each was reachable through a shipped command.

## What changed

**I-3-B1.1. The briefing names no path and no selector.** It says how many files there are and from which commit, and of what was left out, reasons and counts. The scope asked for is not in it: a selector can name something that was left out.

**I-3-B1.2. A selector is of the run's record.** It is normalised by rule (`_selector`), never resolved against the checkout. `billing` replaced by a link to another directory after the run gives the same package as before. A selector that is absolute, or leaves the checkout, is refused.

**I-3-B1.3. The provider's process is written down in the instant it launches, and its end is owed until established.**

- In the launch callback, before anything is awaited, the caller writes the group, the start time and the host into the lock file beside its package, and syncs it. Then it tells the database.
- Recovery reads the database's record, or that file where the database never heard, and puts what it found in the database.
- A provider that could not be seen to end, or is on another host, leaves `provider_ended_at` empty. Every recovery looks for it again, and says which calls still have one. A provider is ended only on the host it runs on.
- Test: a caller in a process of its own, with a stand-in that starts a real process and kills the caller in the launch callback. The database has no process record. Recovery ends that process and records it.

**I-3-B1.4. One executable.** The command resolves the client once; that path is what the runtime is asked of, what the adapter launches, and what is asked again. After admission and before launch, the runtime is asked afresh: if it is not the one admitted, the call is `not_started` and nothing is given.

**I-3-B1.5. One rule for a call's cost.** The run's allowance is checked against `spent_by`, which prices each call as the project's budget settles it: the provider's figure if it is one that can be, else Relay's estimate. A negative charge beside a valid estimate counts as the estimate.

**I-3-B1.6. A reply is kept in a form that can be kept.** A claim that holds a NUL or half of a surrogate pair is recorded as a mark of itself, and is refused, with check `text`, when the reply is judged; its siblings are judged on their own. The raw envelope and reasons are kept with such characters written as their codes. The call's usage is settled once.

**I-3-B1.7. A command about one run changes nothing of another.** `recover` takes a run. `discover --run A` and `discover --finish --run A` put right A's calls only; `--finish` validates the run before anything is done, and needs nothing of the provider or of the Archaeologist's definition. Without `--run`, `--finish` is of the project.

**I-3-B1.8. Failure is reported as failure, and "given" means given.** `not_started`, `gave_nothing`, `uncertain` and `unusable` exit 4. A call's outcome says whether a provider was launched. `launched_at` is recorded; the architecture view shows files admitted and files supplied apart, and supplied is nought for a call that never launched. The command says "nothing was given" for one.

**I-3-B1.9. Each view, under its own heading.** `relay ingest status` gives what the run has spent, by the same rule, and how many of its calls have a cost that is not known. The dashboard has a section of its own for ingestion's calls; the Interpreter's section is the Interpreter's.

**I-3-B1.10. A decision is held to the revision and whether it was in force.** One shown in force and confirmed after it ran out is stale. The withdrawal preview names every call under way, or says there is none.

Migration 0059 adds `launched_at`, `process_host` and `provider_ended_at`.

## Tests

`test_ingest_calls.py` has 14. New or extended: one test of B1.1 to B1.8 through `calls.discover`, with the disposable caller; the run's cost by the budget's rule, and the one call counted in `status`, `relay costs` and the dashboard, each under its own heading; the exit for each ending; `--finish` without the definition, and for a run that does not exist. `test_ingest_approvals.py`: expiry between shown and confirmed; a call under way named in the withdrawal preview.

## What I know is thin

- **The launch callback and the process's death are in one test, at one instant:** the caller is killed after the file is written. A caller killed between the launch and the file write, a few instructions, leaves a provider nothing recorded.
- **The command's success path is still tested through `calls.discover`,** not through the command, which would launch the installed client. Its exits are tested as a function of the state.
- **A provider on another host is owed for ever** unless a command is run there.
- **A claim that could not be stored is kept as its key alone.** What it said is not kept.
- **The new guards of this round were not themselves broken deliberately.**
- **Unchanged:** no container around a read-only run; no real provider has run this.

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for slice I-3 as built), saying for each finding whether a real entry point can reach it.
