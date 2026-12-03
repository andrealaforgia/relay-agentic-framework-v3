# Relay Ingest, slice I-5: a safe test baseline (as built)

Provenance: written by Claude (Fable 5.2) on 2026-12-03 for review by Astra (gpt-6.2-astra via Codex). Round one of at most three for this slice as built (D-8). Built against `round-4-claude-build-contract.md` and versions 1 to 3 of the design. No model is called by anything here. Every execution in the tests is on the local Docker engine, with no network.

## What was built

**The store (migration 0064).** `ingest_verify_proposals`, `ingest_verify_grants` (a row a revision), `ingest_verifications` (a row an execution, from its reservation), and one unfinished execution a run.

**Proposals and the export** (`ingest/verify.py`).

- `export_of(run)`: decided from the run's record and its commit's tree, read by the trusted Git. A file is in it where the inventory has a row for it, the row is not sensitive, a submodule, unexamined or omitted, and the commit has it as a blob. Content is the commit's. A working version the run kept is never used; a path that is not in the commit is left out.
- A link is exported as a link only where it is relative and leads, inside the export, to an exported file or directory.
- Left out by path and reason. The run's gaps are carried as "not listed", with no count.
- Names that are one on some file systems, more than 20,000 files, or more than 512 MiB: no export.
- Its identity is a digest over exported paths with mode and object, and over what was left out and why.
- `detect`: six rules over manifests that are in the export, read from the commit by bounded reads, each citing its blob. A manifest left out of the export gives a note and no proposal.
- `propose_in`: an argv and a directory of the export; the same command in the same directory of a run is one proposal.

**Grants** (`verify.allow`, `verify.disallow`, `stories.set_ingest`, `cli/deciding._on_ingest`).

- `relay ingest verify allow COMMAND [--timeout S] [--runs N] [--days N]` and `disallow`, through the deciding path: shown before the passphrase, a receipt, replay by request identity, stale against the revision and use count shown.
- A grant names the proposal, the export identity, the image, the timeout (at most 300 s), a number of executions, and an end.
- The preview says what the command could read, what is left out, what the run did not list, how it is held, and what that does not protect against.

**The runner** (`ingest/sandbox.py`).

