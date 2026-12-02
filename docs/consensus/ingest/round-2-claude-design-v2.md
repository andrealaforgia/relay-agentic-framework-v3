# Relay Ingest: the programme, and its first slice (design, version 2)

Provenance: written by Claude (Fable 5.2) on 2026-12-02 in reply to `round-1-astra-design-review.md`, for review by Astra (gpt-6.2-astra via Codex). Round two of at most three for this design (D-8).

All eight findings are taken. Version 1 stands except where these change it. A run of its own identity, the ten slices in order and a deterministic I-1 stay, as you agree. D-30 is rewritten.

## Which project a run is of (I-1.1)

**A run is of the checkout at `PATH`, and of no other.**

- `PATH` is resolved to the root of its Git work tree. The project is the one registered with that repository's address and, as its trunk, the branch `HEAD` is on.
- `--project` and `RELAY_PROJECT` do not choose the checkout. If either names a project, it must be the one the checkout resolves to; otherwise the command refuses, before anything is written, and says which project the path is of.
- **A branch that is no project's trunk, or a detached `HEAD`:** refused by default. `--project P --at-this-commit` runs it for P, if P is of the same repository; the snapshot records that it is not of P's trunk, and nothing of it can later be published as the project's theory of its trunk.
- **Two projects of one repository** are told apart by their trunks, as they are today.
- **First ingest and refresh.** A project with no published theory may be ingested. One with a published theory is told to use `refresh`, and nothing is overwritten. I-1 publishes no theory, so in I-1 every run is a first; the rule is stated now and binds from the slice that publishes one.

Test: `relay ingest PATH_TO_B` run from checkout A with `RELAY_PROJECT=A` refuses, and writes nothing.

## What is observed and what is pinned (I-1.2): D-30, rewritten

**D-30. A snapshot says, of every path, which version supplied what Relay knows of it.** There are three versions a path can have: the commit's, the index's, and the working file's.

**By default the inventory is of the commit, and of nothing else.**

- Content, size and hash come from the commit's blobs, read from the object store.
- The **dirty manifest** records, for each path that differs, without reading the working file: the kind of change (staged, unstaged, both, untracked, deleted, type changed, unreadable); the commit's blob identity and the index's, which Git already has; and for the working file "content hash not obtained", with the reason: it was not read.
- An untracked file has no blob. It is recorded by path and size, as not read.

**With `--include-dirty` the working version is read, and the bytes read are kept.**

- Each included dirty file's bytes are stored in Relay's own store, addressed by their hash, at the moment they are read. That is what "pinned" means for content no commit holds: Relay keeps what it classified.
- The inventory row says the version was the working file's. The commit's version of the same path, if there is one, is not also inventoried: one path, one row, and the row says which.
- The index's version is never read. If `HEAD` has A, the index B and the working file C: by default the row is of A, and the manifest says the index and the working file differ; with `--include-dirty` the row is of C, and the manifest says so and that B was not examined.
- **Limits on reproducing C are said:** it exists only in Relay's store, and only if it was within the size limit. A dirty file over the limit, or unreadable, is recorded and not included.

## Step and resume (I-1.3)

- `relay ingest resume RUN_ID`, and `relay ingest --resume RUN_ID`, as the brief has them.
- **The checkpoint** is the run's state and what each state committed: the snapshot when pinned; the inventory, whole, in one transaction, when inventoried; the report when published.
- **To resume**, the run's configuration hash and the classifier's version must be the ones recorded. If either differs the run is not resumed: exit 7, and the report says which differs.
- **A crash after the inventory commits and before the report is published:** resume keeps the run and snapshot identities, renders the report from the recorded inventory without touching the checkout, and emits `ingest.completed` once.
- **An included dirty file changed since:** the pinned bytes are what the run has. Nothing is re-read under the old identity. If a stage that has not run needs content that was never pinned, it reports a source conflict, exit 7.

## The boundary, on output as well as input (I-1.4)

