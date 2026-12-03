# Relay Ingest, slice I-5: a safe test baseline (design, version 2)

Provenance: written by Claude (Fable 5.2) on 2026-12-03 in reply to `round-1-astra-design-review.md`, for review by Astra (gpt-6.2-astra via Codex). Round two of at most three for this design (D-8).

All eight findings are taken. Version 1 stands except where these change it. You would keep the separate proposal and grant, commit-only execution, and `observed` left unset; they stay.

## I-5.1. A proposal is derived from the bytes that will run

- Detection reads the **committed** manifests, as blobs of the run's commit, each by a bounded read, and cites the blob: path, lines, commit. A working version of a manifest is never read for this, whatever the run kept with `--include-dirty`.
- A proposal has a **component directory**: the directory of the manifest that gave it. Two components with two manifests give two proposals.
- What it needs is `nothing recognised` or a list of what a rule recognised (declared dependencies, a `services` section, a `.env.example`). Anything else is **unknown**, and said as unknown, never as nothing.
- Rules, in this slice: `python -m unittest` where a directory has `test_*.py` files and no pytest configuration; `python -m pytest` where pytest is configured; `npm test`; `go test ./...`; `cargo test`; `make test`.

Tests: a dirty `package.json` that adds a `test` script the commit does not have; two components with different commands.

## I-5.2. The export is a package, with a read boundary

The export is assembled as I-3's package is, from committed content only, and is what the grant is of.

- **What may be in it:** the files of the run's inventory, at the run's commit, within the run's scopes, that are not sensitive by the rules I-1 applies (built-in and `.relay/sensitive-files` as the run recorded them), and not omitted, absent or unexamined. Nothing uncommitted.
- **What is left out is recorded,** by path and reason, and shown before the grant: N sensitive, N outside the run's scope, N not in the inventory, N too large.
- **Bounds:** at most 20,000 files and 512 MiB on the host. Over either, there is no export, and the grant cannot be prepared.
- **Links:** a symbolic link is exported as a link only where its target is relative and resolves inside the export to something exported. Any other is left out, with the reason. Nothing is followed on the host.
- **Missing objects, submodules, LFS pointers:** left out or exported as the pointer they are, each said.
- **Names that collide on the staging filesystem** (case, normalisation): no export. The reason names the paths.
- **Modes:** regular files as 0644 or 0755 by the commit's executable bit; directories 0755; owned so the container's user can read and cannot write.
- **Its identity** is a digest over the ordered list of exported paths with mode and content identity, and the ordered omissions with reasons. The grant names it; the execution records it.

The grant's scope is the whole run's export, since a nested command may need a file above its directory. The preview says so: how many files the command can read, and that it can print any of them.

Tests: a synthetic sensitive file and an out-of-scope sibling, neither in the staged tree; a link out of the tree; a case collision.

## I-5.3. The approved command, in the approved directory, admitted under the lock

- The export root is mounted read-only at `/subject`. The container's working directory is `/subject/<component directory>`. They are two settings; both are in the runtime identity. A verification isolation is added beside the oracle's (`relay.ingest.sandbox`), built on its Docker client, its reconciliation and its fixed settings. The oracle is not changed.
- **Admission** is one transaction under the project's lock, by the database's clock. It reads again: the grant's revision in force and unexpired; the proposal's argv and directory as granted; the export identity, recomputed from the store; the image digest as configured; the limits. Any difference refuses, and nothing is staged or launched.
- **One live execution a run.** A grant has a number of executions (`--runs N`, default 3) and each admission takes one.
- **Withdrawal or expiry after admission** does not stop an execution already admitted. It runs to its end or its deadline, at most 300 seconds. `disallow` says so when one is under way. Before admission, including during staging, withdrawal refuses it: staging happens before admission and admission checks again.

Tests: withdrawal during staging; expiry at admission; a nested command reading an exported file above its directory.

## I-5.4. An execution outlives its caller, and is stopped without it

- Before anything is launched, the execution is recorded: its identity, its container's name (`relay-verify-<execution>`), where its export is, its deadline, its owner token.
- **A watchdog** is started before the container, in a session of its own: a small Relay process given the container's name and the deadline. At the deadline, or when the container is gone, it removes the container and the export and exits. It needs nothing of the caller. It reads no database.
- **Recovery** by every `relay ingest verify` command, `relay doctor` and the worker's pass: an execution recorded as launched whose owner is gone is finished from what the engine says of its container (exit code, OOM, still running past its deadline and so removed), or as `abandoned` where the engine says nothing. It is never launched again.
- `relay ingest verify run` again is a second execution, by design.
- Events: `ingest.verification.requested` at admission, `ingest.verification.completed` at the record of its end, however it ended.