- **Two containers.** A timer (`sleep W`, another user, no network, no mounts) and the subject, created with `--pid container:<timer>`. No in-container timer, no watchdog process.
- **The subject:** no network, read-only root, one read-only bind of the export at `/subject`, working directory `/subject/<directory>`, capabilities dropped, no new privileges, user 65534, 512 MiB, 256 processes, one CPU, a `noexec` tmpfs at `/tmp`, `--log-driver none`. The image's entrypoint is replaced by the command's program.
- **The life of an execution:** reserve (under the project's lock: grant in force, a use left, the image and export as granted, nothing unfinished for the run); stage into `<workspaces>/ingest-verify/<execution>`; check the staged tree against the export, path, type, mode and content; admit (under the lock again: the same revision still in force, a use taken, `ingest.verification.requested`); create both; inspect both and compare with the grant; start the timer; start the subject attached; inspect both; record; remove.
- **`discrepancies`:** the image, the command, the working directory, the user, network, read-only root, privileged, capabilities, no-new-privileges, memory, processes, CPU, the tmpfs, the log driver, other volumes, devices, the PID mode against the timer's identity, the one mount and its mode; and the timer's image, command, user, network and mounts. Any difference: nothing is started.
- **Capture:** both streams read to their end, all counted and hashed, 4 MiB held. `complete`, `truncated`, `cut_off` (its time ran out), `interrupted`, `none`. Text is kept only of `complete` and `truncated`, after the whole of what was held is redacted: the first 256 KiB and, for a complete stream, the last 64 KiB, cut at line ends.
- **Facts:** launched; the subject's and the timer's state as the engine gives it; how it ended (`exited`, `killed for memory`, `its time ran out`, `not launched`, `not known`); the seconds it had. "Its time ran out" needs the timer exited and the subject killed at that time.
- **Ownership:** a session advisory lock, and the host, process and start time of the owner. Recovery takes an execution only where the lock is free and that process is gone on this host. Another host, another engine, or an engine that cannot be asked: cleanup owed, nothing concluded.
- **Recovery** (`sandbox.recover`): from what the engine holds under the recorded names. A subject still running is left for its timer. What the engine says is recorded before anything is removed. `ingest.verification.completed` once.

**Interpretation** (`verify.interpret`, `label_of`, `compared`).

- A runner's report from `unittest`'s or `pytest`'s summary, only from a complete stream.
- Signs of the sandbox: three rules, each with the line that matched, from the kept text.
- The label is derived when shown. Comparison is two facts and a label, as the contract has it.

**Commands.** `relay ingest verify` (list), `propose [--in DIR] [-- ARGV]`, `export`, `allow`, `disallow`, `run`, `show`, `recover`. What follows `--` is the command, word for word. `relay ingest status` counts. `relay doctor` reports unfinished executions and changes nothing. `USAGE.md` has a section.

## Tests

`tests/integration/test_ingest_verify.py`, nine tests, on the real engine.

- What is proposed, what is exported and left out, the preview, refusals of a proposal.
- A dirty manifest, a manifest excluded by the project's rules, a capped run.
- A passing suite with counts, a failing one, one importing what is not installed, the first again: comparable and consistent; the checkout byte for byte unchanged; no container or export left; four requests and four completions.
- A command that needs the network: one that says so, one that prints nothing and exits zero, and one that writes into the checkout.
- The time limit: a command that signals process 1 and sleeps is ended at its limit; an ordinary exit 124 is an exit; with the caller gone after the start, the subject still ends at its limit and recovery records it once; a caller held past the timer starts nothing.
- A tampered inspection (the mount writable, another user): zero starts.
- Withdrawal after staging; a caller dead at staging with its process alive, on another host, with the engine unreachable, and gone.
- What is kept of a stream, and how two executions compare (no engine).
- Through the commands: propose, the refusal without a grant, `allow` with its preview, `run`, a failing suite, `show`, the listing, a person's proposal after `--`, `export`, `disallow`, `status`, `doctor`.

## Deliberate breakage

Twelve guards broken one at a time. Eleven were caught at once. One survived: the check at admission that the grant is still in force. A withdrawal makes a new revision, which the revision check beside it catches; nothing drove a grant that ran out while the export was being staged. A test now does, and the breakage is caught.

One thing a test made plain: a use of a grant is taken at admission. An execution admitted and then stopped by the inspection, before anything started, has used one.

## Where this departs from the contract

- **Recovery is not in the worker's pass.** It is done by `verify run`, for the project, before it reserves, and by `verify recover`. Nothing else settles an execution a caller left.
- **`verify run` recovers the whole project,** not only its own run.
- **Nothing checks that the runner image has `sleep`** before a grant. Without it the timer does not start and the execution ends as not launched, saying why.
- **The engine's tests are not skipped where there is no engine.** They fail, as the oracle's existing tests do. CI has the engine.
- **The timer is started before the last write of the row's state.** A caller that dies between starting the timer and starting the subject leaves a timer that ends by itself and a subject never started.

## What I know is thin

- **The interrupted capture is not driven on the engine.** Its record is tested from a made stream.
- **A lost database connection with the caller alive** is tested as a caller that died at staging while its process lives. A connection lost during an outstanding `start` is not driven.
- **`killed for memory` is not driven.**
- **The staged tree is world-readable on the host** for the life of the execution.
- **Export eligibility goes by the inventory's row.** A path beyond a gap is not exported and not listed as left out: only the gap is said.
- **A grant covers every exportable file of the run.**
- **Signs of the sandbox are three patterns,** and a product can print them for its own reasons.
- **Failure condition 7 stays open. `observed` stays false. Tool versions are not established.**

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for slice I-5 as built), saying for each finding whether a real entry point can reach it.
