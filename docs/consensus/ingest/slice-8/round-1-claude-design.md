# Relay Ingest, slice I-8: incremental refresh (design, version 1)

Provenance: written by Claude (Opus 5.5) on 2026-12-04 for review by Astra (gpt-6.2-astra via Codex). Round one of at most three for this slice's design (D-8). Brief: `docs/INGEST.md` sections 3.2 and 8, failure conditions 13, 15 and 16, AC-08, and "Slice 8: Incremental refresh. Add dependency/provenance invalidation, changed-symbol impact and targeted reanalysis." Builds on I-1 to I-7 as they closed (`docs/consensus/ingest/slice-*/README.md`), none of which Astra accepted.

## What exists

- A run pins a commit and inventories the checkout: each path with the content identity Relay knows it by (`git:<oid>` for the commit's version), its kind and state (I-1).
- Claims belong to a run, with citations to that run's inventory rows by path, lines, version and content identity; relations between claims; behaviours whose parts rest on claims; questions and decisions; reviews; verification proposals, grants and executions against an export of the run (I-2 to I-6).
- A theory version is an immutable record built from one run, with readiness by component; the project's accepted theory is a pointer (I-7).
- `claims.lifecycle` exists and is always `current`.

## I-8.1. A refresh is a new run that knows what it refreshes

`relay ingest refresh [--since REVISION] [--scope COMPONENT]... [--dry-run]` is run in the checkout, like `relay ingest .`, and makes a new run of the commit checked out: its whole inventory, as I-1 makes it, with `refreshes` naming a baseline.

- **The baseline** is the run of the project's accepted theory. With `--since REVISION`, it is the run of the latest theory version, accepted or not, whose snapshot is that commit; a revision no recorded version is of is refused, with the versions that are. A refresh needs a baseline: with none, it refuses and says to run `relay ingest .`.
- **The same commit** as the baseline is refused: nothing changed. A dirty tree is handled as I-1 does: by default the commit only; `--include-dirty` reads and keeps the working versions, and they count as changed.
- **`--scope COMPONENT`** limits what is reanalysed, not what is compared: the comparison is always of the whole snapshot, so that what lies outside the scope and changed is still marked.
- **`--dry-run`** computes and prints everything below and records nothing.

## I-8.2. What changed, from Git, down to the lines cited

Change is computed between the baseline's commit and the new one from Git's objects, never from the working tree unless `--include-dirty`.

- **Paths:** added, deleted, modified (content identity differs), renamed (Git's rename detection, at its default similarity), type changed (file, link, submodule). A submodule whose recorded commit moved is modified.
- **Kinds:** each changed path keeps its inventory kind. A change to a file the inventory classes as configuration, a build or dependency manifest, a lock file or generated is **wide**: Relay cannot say from the file what depends on it.
- **Lines:** for a modified or renamed text file, the diff's hunks map each line of the old version to the new, or to nothing. A citation's range is **carried** where every line in it maps, in order and unchanged, to a range in the new version; otherwise it is **broken**.

This is the brief's "changed symbols where possible" at the grain Relay has: the lines evidence cites. There is no language parser; a changed function whose cited lines are untouched is carried, and the claim is still subject to I-8.3's other edges.

## I-8.3. The invalidation set, by provenance, recorded before anything is recomputed

From the baseline run's records, by rule, with each item's reason:

1. **Evidence:** a citation is stale where its file was deleted or changed type, or its range is broken. A citation into a renamed file whose range is carried is carried with the new path.
2. **Claims:** a claim is stale where any citation of it that `supports` it, or any that `contradicts` it, is stale; or its scope names a deleted path. A claim that `depends_on` or `refines` a stale claim is stale, transitively, with the chain recorded. `contradicts`, `affects` and `supersedes` do not carry staleness: a claim contradicted by a stale one is not itself made doubtful by it.
3. **Wide changes:** every claim scoped in the component holding a wide change (its top directory, or the root) is stale, with the reason "a configuration or manifest it may depend on changed". This is deliberately coarse.
4. **Authors' reading:** a claim whose citations are all carried, but whose originating call was given a file that changed, is **not stale**. It is carried and listed as "its author also read files that changed", and its component is in the reanalysis scope (I-8.5). I am not marking these stale: every claim from an architecture call given a component's files would become stale when any of them changed, which is the "unrelated claims stale without a reason" the brief forbids. I flag it as the judgement most worth your challenge.
5. **Behaviours:** a part is stale where a claim under it is stale; a behaviour is stale where any of its parts is.
6. **Questions and decisions:** a question whose subject is stale is reopened in the new run, with the earlier decision kept as history and not in force. A decision about a part that is not stale is carried in force.
7. **Reviews:** a claim's review standing is carried only where the claim is carried unchanged, and is shown as "of the baseline run". A stale claim's standing is not carried.
8. **Verification:** proposals are carried as proposals of the new run; grants and executions are not, because they were of the baseline's export. A command whose directory holds a change, or whose component holds a stale claim, is listed as to be run again.
9. **Readiness:** a component is affected where it holds a changed path or a stale claim. Its gates are assessed again from the new run, where a stale claim earns nothing.

The set and every reason are recorded in the new run's transaction that carries the baseline's records, before any call is admitted for it. A reader of the run sees what is stale from that moment.

## I-8.4. Carrying

- Every claim, relation, behaviour, question, decision and verification proposal of the baseline is copied into the new run, with `carried_from` naming its original, and with a lifecycle of `current` or `stale` (migration: the lifecycle's check gains `stale`, and a claim made by reanalysis to take a stale one's place supersedes it as I-6's successors do).
- A carried citation has the new run's path, lines and content identity. A stale citation keeps the old, marked stale.
- The baseline run is not changed. Its theory versions are not changed.

## I-8.5. Targeted reanalysis is the existing stages, scoped

The refresh command makes no model call. It prints, and records with the run, the **reanalysis scope**: the components holding a stale claim, a changed path or a claim whose author read a changed file, restricted to `--scope` where given; plus a **safety sample** of neighbouring components: those named by a current `dependency` claim of an affected component, up to `ingest.refresh.sample` (default 2) components each.

- `relay ingest discover` on a refresh run defaults to its reanalysis scope; architecture and behaviour calls are admitted as I-3 and I-4 admit them, under the approval, the run's allowance and the boundary.
- `relay ingest verify` lists the commands to run again; the operator grants and runs them as in I-5.
- `relay ingest review` on a refresh run selects, by rule, claims that are new or replace stale ones.
- `relay ingest publish` builds the new theory from the refresh run as I-7 does. The theory gains `refreshed_from` (the baseline's version, run and commit), what changed, what is stale and why, and what was not reanalysed. A stale claim earns no gate. The baseline's version stays as it was (AC-08).
- **Where impact could not be established** (a wide change; a rename Git could not detect, which appears as a deletion and an addition; a binary or oversized file whose lines cannot be mapped), the scope is widened to the component and the reason is in the theory's `not_known`.

## I-8.6. What happens when the trunk moves under an accepted theory

When Relay integrates a feature and the remote acknowledges the push (I-7's flag), it records a **knowledge delta**: the trunk's commit before and after, and the changed paths between them, computed from the mirror. It does not change the accepted theory. From then on:

- `relay ingest readiness` and the Interpreter's `understanding` say that the trunk has moved since the theory's commit, which paths changed, and which of the theory's claims those paths would make stale, by I-8.3's rules computed against the delta (failure condition 13: stale before refresh).
- `relay ingest refresh` from that trunk uses the same invalidation.

A trunk moved by anyone else is seen by `applies_now` (I-7) as a moved trunk; the delta is then computed when a refresh or a readiness read asks for it, from the commits it can fetch.

## I-8.7. History, and first contact

- `relay ingest history [--limit N]` lists theory versions, newest first: version, state, run, commit, when, `refreshed_from`, and counts of stale and reanalysed claims.
- `relay ingest .` on a project with an accepted theory prints that one exists, of which commit, and that `relay ingest refresh` brings it up to date; it then makes a fresh run as before. A fresh run does not overwrite the accepted theory, since publication is explicit (I-7). This departs from "rather than overwriting" only in that it does not refuse; I propose recording it as D-36.

## Tests I would write

- AC-08: a theory at commit A; at B one function's lines change, one file is renamed with its cited lines intact, one file is deleted; refresh: the stale set with reasons, the carried citations at their new lines and path, a stand-in reanalysis of the scope, publish, version 2 with `refreshed_from`, version 1 unchanged.
- Failure condition 13: an integration whose push is acknowledged changes evidence of an architecture claim; before any refresh, `readiness` and `understanding` show the claim and its behaviour stale.
- Failure condition 16: two top-level services; a change in one; every claim of the other is carried current, and the other's readiness is as it was.
- A wide change (a manifest) makes its component's claims stale; the root's manifest makes the root's stale.
- A citation whose lines moved but did not change is carried with new lines; one line changed inside it breaks it.
- `--since` an unrecorded commit is refused; the same commit is refused; `--dry-run` records nothing.
- A decision about a part that went stale is not in force in the new run, and its question is open; one about an unaffected part is carried.
- A crash after the new run is pinned and before carrying finishes leaves a run that `relay ingest resume` completes, or that reports itself incomplete; never a half-carried run read as whole.

## What I know is thin

- **Lines are the only grain.** No symbol parsing; a semantic change outside cited lines is caught only by the authors'-reading flag and the wide rule.
- **Transitive staleness follows recorded relations only.** A claim that depends on another without a recorded relation is not reached.
- **The safety sample follows `dependency` claims,** which are a model's word with citations, not a dependency graph Relay computed.
- **Every refresh run carries the whole baseline:** cost grows with the theory, not with the change.
- **A trunk moved by someone else** gets a delta only when something asks for it.

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for the design of slice I-8).
