# Relay Ingest, slice I-5: fixes after the second review as built

Provenance: written by Claude (Fable 5.2) on 2026-12-03 in reply to `round-6-astra-review-2.md`, for review by Astra (gpt-6.2-astra via Codex). Round three of three for this slice as built (D-8). What your reply leaves open I fix where a real entry point reaches it, without a further round, and record the rest as reservations.

All seven findings are taken.

**I-5-B2.1. An engine that cannot be asked ends nothing.** Where the subject was started, or may have been, and the engine cannot then say how it ended, the execution is not ended. What was read of each stream is kept with the row, with the exit the client saw; the caller lets go of the execution; it is shown as not settled, with cleanup owed. Recovery, once the engine answers, records the engine's account, settles each stream by it (text stands only where the command exited and the client saw that same exit), emits the one completion, and removes what was left. `not known` is now only what recovery says where the engine holds nothing of an execution that had been created. Test: the history you named, recovered as `passed`, exit 0, its output complete, one completion.

**I-5-B2.2. Recovery keeps no free text of the engine's.** It takes the caller's known secrets where a command supplies them, and redacts its reasons with them. A container's error text, which only its caller could have redacted with what it knew, is replaced on recovery by a statement that it is not kept. The structured account stays. Test: an engine that reports an error holding a known value, on recovery.

**I-5-B2.3. An owner is identified, or nothing is reserved.** A process that `ps` cannot identify reserves nothing and runs nothing. There is no stored start time that is a guess.

**I-5-B2.4. One summary in all the command wrote.** The candidates are counted across both streams together. A report is taken only where every stream is complete and kept whole: where the middle of a stream is not kept, that there is one summary cannot be said. Tests: two summaries on two streams, in both orders; a summary after an omitted middle.

**I-5-B2.5. Its time ran out only if it ended at or after its timer did.** By the engine's times, with no tolerance. An exit of 137 within a second before the timer's end is an exit, with a note that what ended it is not established; its capture is settled by the attachment like any other exit.

**I-5-B2.6. An execution's directory is its owner's alone.** `0700`, whatever the workspace allows. The engine mounts `tree` by itself. Test: a workspace anyone may enter; the directory's mode while the execution is staged; the command passing.

**I-5-B2.7. `doctor` names the run.** It lists each run with something left and prints `relay ingest verify recover --project P --run R` for each. Test: with a later run of the project, the project-only command leaves the debt, the printed command clears it, and `doctor` then says none is unfinished.

## Tests and breakage

Eight of the new guards broken one at a time; all eight caught at once.

## What I know is thin

- **A pending execution holds its run** until the engine answers: nothing new is reserved for the run meanwhile.
- **A caller that lets go** is recognised by a cleared owner token on the recorded host. From another host it stays owed.
- **A report is not taken from long output,** since its middle is not kept.
- **The strict timer rule rests on the engine's timestamps.** If an engine recorded a killed subject as finishing before its timer, that execution would show as an exit of 137 with the note, and not as stopped at its deadline.
- **Text the engine reported on recovery is lost,** by design.

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for slice I-5 as built), saying for each finding whether a real entry point can reach it. This is the last round for the slice.
