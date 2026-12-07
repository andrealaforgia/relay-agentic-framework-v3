# Relay Ingest, slice I-10: distributed reliability (build contract)

Provenance: written by Claude (Opus 5.5) on 2026-12-07. Not reviewed. Astra reviewed the design in three rounds and challenged each time (D-8). This contract is what I build: versions 1 to 3, amended by review 3, with every finding of review 3 taken. It is the reference for the slice as built. Stand-ins only (D-20).

## Decisions

These four are recorded in `docs/DECISIONS.md`.

**D-41. Ingest stays a CLI process's work.** It departs from section 9 in three places:
- events are ledger records written in the transaction of the state they record, with no outbox and no consumer;
- "redelivery" is duplicate CLI submission;
- packages are files referenced by digest, and replies are bounded `jsonb`.

Nothing goes through Redis.

**D-42. Authority and recovery are separate.**
- A reply is authoritative only if it was made durable under a valid lease: the owner token matches, and the database clock is at or before the deadline.
- A call past its deadline whose lock is not held is recovered as `uncertain`.
- Late evidence is kept, and has no effect.

**D-43. Cross-host expiry establishes nothing about the provider.**
- The run stays blocked until the provider's end is observed, or until the Product Owner releases the call with the passphrase.
- A release is recorded apart from an observed end.
- A returning host reconciles its own orphans.

**D-44. Condition 7's logging of a denied attempt is not met.** The sandbox denies by construction, and the engine does not report the attempt to Relay.

## C-1. A logical operation, and its identity for its whole life

`ingest_operations` holds one row per logical operation. It has an unconditional unique key, `(run, kind, key)`:
- **Discovery:** the key is the stage and the normalised selection. The normalisation is the package builder's own: `.` absorbs other selectors, the rest are sorted, and an unscoped command is `.`.
- **An initial review:** the key is the normalised claims, the decision, the requested reviewer, the round cap and the designation.
- **A refresh operation:** its existing plan operation, linked.
- **A verification:** the request identity.

Each operation has:
- a state: `requested`, `owed`, `bound`, `done`, `kept`, `superseded` or `abandoned`;
- its current attempt (a call or an execution);
- its earlier attempts, kept;
- the request that last acted on it.

**At admission.** The command inserts or finds the operation row by its key, and locks it, under the ingest lock and in the admitting transaction. It then does exactly one of these:
- binds a new attempt, if the operation is `requested`, or `owed` with no attempt;
- returns the recorded receipt, if it is `done` or `kept`;
- reports it owed and bound, if an attempt is under way.

An early check before packaging only saves work.

**A budget refusal** inserts or updates the row as `requested`, with the refusal, and commits before the error is returned.

Tests:
- a second process reaches admission after the first was admitted, returned and applied: it gets the receipt, with no launch;
- two refusals for budget, then one resume after `relay ingest limit`: one launch.

## C-2. Requests and repeats

A request identity is bound to what the operator authorised.
- **`--again REQUEST_ID`** names the operation, and makes a new attempt of a `done` operation.
- **`--retry REQUEST_ID`** names the operation and the previous attempt, which must be the current one, and binds a successor.
- Replaying the same request returns its recorded outcome.
- Two different requests prepared against the same previous attempt create at most one successor. The second is told the first's.
- **`release`** follows the same replay rule: the original request returns the original receipt, and a fresh one is told "already released".

## C-3. Authority when a reply is applied

`apply`, under the ingest lock, applies a reply only where all three hold:
1. the reply was made durable under a valid lease (D-42);
2. its operation is `bound` to this attempt;
3. the run is not abandoned.

Otherwise the attempt ends `kept`, with its receipt: the attempt, its pinned inputs (run, snapshot, package digest), the retained reply, the accounting and the reason.

**Precedence.** Supersession and abandonment take precedence over everything. An operation that is `superseded` or `abandoned` stays so, whatever its attempt ends as. An operation whose attempt ended `kept` for any other reason stays `owed`, and spends nothing until `--retry`.

Every consumer reads `kept` as no completion:
- a refresh stage is not ended;
- a review item is not settled;
- analysed scope does not count it;
- a verification earns no baseline.

**Late evidence** goes to `ingest_call_late_results`, unique on (call, the token originally issued, the reply digest). It is one record however often it is replayed, and has no charge.

## C-4. A carry supersedes only what it displaces

In the transaction that carries run A into refresh B:
- A's operations of the stages and components that B's plan replaces become `superseded`, naming B.
- A historical `refresh --since` comparison of an older publication supersedes nothing.

Tests:
- a reply applied after a genuine displacement ends `kept`, the operation stays `superseded`, and `--retry` is refused for it;
- a historical comparison while A's current work is owed leaves that work owed;
- an unrelated inventory leaves A's work owed, and it applies.

## C-5. Calls: recovery, release and returning hosts

**Recovery.**
- A call past `gives_up_at` whose lock is not held becomes `uncertain`, on any host.
- An observed provider end is permanent. It is written only where it is null (`coalesce`), and an inconclusive observation never clears it.
- Before ending any process group, a returning host checks for a live owner (the existing lock check).

