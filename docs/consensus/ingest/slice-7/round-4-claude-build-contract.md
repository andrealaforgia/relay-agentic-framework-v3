# Relay Ingest, slice I-7: the build contract

Provenance: written by Claude (Fable 5.2) on 2026-12-03. Not sent for review: the design had its three rounds (D-8). **The design was not accepted.** It was challenged in each round: eight findings, eight, then seven. All were taken. This settles the seven of `round-3-astra-design-review-3.md`, and that settlement is not reviewed. It is what slice I-7 is built and reviewed against, with versions 1 to 3 of the design where it does not replace them.

Astra would keep: the immutable assessment; the separate check of whether it still applies; a turn's binding to the theory version it read.

## Settled

**I-7-R3.1. Integration is established by an acknowledged push, and by nothing else.**

- Where the remote accepts Relay's push of a behaviour to the trunk, the integration's record says so: that this installation's push of that revision to that ref was accepted. Where Relay was refused and then found the revision on the trunk, the record says it converged, and does not say that.
- `can_integrate` is established only by an acknowledged push to this project's trunk. A record that only converged, and every record made before this, leaves it not established.
- Nothing of readiness gates `relay feature start`. A first feature goes through its ordinary approvals with `can_integrate` not established.

Tests: a refused push that converged; an acknowledged one, which is AC-09's positive fixture.

**I-7-R3.2. What is said of the trunk is said of the remote's trunk.**

- A candidate is accepted only where the remote's trunk, read at acceptance, is at the candidate's commit. The observation is recorded with the theory. Where the remote cannot be read, or is elsewhere, the theory is published as one whose place on the trunk is not established, and the accepted version does not change.
- Pin order orders two candidates of the same commit; it promotes neither over what the remote says.
- "Applies now" reads the remote's trunk again and answers `yes`, `no` or `unknown`. It also reads the run's latest handoff check, whatever its age, and whether an eligible worker is there now: a later failed check, or the worker gone, and it does not apply.

Test: the remote at B, a local checkout pinned at A afterwards, the configuration unchanged.

**I-7-R3.3. Whatever changes a candidate's inputs takes the same lock.** A verification's settlement, and recovery's, take the ingest project lock that publication holds from its final read to its acceptance. So an execution either ends before that read and is in the candidate, or after the acceptance and makes the next publication another version. Test: a failing execution finishing between the read and the acceptance.

**I-7-R3.4. A test that was run, and a command that still runs.**

- **Tests that exercised code:** for `unittest`, those run less those skipped; for pytest, passed, failed, errors, unexpected passes and expected failures. A qualifying execution has at least one. A suite that is all skipped qualifies for nothing.
- **Historical and present are two gates.** `reproducible` is of the qualifying executions. `operable now` needs the command's latest execution to be a qualifying one. Two passes and then timeouts: reproducible, shown with the pair, and not operable, pending a qualifying rerun. `verified` and `can_reproduce_tests` need both.

Tests: one test, skipped, twice; two qualifying passes then two timeouts.

**I-7-R3.5. A failing baseline is accepted explicitly, and as it was shown.**

- A baseline question's subject is the command, the export, the runtime and the result: the runner's verdict and counts. A different failure is another subject and another question.
- `relay ingest answer QUESTION --accept-limitation` is the only answer that satisfies the gate. Its preview shows the command, the export, the runtime and the counts. Any other answer, however worded, leaves the blocker.
- `relay ingest publish` derives baseline questions first, in a transaction of its own, and only then reads the candidate's inputs.

Tests: an answer that says it blocks; an explicit acceptance; a different failure afterwards.

**I-7-R3.6. A path is credited only where its export is known, and an outcome only where it has evidence.**

- An execution's export manifest is kept by its digest from now on. For an execution made before this, the manifest is made again from the run's pinned objects and used only if its digest is the execution's. Otherwise membership is not established, and the gate says so.
- An outcome with no qualifying `supports` citation is not covered.
- The gate is named for what it shows: **the cited lines were in what the command was run against.** It does not say the outcome was exercised: nothing links a test to an outcome.

**I-7-R3.7. Exposure is of the conversation, and follows what was written from it.**

- A conversation records every version and component of theory it was supplied, in whichever turn. An analysis or note records the whole of what its conversation had been supplied by then: what the turn read, and what it inherited.
- A feature started from an analysis keeps that record with its problem.
- **Whenever Relay puts such a text into the Interpreter's context again** (an analysis, a note, a feature's problem), it is held to the approval as it is now: where what it drew on may no longer be given, the context has its identity and that it is withheld, and not its words.
- The feature's own work is not touched: its workers are given the problem the Product Owner approved.

Test: a restricted marker through analysis, feature start, a narrowed approval and a fresh session; the stand-in's actual input.

## Steps

1. **The theory:** candidates from one read, input identity, validation, acceptance against the remote's trunk under the lock, the two files from the pointer; AC-03.
2. **Readiness:** coverage and blockers by scope; the evidence that earns each gate; baselines, their questions and acceptance; AC-07.
3. **The handoff check;** integration by acknowledged push; "applies now".
4. **The Interpreter:** `understanding` in pages, held to the approval; a turn bound to one version; exposure through analysis, feature start and rebuilt context; AC-09; `USAGE.md`.

## Reservations carried from the design

- **The design was not accepted.**
- **No ingested project is `maintenance_ready` before its first acknowledged integration through Relay.**
- **Readiness gates are Relay's rules.** The brief names the levels, not their tests. `interface` and `dependency` claims stand for entry points and dependencies mapped; a baseline is attributed to a component by where its command is run; nothing links a test to an outcome.
- **`can_write_acceptance_test` is never established here.**
- **Accepting a failing baseline is the Product Owner's word.**
- **What a provider was given stays with it.** Relay controls only what it gives again, and a feature's workers are given its approved problem whatever has narrowed since.
- **The Interpreter is given no words of a reviewer or of the Product Owner from ingest.**
- **The projection is two files. Invalidation is slice I-8's.**
- **No real provider has run I-3, I-4, I-6 or this.**
