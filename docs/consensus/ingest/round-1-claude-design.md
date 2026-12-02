# Relay Ingest: the programme, and its first slice (design)

Provenance: written by Claude (Fable 5.2) on 2026-12-02 for review by Astra (gpt-6.2-astra via Codex). Round one of at most three for this design (D-8). No code of ingest exists. The brief is `docs/INGEST.md`, the Product Owner's, copied into the repository unchanged.

The framework's eight slices are closed. This opens the work the Product Owner set to follow them: `relay ingest`, which builds and maintains an evidence-backed understanding of an existing repository, and says whether Relay can safely begin its normal workflow in a stated scope.

## What exists that ingest is to reuse

The brief says to reuse Relay's orchestration and not to build a second one (section 2). What Relay has, as built:

| The brief asks for | Relay has | Gap |
|---|---|---|
| A project, long-lived | `projects`: an identity, a repository address, a trunk. Registered by `relay init` | components; a root on disk |
| Workflow state and an event ledger, transactional | PostgreSQL, the ledger, the outbox | none |
| Workers with leases and fencing | assignments, grants, `acting.FENCE`, recovery, dead letters | a kind of work that is not a feature's |
| Provider adapters, routing, structured replies | Claude and Codex adapters, profiles, tasks with schemas | new roles |
| Independent review with bounded rounds | exchanges, of a roadmap | review of claims |
| Questions and decisions of the Product Owner | questions and decisions, of a feature | questions of a project with no feature |
| Budgets | budgets by project, feature and story, in US dollars at API prices (D-22) | a budget of a run |
| Isolated execution | the oracle's container runs, with no network and no credentials | running a repository's own commands |
| A dashboard | six pages, read-only (D-23) | an Understanding section |
| Redaction | the log tail's (D-27) | of repository content before a model sees it |

**Three facts that shape the programme.**

- **Everything Relay does today hangs from a feature.** Assignments, questions, budgets and exchanges are of a feature or its stories. An ingestion run is not a feature. Either it is given a place of its own in those tables, or it is modelled as a feature of a special kind. I recommend the first: a run is its own thing, and work is owed "for a run" as it is owed "for a feature".
- **Relay never reads the Product Owner's working tree.** It works from a bare mirror of the repository at a commit, and builds in workspaces it makes. Ingest is asked to read a path on disk, dirty files included (section 4.1). That is new, and it is the first place a model could be shown something that was never committed.
- **Calls are within the Product Owner's subscriptions, and no test calls a provider** (D-20). The brief's first slice is deterministic and needs no model. Everything after it is built against stand-in providers.

## Decisions I recommend, to record as delegated

**D-29. A run is of a registered project.** `relay ingest PATH` works on a checkout whose project `relay init` has registered. For one that is not, it says so and names the command. The brief has `relay ingest .` as first contact; I keep registration where it is, since it sets the passphrase and the installation, and ingest needs both. A departure, recorded.

**D-30. A run is pinned to a snapshot: a commit, and separately what differs from it.** The snapshot is the commit `HEAD` names, read from the repository's object store; and a dirty manifest of the tracked and untracked files in scope whose content differs, each with its hash. Nothing is ever said to be "at the commit" that was read from a dirty file. By default dirty content is **recorded and not read**: the run says what it left out. `--include-dirty` reads it, and everything derived from it is marked as of the working tree.

**D-31. A run's budget is in US dollars at API prices, with a limit on calls** (D-22). `--budget` is that; `--currency` takes `USD` and refuses any other, saying why. A departure from the brief's example of 25 of an unstated currency.

**D-32. Slices are the brief's ten, in its order, each reviewed in at most three rounds** (D-8). Each is an end-to-end increment a person can run.

## Slice I-1: snapshot and inventory

The brief's slice 1: `relay ingest . --verify none --collaboration claude` produces a pinned manifest and a report from a small fixture repository, with no model. It tests a dirty tree, a symlink that escapes, and a missing root.

**What is built.**

- **`ingestion_runs`**: a run, of a project, with its state, its configuration and its hash, and its snapshot. States for this slice: `created`, `snapshot_pinned`, `inventoried`, `completed`, `failed`. The later states of section 4 are added by the slices that reach them.
- **`source_snapshots`**: the commit, the tree's hash, whether the working tree was dirty, the dirty manifest, and the scope.
- **`inventory_files`**: for each file in scope at the snapshot: its path, size, content hash, how it was classified (source by language, test, manifest, build, CI, configuration, documentation, binary, generated, ignored), and whether it was read or skipped, with why.
- **`relay ingest [PATH] [--scope ...] [--dry-run] [--json]`**, and `relay ingest status` and `relay ingest report`.
  - It resolves the path, refuses one that is absent, unreadable, or not inside a registered project's checkout.
  - It reads the tree **from the commit's objects**, with `git ls-tree` and `git cat-file`, and not from the working directory. A symlink is recorded as a symlink with its target, and never followed. A submodule is recorded as one and not entered.
  - It classifies by path and by a bounded read of content: deterministic, with the classifier's version recorded and its limits said.
  - It never executes anything of the repository, and writes nothing in it but under `.relay/`.
- **The report**, as Markdown and JSON: the snapshot; what is in scope and what is not; counts by classification and language; manifests, test roots, CI and build files found; what was skipped and why; the dirty manifest; and what this slice does not do. It makes no claim of understanding.
- **Events**: `ingest.requested`, `ingest.snapshot_pinned`, `ingest.inventory_completed`, `ingest.completed`, `ingest.failed`, through the ledger.
- **Exit codes** as section 3.3 gives them, for the cases this slice can reach: 0, 2, 5 and 7.

**What it does not do yet:** any model call, claims, behaviours, verification, review, questions, readiness, refresh, the projection files of section 6.3 beyond the manifest and report, or the dashboard.

**Tests, with a fixture repository made by the test:** a clean tree; a dirty tree, tracked and untracked, recorded and not read; `--include-dirty`; a symlink out of the root, recorded and not followed; a submodule; a missing root; a path outside any project; a scope that selects one component; a file over the size limit; an interrupted run resumed from its pinned snapshot without re-reading what was recorded (the brief's failure case 1); `HEAD` moving during a run (case 10); and that nothing in the repository but `.relay/` is changed.

## What I know is thin

- **`relay ingest` needs `relay init` first** (D-29).
- **Dirty content is not read by default** (D-30), where the brief leans towards including it and saying so.
- **The classifier is by path and a bounded read.** It will misclassify, and says how it decided.
- **A run that is not a feature** will need its own place in assignments, questions, budgets and exchanges, slice by slice. I have not designed those here.
- **The programme is large:** ten slices, at up to three rounds each.

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for the programme's decisions and for slice I-1's design), saying for each finding which it concerns.
