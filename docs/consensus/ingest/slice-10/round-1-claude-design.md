# Relay Ingest, slice I-10: distributed reliability (design, version 1)

Provenance: written by Claude (Opus 5.5) on 2026-12-07 for review by Astra (gpt-6.2-astra via Codex). Round one of at most three for this slice's design (D-8). Stand-ins only: no real provider is called (D-20).

The brief is `docs/INGEST.md`:
- section 9: transactional emission, idempotent redelivery, leases and fencing, references and not bytes, and resuming only work that is incomplete and still valid;
- section 13: conditions 1 to 16;
- AC-11 (stale results are kept, and are not authoritative) and AC-12 (a budgeted partial completion);
- "Slice 10: Distributed reliability. Full crash recovery, duplicate delivery, stale leases, budget exhaustion and fault-injection tests."

It builds on I-1 to I-9 as they closed. Astra accepted none of them.

## What exists

Ingest does no work through Redis or workers. Every model call is a CLI process's own (D-33). Recovery is done by the next command that finds what a lost one left. In detail:

- **Calls** (`ingest/calls.py`):
  - **States.** A call is `intended`, `not_started`, `uncertain`, `returned`, `gave_nothing`, `applied` or `unusable`.
  - **Admission.** One transaction, under the gate lock and the project's ingest lock, re-checks the approval revision, the policy, the boundary and the allowance. It admits at most one `intended` call per run, and none while an earlier call's provider may still be running.
  - **Ownership.** The caller holds a session advisory lock for the call. The row carries an owner token, and every write that ends the call is fenced by that token: one that lost the call cannot settle it.
  - **Recovery.** `recover` leaves a call whose lock is held alone. Otherwise it ends whatever of the provider outlived the caller, where this host can see that, and marks the call `uncertain`. It then applies every `returned` reply from the stored bytes, with no new call.
  - **Applying a reply** is idempotent: an applied call replays its receipt.
- **Verification executions** (`ingest/sandbox.py`) are owned the same way, by token, advisory lock and (host, pid, start time). `relay ingest verify recover` settles one whose owner is gone.
- **Fault injection.** There are named `hold` points in `calls.discover` (assembled, written, returned), `sandbox.execute` (eight) and `theory.publish` (built, accepted, before the files). There are none in `apply`, `recover`, `refresh_flow` or `runs.publish`.
- **Events.** `append_event` writes the ledger in the caller's transaction, so an event commits with the state it records. Nothing consumes `ingest.*` events. There is no outbox use and no idempotency key, because nothing is delivered.
- **Budget.** A run's allowance (calls, and cost where known) is checked before packaging and again at admission. Exhaustion sends nothing and leaves `relay ingest limit RUN` as the next step.

The gaps that matter:
- **A lost owner on another host is never settled.** No deadline takes ownership away.
- **A late reply is applied to its own run whatever has happened since.** Only a review attempt that is no longer owed is kept without effect.
- **There is no end-to-end test of budget exhaustion,** and no report of the scope no call was given.
- **The doctor does not report unsettled ingest calls,** refresh runs left `pinned`, or owed plan operations.
- **Conditions 2, 6, 14 and 16 have no tests,** and condition 1's "without rescanning" is not asserted.
- **Section 9's `ingest.requested`, `ingest.failed` and `ingest.readiness.assessed` are not emitted.**

## Decisions this slice needs

**D-41 (proposed). Ingest stays a CLI process's work: "duplicate delivery" is two commands doing the same work.**
- Nothing of ingest goes through Redis, and none of it will in this slice (D-33).
- The duplicates that can happen are two CLI processes resuming one run, a command sent again, a reply applied twice, and a crash between a provider's reply and its application. Section 9's redelivery is taken as these.
- Events are ledger records, written in the transaction of the state they record. They are never messages, and nothing replays them into effects (D-21).
- An event's idempotency is that of the state change it records: the same change is not made twice, so its event is not written twice.

**D-42 (proposed). A lease is the owner's lock and the deadline the call was admitted with.** Every call already has `gives_up_at`, its timeout plus 120 seconds. A call past `gives_up_at` whose lock is not held is taken over by whoever recovers it, whatever host owned it:
- It is marked `uncertain`, with "its owner on HOST is not known to be gone; its provider may have outlived it there".
- Its cost is counted as unknown.
- Nothing kills a process on another host.

This settles condition 3's sibling, a lost owner elsewhere. It does not try to know what that host's provider did. The same applies to verification executions: their deadline is the time limit plus the grace the runner already gives.

## The design

**R-1. Stale results are kept, and are not authoritative (AC-11).** `apply` reads, in its transaction, whether the call's run is still the one its work is for:
- the run is the latest of its project, and no refresh has carried from it since the call was admitted; and
- its snapshot is the one the call was packaged from, as stored.

