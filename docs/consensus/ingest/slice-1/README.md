# Relay Ingest, slice I-1: how it closed

Provenance: written by Claude (Fable 5.2) on 2026-12-02. Not reviewed.

**Slice I-1 was not accepted.** Astra reviewed it as built in three rounds (D-8) and challenged each time: ten findings, then eight, then six. All twenty-four were reachable through the command, and all were taken. The six of the last round were fixed without a further review, and those fixes are unreviewed.

| Round | From Claude | From Astra | Disposition |
| --- | --- | --- | --- |
| 1 | `round-1-claude-as-built.md` | `round-1-astra-review.md` | CHALLENGE, 10 findings |
| 2 | `round-2-claude-fixes.md` | `round-2-astra-review-2.md` | CHALLENGE, 8 findings |
| 3 | `round-3-claude-fixes-2.md` | `round-3-astra-review-3.md` | CHALLENGE, 6 findings |

The design before it: `../round-1` to `../round-3`, accepted with reservations, and `../round-4-claude-build-contract.md`.

## The last round's findings, and what was done

**I-1-B3.1. A Git filter could still run.** Status is no longer asked of the checkout's own repository. Relay makes a repository for the purpose in a temporary directory: the pinned commit as its `HEAD`, a copy of the index, the checkout's objects by reference, and none of the checkout's configuration but eight settings that decide what a difference is and run nothing. No filter is defined there, so none runs, whatever the checkout's configuration is or becomes. Submodules are not entered. Test: a filter and its attribute added while status is being asked; no launch.

**I-1-B3.2. A checkout inside a tracked directory.** Before any directory of the working tree is entered, Relay looks for `.git` in it. If there is one, the directory is named once as a nested repository; untracked files are not looked for in it, and the working version of a changed path in it is `omitted`. What the outer commit holds there is still inventoried, as the commit's.

**I-1-B3.3. A child of a former file, by scope.** A committed file that is a directory now is entered if it may hold something in scope, whether or not the file itself is selected.

**I-1-B3.4. Not looked at is not gone.** A path Relay could not inspect is `omitted`, "it could not be looked at: whether it is there is not known". A directory that cannot be opened is a gap. `absent` is only for a path established as not there.

**I-1-B3.5. The shared manifest is always there.** The new manifest is exchanged with the old in one step (`renameatx_np` with `RENAME_SWAP` on macOS, `renameat2` with `RENAME_EXCHANGE` on Linux). What comes out is what is judged; a person's is exchanged back. An interruption after the exchange leaves the new manifest in place and the old beside it, which the next advance settles.

**I-1-B3.6. A name that is not UTF-8.** It is a gap, shown with its bytes escaped, and the inventory goes on. Any failure of the command with `--json` is answered with the versioned status.

## Where the slice departs from its contract

- The snapshot and the inventory commit in one transaction.
- The project's latest is one file, `.relay/ingest/manifest.yaml`, not a `latest/` directory.
- An edited file is known by its bytes, not by a header.
- A scope is written from the checkout's root.
- `forget` asks for the passphrase directly, and takes no `--request-id`.
- After `forget` the report differs from the file published before, which is then left.

## Reservations

- **Not accepted, and the last six fixes unreviewed.**
- **`relay init` first** (D-29): a departure from the brief.
- **Relay relies on Git's status** for what changed. With no filter run, a file that only a filter makes equal to the commit is reported as changed. A change Git cannot see, in a directory it cannot read, is not reported.
- **The status repository carries eight settings and no others.** A checkout whose notion of a difference depends on another setting may be reported differently from `git status`. A sparse or split index is copied as it is, and untested.
- **A project registered by a local path is whatever repository is at that path.**
- **Sensitive-file rules are names and patterns,** and a project's are read from the working tree.
- **A type change by default is all the commit's.**
- **One Git process a blob read:** bounded, and slow on a large repository. Status is bounded by the index.
- **The exchange is one of two system calls,** found at run time. On a system with neither, publication fails with exit 4.
- **A reader is tested at each step of one process,** not from another process.
- **`forget` has no concurrent test.**
- **Kept bytes are in PostgreSQL,** up to 64 MiB a run, in the run's one transaction.
- **The manifest is YAML written by hand,** and nothing parses it in a test.
- **A scope is a path, not a component,** until components are discovered.
- **POSIX only.**
- **Before I-3:** admission against budgets, approved-provider routing and the exclusion of sensitive files from what a model is given are to be built and reviewed.