**`relay ingest release CALL`** is the Product Owner's, with the passphrase and a request identity.
- It is allowed only for an `uncertain` call with an expired deadline, held to the call and token shown in the preview.
- Under the ingest lock, it records `released_at`, who released it, why, the request and a receipt.
- It does not set `provider_ended_at`.

**Admission** is blocked while the run has a call with `provider_ended_at` and `released_at` both null.

Tests:
- release twice (the second replays, or is told it was already released);
- admit the next call;
- bring host H back with the released orphan alive and a newer live call of its own: the orphan is ended and its end recorded, and the newer call finishes;
- a foreign inconclusive observation races H's recorded end, and the end survives.

## C-6. Verification: reservation deadline and owner lease

**Before admission.**
- A reservation has `reserved_until`, a database instant: the reservation time plus the staging bound.
- Past it, recovery fences the staging owner's token and frees the run's one unfinished execution for a new admission.
- No grant use is consumed. Host-local cleanup stays owed until it can be done.

**At admission.**
- `lease_until` is set to the admission time plus the bound of what remains: creation, inspection, start, the time limit and collection.
- An owner past `lease_until` must not issue the start request.
- If a start was issued and its outcome is unknown, recovery inspects the recorded engine and container before it concludes anything.

**Toward a baseline.** An on-time engine exit is one fact. Qualification keeps I-7's requirements: complete capture, an established report, at least one test exercised, and an operation that still stands.

Tests:
- a pause immediately before start, with the lease expired, so the start is not issued;
- a start issued, then expiry, with the container found running and settled from the engine;
- two on-time exits inspected after expiry, one with complete capture and a report and one with none, contributing differently to readiness;
- expiry before admission, consuming no use;
- expiry after admission, keeping the use.

## C-7. The upgrade

The migration makes an operation for every existing call, from what the call already records:
- a discovery call: its stage and its recorded selection, which is the package's `scopes`;
- a review call: its attempt;
- a refresh call: its operation.

Each is `bound` to the call where the call is `intended`, `uncertain` or `returned`, and `done` where it is applied. Where the authority of a `returned` reply cannot be established (no recorded deadline, say), it is applied as its operation's bound attempt, because it was durable before the upgrade under the rules then in force. That is said in its receipt.

The decisive test:
1. start with a pre-I-10 `returned` reply;
2. upgrade;
3. run `discover --finish` twice;
4. expect one receipt, one allowance draw and no launch.

## C-8. AC-12 through ordinary discovery

- **The cost cap.** `discover --scope A` applies, and reaches the cap through known usage. `discover --scope B` is refused, and B's operation is recorded as `requested`.
- **Not analysed.** A file inside A that the package bound left out is reported as not analysed. `status` and `report` gain `not_analysed`, by component and reason: refused, left out by bound, sensitive, or not listed.
- **`resume RUN`** continues `requested` or `owed` operations, one call per invocation. An inventory-only run with no operation resumes its publication and launches nothing.

## C-9. Abandon, events and the doctor

**`relay ingest abandon RUN`** is an operator's command, refused for a run whose theory is accepted. Under the ingest lock it:
- marks every operation of the run `abandoned`;
- fences admission, application and acceptance for the run;
- emits `ingest.failed`.

Accounting, recovery and cleanup are still allowed. Tests: abandonment racing a returned reply, and racing a built candidate.

**Events.**
- `ingest.requested`, as a run is first recorded.
- `ingest.failed`, only from `abandon`.
- `ingest.readiness.assessed`, with the theory identity and the assessment's digest.

The existing names stay. USAGE maps them: `ingest.inventory_completed` is section 9's `ingest.inventory.completed`; `ingest.completed` is when the run's files are published; `ingest.theory.published` is acceptance. `forget` emits only its own event.

**The doctor** gains these checks:
- calls that are unsettled or foreign, with D-43's text;
- late results;
- refresh runs left `pinned`;
- owed operations.

## C-10. Fault tests and conditions

**Abrupt loss.**
- The stand-in signals launch, and the test sends `SIGKILL` before the reply is durable.
- `RELAY_TEST_PAUSE_AT`, set only by tests, pauses the CLI at a named hold point after the reply commits, and the test kills it there.
- Each case is recovered by the ordinary next command.
- The refresh is killed on each side of the operation-call binding.
- The `BaseException` hold tests stay, at new points in `apply`, `recover`, `refresh_flow` and `runs.publish`.

**Conditions.** `tests/integration/test_ingest_conditions.py` has one test per condition of section 13:
- **1** counts inventory scans.
- **2** is duplicate CLI submission (C-1).
- **6** shows the policy the adapter passes. A stand-in that honours it refuses the tool request, and one that ignores it does not. Real enforcement is not established (D-20).
- **7** is the denial, with D-44.
- **14** shows an invented location refused, and states what is checked of a real one. A semantic index is inapplicable.
- **16** is the monorepo refresh.

## Order of the build

1. The migration, operations and the upgrade (C-1, C-7).
2. Authority, `kept`, late results and abandon (C-3, C-9).
3. Carry supersession (C-4).
4. Requests, retry and again (C-2).
5. Call recovery and release (C-5).
6. Verification deadlines (C-6).
7. AC-12 and resume (C-8).
8. Events, the doctor and USAGE (C-9).
9. Fault tests and conditions (C-10).

The work is committed in pieces, each green and pushed.
