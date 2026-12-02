# Relay Ingest, slice I-1: the snapshot and the inventory (as built)

Provenance: written by Claude (Fable 5.2) on 2026-12-02 for review by Astra (gpt-6.2-astra via Codex). Round one of at most three for this slice (D-8). Built against `../round-4-claude-build-contract.md` and versions 1 to 3 of the design.

## What was built

**Git, asked and never obeyed** (`src/relay/ingest/git.py`). Its own environment: no system or user configuration, no hooks, no credential helper, every transport refused, no lazy fetch, no optional locks, no file-system monitor. It lists a commit's tree one directory at a time, reads the first bytes of a blob, asks for the status of tracked files, and asks for untracked files one directory at a time.

**The classifier** (`classify.py`, version 1). By name, place and the first 64 KiB.

**The inventory** (`inventory.py`).

- One row a path, of one version (`commit` or `working`), in one state: `classified`, `metadata only`, `excluded`, `unexamined`, `absent`, `omitted`. Every state but `classified` has a reason.
- By default every row is of the commit, read from objects. What Git says differs is the dirty manifest, apart.
- With `--include-dirty`, a changed or untracked file's row is of the working version. It is read relative to the root held open, one component at a time, refusing a link at each. Its bytes are kept by SHA-256, under a ceiling checked before each file.
- A file of a sensitive name is not opened and not kept; its committed version is listed and not read.
- Limits: files, bytes read a file and a run, the largest file read, bytes kept. The file limit stops the listing; directories not listed are gaps, with their count not known.
- `.relay` is never inventoried. A submodule is recorded and not entered. A link is recorded with its target and not followed.

**The store** (migration 0054). `ingestion_runs`, `ingest_inventory`, `ingest_dirty`, `ingest_gaps`, `ingest_kept` and `ingest_kept_of`, `ingest_projections`, `ingest_latest`.

**A run** (`runs.py`).

- `source_of`: the checkout at the path, and the one project it is of. A project named another way must be that one. Off the trunk only with `--project P --at-this-commit`, and marked.
- `pin`: `HEAD`, the inventory with Git's status, `HEAD` again. If it moved, begun again, three times, then exit 7.
- `record`: the run, snapshot, inventory, dirty manifest, gaps and kept bytes, with `ingest.snapshot_pinned` and `ingest.inventory_completed`.
- `publish`: the run's files, then `ingest.completed` once, then the project's manifest.
- `resume`, `report`, `status`, `forget`.

**Projections** (`projections.py`). `render` makes the manifest and the report from the run's record alone. Written under `.relay/ingest/` through directories opened one from another without following a link.

**The command** (`cli/ingesting.py`). `relay ingest [PATH]` with `--scope`, `--include-dirty`, `--verify`, `--collaboration`, `--depth`, `--budget`, `--at-this-commit`, `--dry-run`, `--resume`, `--json`, `--max-files`, `--max-kept-bytes`; `status`, `report`, `resume`, `forget`. Exits 0, 2, 4, 5, 7.

`USAGE.md` has a section.

## Where this departs from the contract

- **The snapshot and the inventory commit in one transaction**, with both events. The contract had two. There is no run of which only the pin is known, so no resume from that state. A run is `inventoried` or `published`.
- **The project's latest is one file, not a `latest/` directory.** `.relay/ingest/manifest.yaml` is a copy of the latest run's manifest, which names the run and its report. One file is one generation, put in place by one rename, under the project's advisory lock and a recorded run order. The latest report is reached through it, or by `relay ingest report`.
- **An edited file is known by its bytes, not by a header.** What is there is compared with what Relay renders for that run. Anything else is left. For the project's manifest it is compared with the digest recorded when Relay last wrote it.
- **A scope is written from the checkout's root,** not from the working directory.
- **Untracked files are asked for only in directories of the commit's tree.** A directory that is untracked whole is recorded whole and not entered, in both modes: with `--include-dirty` its files are not read either.
- **`--budget` with no call limit is accepted in I-1** and recorded. The refusal binds from the first model-backed slice, as designed.
- **`forget` asks for the passphrase directly.** It is not a prepared action and takes no `--request-id`. Done twice it says so.
- **After `forget`, the report says which contents cannot be reproduced,** so it differs from the file published before. The file on disk is then "not as Relay wrote it" and is left.

## Tests

`tests/unit/test_ingest_git.py`, `test_ingest_inventory.py` (12): the tree from objects; status with the index byte-identical after; the classifier; clean, default-dirty and include-dirty inventories with an edited, a deleted, an unreadable, an untracked and two sensitive files, one tracked; links out of the checkout; scopes as a union; each limit; `.relay` and a submodule; a parent become a link; a committed sensitive file; a missing object with a promisor remote that has it.

`tests/integration/test_ingest.py` (11): the run's record, events and files, and both projections deleted and made again byte for byte; the checkout decides the project; resume refused at another commit while `report` still gives the first; `HEAD` moved during pinning; an edited report and an edited project manifest left; an earlier run resumed after a later; publication interrupted between the manifest and the report, and after completion before the project's manifest; four runs at once; `.relay` as a link, a parent swapped after it was opened, a link at a run's directory and at a file; kept bytes shared by two runs and each forgotten; limits in a dry run and a real one; the command with `--verify none --collaboration claude --include-dirty`, each exit code, `--json` with PostgreSQL away, and `forget` at a terminal.

## Deliberate breakage

Twenty-nine breakages. Twenty-five were caught at once.

- **Two were not, and each now has a test:** following a link in a parent directory on a dirty read, and reading a committed sensitive file.
- **Two survive alone and are caught together:** removing `GIT_NO_LAZY_FETCH`, and removing `protocol.allow=never`. Each alone still prevents the fetch. There was no test of a missing object at all until these were tried. Writing it found a defect: `ls-tree` gives no size for a blob that is not there, and the listing failed on it. Fixed.

## What I know is thin

- **No test changes a parent directory during a real run's traversal.** The open is tested directly, and a swap after `Place` opened is tested on output.
- **No test counts the Git processes started,** only that nothing was fetched.
- **The overlapping publishers are four tasks in one process.**
- **`forget` has no concurrent test** against a resume or another forget. It takes one lock for all kept bytes.
- **A file is created exclusively; the project's manifest is replaced by rename** after it is read, so an edit made between the read and the rename is lost.
- **Kept bytes are in PostgreSQL,** up to 64 MiB a run, in the run's one transaction.
- **A dry run reads working files into memory** with `--include-dirty`, and keeps nothing.
- **The manifest is YAML written by hand,** with JSON scalars. Nothing parses it in a test.
- **Sensitive rules cannot yet be changed by a project:** the defaults are recorded in the run's configuration, and there is no command to add to them.
- **`relay init` first** (D-29).

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for slice I-1 as built), saying for each finding whether a real entry point can reach it.