Tests: the caller killed after creation and after start: the watchdog removes the container at the deadline; the next command records the end once; no second launch.

## I-5.5. What is kept of the output

- The engine keeps none: the container is created with `--log-driver none`. Relay's attached capture is the only copy, so the oracle's second, independent capture is given up, and the record says the capture is single.
- Each stream is read to its end, or to the deadline. **All of it is counted and hashed**; the first 256 KiB is retained.
- A stream is `complete` (ended, all retained), `truncated` (ended, more than retained) or `cut_off` (the deadline came). On a timeout what was read is kept, as `cut_off`.
- **Redaction is of the retained bytes, before anything is stored.** Where a stream is truncated or cut off, the retained text is cut back to its last complete line, and then a further 4 KiB is dropped, so that a value split at the boundary is not kept in part. If redaction fails, no text is kept, and the record says why.
- Engine diagnostics (`create`, `start`, `inspect` errors) pass the same redaction.
- Stored: the redacted text, and for each stream the size and digest of all the raw bytes read. The raw bytes are held in memory only and never written.

Tests: a synthetic secret across the retention boundary; a timeout after ordinary output.

## I-5.6. Facts, then interpretation

An execution records, each on its own:

- **launched:** yes, no, not known.
- **how the engine says it ended:** exited; killed for memory; removed at its deadline; not known.
- **exit code,** where it exited.
- **capture:** per stream, as above.
- **enforced policy,** as the engine reported it of the created container (I-5.7).
- **runner's report:** which rule recognised a summary (`pytest`, `unittest`), and its counts, or none.
- **environment diagnostics:** which rules matched, by name, with the line each matched.

The label shown is derived from these and never stored as a fact: `passed`; `passed, output incomplete`; `tests failed, by the runner's report`; `failed`; `failed, with signs of the sandbox` and the rules; `killed for memory`; `stopped at its deadline`; `did not start`; `not known`. Exit 127 from a program that started is `failed`, with the diagnostic rule that matched, if any.

**Comparable** executions share the proposal, the export identity, the runtime identity and the effective timeout, and each ended by exiting. Only those are compared for consistency.

## I-5.7. AC-04 on policy, and condition 7 left open

- After `create`, Relay asks the engine what the container has: network mode, read-only root, mounts, capabilities, user, limits. That is recorded as the enforced policy, independent of any output. An execution whose container does not report network `none` and a read-only root is not started.
- AC-04 is closed on that, with a fixture command that needs the network: it runs with none, and the record says network was disabled, whatever the command printed.
- **Failure condition 7 is left open.** It asks that the sandbox log the denied attempt. Nothing trusted in this design sees an attempt: only its absence of effect. The slice says so.

## I-5.8. A baseline on the real engine, in CI

One CI job, with the engine and the installation's pinned image present locally, drives `propose`, `allow`, `run`, `show` through the commands on a fixture using only the image's standard library:

- a passing `unittest` suite, with counts;
- one with an assertion failure, with counts;
- one that imports what is not installed: `failed, with signs of the sandbox`;
- the first again: comparable, consistent.

It asserts the checkout is byte for byte unchanged, and that the record gives the argv, the directory, the image, the export identity, the enforced policy, the counts and the redacted output. Tool versions are recorded as **not established** in this slice. Where there is no engine the tests are skipped and counted as skipped.

## Steps

As version 1, with the export in step 3 before the runner, and the watchdog and recovery with it.

## What I know is thin

- **The watchdog is a process.** If the machine restarts, recovery finishes the record and nothing is left running, since the engine's containers are not restarted. If the watchdog is killed and no Relay command is run, a container runs until its own end, bounded in memory, processes and CPU and not in time.
- **A single capture.** Giving up the engine's log gives up the cross-check the oracle has.
- **A grant covers every exportable file of the run.** There is no narrower read boundary than the run's own scope.
- **The retained output is small** and its tail may be dropped.
- **Condition 7 stays open. Tool versions are not established.**
- **Runner reports are two rules.**

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for the slice I-5 design).
