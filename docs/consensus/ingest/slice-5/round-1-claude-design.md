# Relay Ingest, slice I-5: a safe test baseline (design)

Provenance: written by Claude (Fable 5.2) on 2026-12-03 for review by Astra (gpt-6.2-astra via Codex). Round one of at most three for this design (D-8).

The brief: "Add verification command proposals, permissions, sandbox runner, capture and reproducible evidence. Keep code immutable." Sections 4.5 and 10; AC-04; failure conditions 7 and 8.

This is the first thing in ingest that executes anything of the repository. No model is called in this slice.

## What it gives

1. **Proposals.** A verification command is proposed before anything runs. It is an argv, never a shell line, with a working directory inside the checkout, and where it came from.
   - Relay proposes from the inventory, by rule, with a citation: `pyproject.toml` or `pytest.ini` with a tests directory gives `python -m pytest`; `package.json` with a `test` script gives `npm test`; `go.mod` gives `go test ./...`; `Cargo.toml` gives `cargo test`; a `Makefile` with a `test` target gives `make test`.
   - A person proposes one: `relay ingest verify propose [--in DIR] -- ARGV...`.
   - A proposal says what Relay can tell it needs: nothing, or "its manifest declares dependencies, which this sandbox does not install".
2. **Permission.** Nothing runs without the Product Owner's grant, through the deciding path that `relay ingest allow` uses: shown before the passphrase, a receipt, replay by request identity, stale against what was shown.
   - `relay ingest verify allow COMMAND [--timeout S] [--days N]` grants one proposed command of one run: its argv, its directory, the runner image by digest, the limits. It expires.
   - A grant is a revision. `relay ingest verify disallow COMMAND` ends it.
   - There is no grant of network, in this slice, in any form.
3. **The runner.** `relay ingest verify run COMMAND` executes a granted command with the existing `ContainerIsolation` (`relay.testing.oracle`): the installation's image pinned by digest, no network, read-only root, no capabilities, no new privileges, a non-root user, bounded memory, processes and CPU, a `noexec` tmpfs at `/tmp`, none of the host's environment, credentials, SSH agent or Docker configuration.
   - **What it runs against is the run's pinned commit, exported.** Relay writes the commit's tree from the repository's object store into a disposable directory of its own, by the trusted Git that I-1 uses, and mounts that read-only. Never the working tree. A run made with `--include-dirty` verifies its commit, and says the uncommitted content was not run.
   - **Code is immutable twice over:** the mount is read-only, and it is not the checkout.
   - The export is removed however the run ends. A container left behind is removed, or the failure to remove it reaches the operator (`CleanupFailed`).
   - Submodules and Git LFS content are not exported; the execution says so.
4. **Capture.** One row an execution: the command and grant, the run and its commit, the image as the engine resolved it and the digest of the sandbox's settings (the oracle's runtime identity), when, how long, the exit code or why there is none, both streams redacted where they are collected (`redact_text`, the installation's known secrets, the sensitive rules) and bounded, with the digest and size of what was captured before redaction.
5. **What an execution is called.** Decided by rule, from what the engine and the oracle say first and the output second:
   - `not_executed`: the engine did not run it, or the two captures disagree.
   - `timed_out`; `out_of_memory`.
   - `could_not_start`: exit 126 or 127, or the program is not in the image.
   - `environment`: it ran and failed for the sandbox: a write refused by the read-only filesystem, a name that could not be resolved or a network that is unreachable, a module or package that is not installed. Matched from a short list of messages, each named in the record.
   - `passed`: exit 0.
   - `tests_failed`: non-zero, and a recognised runner's own summary reports failed tests. For pytest in this slice: its final line, with counts of passed, failed, errors and skipped.
   - `failed`: non-zero and none of the above. It is not called a product defect.
   - Counts are recorded only where the runner's summary was recognised; otherwise "not parsed".
6. **AC-04.** A command that needs the network runs without it, ends as `environment` with the message that showed it, and the limitation is in the record and in every view of it.
7. **Reproducible.** `relay ingest verify run COMMAND` again makes a second execution under the same grant. Executions of one command at one commit under one runtime identity are comparable; where their outcomes differ the command is shown as **inconsistent across executions**. Relay does not call a test flaky from one run.
8. **Views.** `relay ingest verify` lists proposals, grants and executions; `relay ingest verify show EXECUTION` prints the record with its redacted output; `--json` on each. `relay ingest status` counts them.

## What it does not give

- **`observed` stays false on every behaviour.** An execution is a record that a command exited as it did, in that image, at that commit. Relating a passing test to a part of a behaviour needs per-test results and a rule for which claim a test bears on; I propose that for slice I-7, where readiness is defined, and say so wherever an execution is shown beside a behaviour: nowhere, in this slice.
- **No dependency installation.** The image is the installation's runner image. A project whose tests need packages the image lacks ends as `environment`. That is the common case and the honest one.
- **No network, no services, no databases.**
- **No model proposes commands.** The brief's Verification Planner is not built; detection is by rule.
- **No characterisation tests.**
- **`--verify safe` on `relay ingest PATH`** stays refused: verification is its own commands, after a run exists.

## Why the sandbox is enough to run untrusted code, and where it is not

- The container has no network, no host mount but the export, no credentials, and cannot write outside `/tmp`.
- It shares the host's kernel. A kernel or engine escape is outside what this slice defends against, and the grant's preview says: "this runs the project's own code in a container on this machine".
- The export is made by Relay from Git objects, with no checkout filters, hooks or attributes run.
- Output is untrusted text: redacted, bounded, never interpreted beyond the listed patterns, never shown to a model in this slice.

## Steps

1. Proposals: detection by rule, a person's proposal, the store, `verify` listing.
2. Grants through the deciding path.
3. The export and the runner; capture; classification.
4. Views, `status`, `USAGE.md`; AC-04 and failure conditions 7 and 8 as tests, with the local engine.

## What I know is thin

- **Detection is five rules.** Anything else needs a person's proposal.
- **`environment` is by message.** A product that prints "Read-only file system" for its own reasons is misclassified, in the direction of blaming the sandbox.
- **Most real suites will end as `environment`** for want of dependencies. The slice then proves the boundary and the record, and little about the project.
- **Tests need the local Docker engine.** In CI they run where the engine is; where it is not they are skipped and say so.
- **One image.** No per-language images.

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for the slice I-5 design).
