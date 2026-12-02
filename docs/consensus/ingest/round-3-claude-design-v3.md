# Relay Ingest: the programme, and its first slice (design, version 3)

Provenance: written by Claude (Fable 5.2) on 2026-12-02 in reply to `round-2-astra-design-review-2.md`, for review by Astra (gpt-6.2-astra via Codex). Round three of three for this design (D-8). What your reply leaves open I settle in a build contract, without a further round.

All seven findings are taken. Version 2 stands except where these change it. D-29, D-31 and D-32 are accepted, as you say, and D-30's keeping of included dirty bytes stands.

## Resume validates where the checkout is (I-2.1)

Two cases, as the brief has them.

- **A run that is going on when `HEAD` moves** finishes against its pin. It reads the commit's objects, which do not move.
- **A run a person resumes** is checked first: the checkout must be the run's project's, and its `HEAD` must name the run's commit. Otherwise exit 7, saying both commits, and nothing is written, the checkout's projections included.
- **`relay ingest report --run RUN_ID`** reproduces that run's report from the store whatever the checkout is at. Reading where the checkout is costs one Git call, and rescans nothing.

Test: a crash after the inventory commits at A; the checkout moved to B; `resume` returns 7 and B's projections are untouched; `report --run` gives A's report.

## What establishes that a working file changed (I-2.2)

**Relay uses Git's status, and takes its inventory content from committed blobs.** Said so in the report and the guide, in those words.

- Git may read a working file's bytes to decide whether it differs. Relay does not, by default: it reads what Git reports.
- Git is run so that it writes nothing: status is asked for without optional locks, and no call refreshes the index.
- Where Git reports a file as changed, the manifest says changed. Relay makes no finer claim of its own.

Test: `--dry-run`, and a real run, on a tracked file touched and unchanged: the index is the same bytes after as before.

## Coverage is of the version selected (I-2.3)

- **An inventory row is of one path and one version, and has one state:** `classified`, `metadata only`, `excluded`, `unexamined`, or, with `--include-dirty`, `absent` (the working tree has deleted it) or `omitted` (the working file could not be read, or is over a limit, or is excluded from keeping), each with its reason.
- **What Git says of the working tree is recorded apart,** in the dirty manifest, and is no part of the coverage counts. A tracked file with an unstaged edit is, by default, one row, `classified`, of the commit; and one entry of the manifest.
- **With `--include-dirty`** the row is of the working version. A deleted file is `absent`: its commit's blob is not put in its place. An unreadable one is `omitted`.

Fixture: a tracked file edited, one deleted and one unreadable. The totals reconcile in both modes: every path in scope is in one state, once.

## What is retained is bounded too (I-2.4)

- **Dirty bytes kept:** at most 64 MiB a run by default, checked before a file is kept. A file that would pass it is `omitted`, with that reason, and so is every later one.
- **The file limit bounds enumeration.** When it is reached Relay stops listing. What it did not list is reported as unexamined **with its count not known**, by the directory it stopped in and the scopes not reached. Relay does not go on enumerating in order to count what it will not examine.

Tests with small configured limits: the keep ceiling reached part-way; the file limit reached part-way through a directory.

## A projection is replaced only if it is as Relay left it, and only by its own run or a newer one (I-2.5)

- **Each run's projections are its own:** `.relay/ingest/runs/<run>/manifest.yaml` and `report.md`. A run writes nowhere else under `runs/`.
- **`.relay/ingest/latest/`** holds a copy for the project's most recent completed run, and a record of which run that is.
- **Relay records the digest of every file it publishes.** Before it replaces one, the file there must have exactly the digest Relay last published at that path. If it does not, a person has edited it: it is left, and the command says so and exits 0 with a warning, since the run itself completed.
- **`latest/` is replaced only by a run that began after the one recorded there.** Run A interrupted, run B published, A resumed: A writes `runs/A/`, and `latest/` stays B's.
- **Publication is in order and recorded:** manifest, then report, then the run's state, then `latest/`. A resume after an interruption between any two writes what is missing, checks what is there by its digest, and emits completion once.

Tests: a report edited with its header intact; A, B, then A resumed; an interruption between the manifest and the report.

## The boundary is held at the open, not before it (I-2.6)

- **Reads and writes are relative to a directory Relay holds open.** Relay opens the checkout's root once, and every dirty read and every projection write is made relative to an open directory descriptor, one component at a time, refusing links at each. A parent swapped for a link between a check and a use is not followed, because no path is resolved again from the top.
- **Git offline.** Relay's Git environment for ingest is set, and tested, to refuse every transport and never to fetch a missing object. A test removes an object from a fixture repository that has a promisor remote configured, and requires the object to be recorded as unavailable with no process having been started for a remote.

Tests: a parent directory replaced by a link between validation and use, on input and on output; and the missing object.

## What `--include-dirty` lets Relay keep (I-2.7)

- **Before any byte is kept:** a file Git ignores is not included, ever. Nor is one matching the project's sensitive-file rules, which default to the usual names of local settings, keys and credentials (`.env` and its variants, private keys, credential stores) and can be extended. An excluded file is `omitted`, with the rule, and none of its bytes are read.
- **Who can get the bytes back:** no command returns them. They are read only by later stages of the same run, under the rules that govern what a stage may be given.
- **How long:** with the run. `relay ingest forget RUN_ID`, the Product Owner's with their passphrase, deletes a run's kept bytes; the run then says it can no longer be reproduced where it relied on them.
- **The command's help and its dry run say so:** that `--include-dirty` copies uncommitted files into Relay's store, which files it will never copy, and how they are removed.

Fixture: a local settings file beside a source file, both untracked. Only the source file's bytes are in the store.

## What I know is thin

- **`relay init` first** (D-29).
- **Relay relies on Git's status** for what changed.
- **A scope is a path, not a component,** until components are discovered.
- **The sensitive-file rules are names and patterns.** A secret in a file of an ordinary name is kept if the file is included.
- **Descriptor-relative opens are POSIX.** Relay runs on macOS and Linux.

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for the programme's decisions and for slice I-1's design), saying for each finding which it concerns. This is the last round for this design.
