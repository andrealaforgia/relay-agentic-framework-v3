# Relay Ingest: the build contract for the programme and slice I-1

Provenance: written by Claude (Fable 5.2) on 2026-12-02. Not sent for review: the design had its three rounds (D-8) and was accepted with reservations. This settles the five reservations of `round-3-astra-design-review-3.md`. It is what slice I-1 is built and reviewed against, with versions 1 to 3 of the design where it does not replace them.

Astra's dispositions: CHALLENGE (8 findings), CHALLENGE (7), ACCEPT_WITH_RESERVATIONS (5). All were taken. Astra accepts D-29 to D-32 and the design of I-1.

## Settled

**I-3.1. The pin is one observation, and is committed when it is durable.**

- Relay resolves `HEAD` to a commit and its branch; asks Git for the working tree's status; then resolves `HEAD` again. If the commit or the branch differs, the status is not of that commit: Relay starts the pin again, at most three times, and then reports a source conflict, exit 7.
- With `--include-dirty`, the selected dirty bytes are kept, and the omissions recorded, before the pin is committed. `snapshot_pinned` is one transaction that has all of it.
- After the pin commits, a moving `HEAD` is harmless: the run reads the commit's objects and its own kept bytes.

Tests: `HEAD` moved during pinning; and, after the pin, the run finishing at the pinned commit.

**I-3.2. The limit is on what Relay asks for, not on what it keeps of the answer.**

- The commit's tree is listed one directory at a time, in path order, from Git's objects. Listing stops when the file limit is reached: directories not yet listed are `unexamined`, each as a whole, with its count not known.
- Untracked files are asked for one directory at a time, not recursively, in the same order and under the same limit. A directory Relay did not ask about is `unexamined` for untracked files, and says so.
- Changed tracked entries come from Git's status of tracked files, which is bounded by the index and not by the working tree. Relay sorts them by path: Git's own order is not relied on.
- `--dry-run` is under the same limits.

Test: a wide directory with a small limit, in a real run and a dry run, observing how many directories were asked about as well as how many rows were made.

**I-3.3. `latest` is one generation, changed under one lock.**

- A run's own files, under `runs/<run>/`, are the unit that is published. They are complete before `latest` is touched.
- `latest/` is a directory made whole beside itself and put in place by one rename, under the project's ingest lock in PostgreSQL, which also records which run it is of. Runs are ordered by their durable sequence.
- If a file in `latest/` is not as Relay left it, `latest/` is not replaced: the edit is preserved, and the record still names the previous run. The run's own files are unaffected.
- Recovery after `ingest.completed` and before `latest` advances puts `latest` in place and emits nothing more.

Tests: two publishers overlapping; a crash after completion and before `latest`.

**I-3.4. `forget` is of one run.**

- Kept bytes are stored once by their hash, and a run holds references to them. `forget RUN_ID` removes that run's references in one transaction and records the decision on the run. Bytes with no reference left are deleted.
- A resume, retried or concurrent, reads the run's record first: a forgotten run cannot use kept bytes again.
- A forgotten run's report still regenerates from its inventory rows, and says which rows' content can no longer be reproduced.

Test: two runs sharing one dirty file's bytes; each forgotten in turn.

**I-3.5. The promise about sensitive files is about what Relay opens and keeps.** In help, dry-run output, the report and the guide, the same words:

> Relay does not open, and does not keep, the working copy of a file that Git ignores or that matches the project's sensitive-file rules. Git itself may read a tracked file to tell whether it has changed.

A tracked, modified sensitive file is `omitted` under `--include-dirty`, with the rule that omitted it; by default its commit's version is inventoried by metadata only and not read, since the rule applies to the path whatever its version.

Test: a tracked, modified sensitive file beside the untracked one.

## Decisions recorded

D-29 (a run is of a registered project, and of the checkout at its path), D-30 (a snapshot says which version supplied what; dirty content is not read by default; included dirty bytes are kept), D-31 (a run's budget is a call limit always, and US dollars at API prices), D-32 (the brief's ten slices in order) are in `DECISIONS.md`.

## Slice I-1, as it is to be built

1. **The store:** runs, snapshots with their dirty manifest, inventory rows of one path and one version in one state, kept bytes and their references, projections with the digests published, and the record of `latest`.
2. **Git, asked and not obeyed:** offline, no helpers, no index writes; the tree by directory; status of tracked files; untracked by directory.
3. **The pin,** as one observation, committed when durable.
4. **The inventory:** classification by path and a bounded read, in path order, under the limits, each gap explained.
5. **Projections:** the run's own, and `latest` as one generation; never replacing what a person edited.
6. **The command:** `relay ingest`, `--dry-run`, `status`, `report [--run]`, `resume`, `forget`; `--json`; exit codes 0, 2, 4, 5, 7.
7. **Events** through the ledger.

## Reservations carried from the design

- **`relay init` first** (D-29): a departure from the brief.
- **Relay relies on Git's status** for what changed.
- **A scope is a path, not a component,** until components are discovered.
- **Sensitive-file rules are names and patterns.**
- **POSIX only** for the boundary's enforcement.
- **I-9's dashboard reads** (D-23): a departure from the brief, to be settled with that slice.
- **Before I-3:** admission against budgets, approved-provider routing and sensitive-file exclusion from what a model is given are built and reviewed.