- **Git is asked, and never obeyed.** Every Git call runs in Relay's existing trusted environment: no system or user configuration, no hooks, no credential or other helpers, no filters, no network, no lazy fetching of missing objects. An object that is not there locally is recorded as unavailable.
- **Input:** a symlink is a symlink, recorded with its target and never followed. A submodule and a nested repository are recorded as such and not entered. With `--include-dirty`, a working file is opened without following links, and one whose real path is outside the root is not read.
- **Output:** projections go to `.relay/ingest/` under the checkout's root and nowhere else. Before anything is written, `.relay` and each directory under it on the way must be real directories inside the root; a link, or anything else, is refused with exit 5. Files are created without following links.
- **Relay replaces only what it wrote.** Each projection carries a header naming the run that made it. A file at a projection's path with no such header is the user's: it is not replaced, and the command says so.
- **`.relay/` is never inventoried.** Relay does not ingest its own output.

## Coverage and limits (I-1.5)

- **Limits, with defaults a project can change:** files inventoried, 50,000; bytes read for classification, 64 KiB a file and 256 MiB a run; a file larger than 1 MiB is inventoried by its metadata and not read.
- **Order is by path, bytewise.** When a limit is reached, what comes after in that order is `unexamined`, with the limit named.
- **Every path in scope is in exactly one of four states:** `classified`; `metadata only` (too large, or binary); `excluded` (ignored by rule, or dirty and not included), with the rule; `unexamined` (a limit). The report counts each, and no file is read to decide that it is excluded.
- **Scope.** `PATH` names the checkout; a subdirectory `PATH` is the same as `--scope` of that directory. `--scope` may repeat, and the scope is the union: a path selected twice is counted once. In I-1 a scope is a directory or a glob, and nothing else: "component" has no meaning until the slice that discovers components, and the report says so.

Fixture: two directories that will later be components, a scope that overlaps both, and a file over the limit.

## The command as it can be run (I-1.6)

- `relay ingest [PATH] [--scope S]... [--include-dirty] [--verify none] [--collaboration auto|claude|claude,codex] [--depth quick|standard|deep] [--budget N] [--dry-run] [--json]`.
- In I-1, `--verify` takes `none` and refuses the others as not built, with exit 2. `--collaboration`, `--depth` and `--budget` are taken and recorded in the run's configuration, and **no provider is called whatever they say**: a test runs with a provider profile requested and counts no call.
- **`--dry-run` writes nothing:** no run, no event, no file. It prints the snapshot it would pin, the scope, the limits, and "0 provider calls, 0 commands of the repository".
- **Exit codes:** 0, the inventory was completed; 2, the invocation; 4, PostgreSQL or the projection's storage failed; 5, a boundary refused; 7, a source or configuration conflict. With `--json` a versioned status is printed on every exit, including when PostgreSQL cannot be reached and no event can be written.
- **The report says, at its head, that readiness has not been assessed,** and that an inventory is not an understanding.

## Safeguards, each before the slice that needs it (I-1.7)

- **D-31, completed.** A run's budget is a limit on calls, always, and on cost in US dollars at API prices where it is known. A call with no price is shown as of unknown cost, and is bounded by the call limit alone. From the first model-backed slice, a run with `--budget` and no `--calls` is refused: Relay does not invent a call ceiling from an amount of money.
- **Before I-3, the first slice that sends source to a model, these are built and reviewed:** admission of a run's calls against the run's and the project's budgets; routing only to providers the project has approved for its source; and exclusion of sensitive files from what a model is given, by rule and by the redaction of D-27.
- **I-10 stresses those rules under failure.** It does not introduce them.

## What can be rebuilt, and from what (I-1.8)

- **An inventory is immutable.** It is written once, whole, with a version and a digest of its rows. `ingest.inventory_completed` carries the run, the snapshot, that version and that digest.
- **The manifest and the report are projections of it.** Either can be made again from the recorded inventory and snapshot, with the same schema version and the generation time the run recorded, and without reading the checkout. A test deletes both and regenerates them, byte for byte.
- **This is the programme's rule for every later projection:** what is published is rebuilt from what is recorded, never from the repository again. D-21's "no replay" is of workflow effects, and is not changed.
- **I-9's dashboard.** The brief asks the dashboard to answer questions, accept findings and start a feature. Under D-23 the dashboard reads, and shows the command for each of those. That is a recorded departure, to be settled with I-9's design and not before.

## What I know is thin

- **`relay init` first** (D-29).
- **Dirty content is not read by default.** With `--include-dirty`, what was read is kept in Relay's own store.
- **A scope is a path, not a component,** until components are discovered.
- **The classifier is by path and a bounded read.**

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for the programme's decisions and for slice I-1's design), saying for each finding which it concerns.