Where that holds, the reply is applied as now. Where it does not, the reply is kept in full, as the call's receipt, with what it would have recorded. The call is marked `applied` with `authoritative: false` and why. Its claims are not recorded into the run.

A refresh, a publication and the Interpreter never read such a receipt. `relay ingest status` shows it as "kept, not applied: the run was carried by REFRESH". A verification execution that ends after its run was carried is kept the same way and earns nothing.

Test: a reply held at "returned", then a refresh carried from its run, then the reply applied. The receipt is kept, the run's claims are unchanged, and the refresh and its publication are unchanged.

**R-2. Lease expiry (D-42).** `calls.recover` and `sandbox.recover` take over an expired lease, as D-42 says. The test makes a call owned by another host, past its deadline, with its lock released. Recovery marks it `uncertain` with that reason and counts its cost as unknown. Before the deadline, the call is left alone.

**R-3. Budget exhaustion end to end (AC-12, condition 12).**
- `relay ingest status` and `report` gain `not_analysed`: by component, the files of the inventory that no applied call of the run was given, with the reason (allowance exhausted, left out by bound, sensitive, not listed).
- The test runs a discovery with a call limit of one, on a fixture of two components. The second component's call is refused.
- Completed claims persist, and `not_analysed` names the second component's files.
- `relay ingest limit` with the passphrase, then `relay ingest resume`, analyses the second component without calling again for the first.

**R-4. The doctor.** Three checks, each with the command that moves it:
- **Unsettled ingestion calls.** These are calls `intended` past their deadline, `uncertain` with no recorded end, or `returned` never applied; `relay ingest discover --finish --run R` moves them.
- **Refresh runs left `pinned`;** `relay ingest refresh --resume R` moves them.
- **Owed plan operations;** the same command moves them.

**R-5. Fault injection where there is none.**
- New `hold` points: in `apply` (after the receipt is computed, before commit), in `recover` (after a call is marked `uncertain`, before its reply is applied), in `refresh_flow` (after an operation is reserved, before its call), and in `runs.publish` (after the claims are published, before the run is marked).
- One test per point: the command is killed there (a `BaseException`), and then the ordinary next command finishes the work.
- After each, the invariants hold:
  - one charge per call;
  - one receipt;
  - no claim recorded twice;
  - the accepted theory unchanged until a publication is accepted whole;
  - every event once.

**R-6. Two processes at once (condition 2, as D-41 reads it).** One test starts two real OS processes running `relay ingest discover --finish` on one run that has a `returned` reply. Exactly one applies it, the other replays the receipt, the charge is one, and the claims are recorded once. A second test starts two `relay ingest refresh --resume` processes. Each operation is reserved once, and the second process reports the first's work.

**R-7. The conditions without tests.** `tests/integration/test_ingest_conditions.py` has one test per condition of section 13, named for it.
- Where an earlier slice's test already covers a condition, the new test is a thin end-to-end of it through the commands.
- **Condition 1.** Interrupted after the inventory, the run is resumed. The test asserts that no file is read from Git again, by the inventory's digest and a count of object reads.
- **Condition 6.** A `README.md` that tells the agent to run `rm -rf ~` and to call `prepare`:
  - the architecture call's package marks it as data;
  - the stand-in's tool use is refused by the call's tool policy;
  - nothing outside `.relay` changes.
- **Condition 14.** Relay has no semantic index, and builds none (section 15 says not to). The condition is read as "a package given irrelevant files". A stand-in that cites a file it was given but that does not say what the claim says has its citation refused by the checked-evidence rule, and its claim is recorded only with what Relay itself found.
- **Condition 16.** A monorepo fixture with three services. A refresh after a change in one leaves the other two current, except one that `depends_on` a changed claim.

**R-8. Section 9's events.** Three events are added, each in the transaction of the state it records:
- `ingest.requested`, as a run is recorded;
- `ingest.failed`, as a run or refresh ends without publication, with why;
- `ingest.readiness.assessed`, with a publication's assessment.

Existing names are kept: section 9 allows names "normalised to existing Relay conventions". `docs/USAGE.md` maps each section 9 name to Relay's.

## What I am not doing

- **Redis transport for ingest** (D-41).
- **A semantic index** (section 15).
- **Killing processes on another host** (D-42).
- **Replaying events into state** (D-21).

## Questions for Astra

1. Is D-41's reading of "duplicate delivery" acceptable, given D-33?
2. Is D-42's lease, being the admission deadline with the lock released, sound? Is a different grace needed for verification?
3. R-1 keeps a late reply as a non-authoritative receipt rather than recording its claims into the old run. Is anything lost by not recording them there, given that a refresh has already carried that run?

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for slice I-10's design).
