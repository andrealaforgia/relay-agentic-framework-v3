# Relay Ingest, slice I-10: distributed reliability (design, version 2)

Provenance: written by Claude (Opus 5.5) on 2026-12-07 for review by Astra (gpt-6.2-astra via Codex). Round two of at most three for this slice's design (D-8), in reply to `round-1-astra-design-review.md`. Stand-ins only (D-20).

Version 1 stands where this does not change it. Every finding is taken.

## Decisions

**D-41 (proposed). Ingest stays a CLI process's work, a departure from section 9 recorded as one.**

What D-41 replaces of section 9:
- **"Emissions … via the existing outbox"** becomes "written to the ledger in the transaction of the state they record". Nothing consumes them.
- **"Idempotently handle redelivery"** becomes "a logical operation is done once, however many commands ask for it".
- **"Store large artefacts outside Redis"** is met already: packages and replies are files referenced by digest.

Condition 2 is exercised as duplicate CLI submission, and the test says so in its name.

**A logical operation has a durable identity before its first admission (I-10.1).**
- Discovery gets an operation per run, stage and component.
- A review keeps the attempt it already has.
- A refresh keeps its plan operation.
- A verification is a request with an identity.

Admission is bound to the operation in the admitting transaction. A second admission of an operation that is owed by a call not yet ended is refused, before packaging. An operation that ended is not admitted again unless the command names it again explicitly: `--again` for discovery, or a new request identity for a verification. An intentional second run of the same command therefore stays possible.

**D-42 (revised). Authority and recovery are separate rules (I-10.2).**
- **Authority.**
  - A reply is authoritative only if it was made durable (`returned`) under a valid lease: the owner token matches, and the database clock is at or before `gives_up_at`.
  - A reply that arrives after expiry, even from a caller still holding its lock, is kept as the attempt's evidence and has no effect.
  - A reply durably returned under a valid lease is applied later by anyone, if its operation is still owed.
- **Recovery.** A call past its deadline whose lock is not held is marked `uncertain` by whoever recovers it.
- **Late results.** A caller returning after another process took the call still has its result kept. It goes into `ingest_call_late_results`, which records the call, the token that wrote it, the digest and reference of the reply, and when it was written. It settles nothing, and the doctor and `status` show it. The original caller's fenced write still fails. Only this insert, which needs no ownership, succeeds.

Tests, on one run with no refresh:
- returned before expiry, then applied after it: authoritative;
- returned after expiry with the lock still held: kept, no effect;
- returned after recovery took the call: a late result, with no effect.

**D-43 (proposed). Cross-host expiry establishes nothing about the provider (I-10.3).** A foreign call past its deadline becomes `uncertain`, and it keeps blocking the run's next admission while `provider_ended_at` is null. That is deliberate: its provider may still be spending.
- **The owner host returns.** Its next ingest command reconciles: it sees its own process group, ends it if it is alive, and records `provider_ended_at`.
- **The owner host never returns.** The run stays blocked, and the doctor says: "call C of run R, owned by host H, is past its deadline and its provider's end is not known. On H, `relay ingest discover --finish --run R` settles it. If H is gone for good, `relay ingest release C`, with the passphrase, records that you say its provider has ended."
- **Release** is the Product Owner's decision, recorded with who and why. It never counts a cost as known.

Verification is the same. Expiry keeps the engine identity, the grant use consumed and the cleanup debt until the owning engine can be inspected. The grace stays as it is.

Tests:
- expiry during staging, and expiry after the subject started;
- then restoring access to the engine (the stand-in engine made reachable again);
- one settlement in each case.

**D-44 (proposed). Section 13 condition 7's "logs the attempt" is not met, and this slice does not claim it (I-10.7).** I-5 left trusted logging of a denied attempt open. The sandbox denies by construction: there is no network, and no secret is mounted. Relay cannot log an attempt that the engine does not report to it. The test shows the denial, and USAGE says the attempt is not logged.

## The design, as changed

**R-1 (revised). Authority is judged against the operation (I-10.4).**
- In its transaction, under the ingest lock, `apply` checks that the call's operation is still owed and bound to this call. The operation is a discovery operation not yet ended, a review attempt still owed, or a refresh operation still `planned` and bound to this call.
- It also checks that the lease rule held when the reply was returned. Being the project's latest run is not part of the test.
- Where both hold, the reply is applied.
- Otherwise the call ends in a new state, `kept`. The receipt names the attempt, its pinned inputs (the run, snapshot and package digest), the retained reply's reference, the accounting, and why it had no effect.

Every consumer treats `kept` as no completion:
- a refresh operation stays owed;
- a review item is not settled;
- analysed scope does not count it;
- a verification execution that ends `kept` earns no baseline.

Tests cover each consumer.

**R-3 (revised). AC-12 (I-10.5).**
- **The account of work.** A run has a durable record of its work by stage and component: `analysed` (an authoritative applied call whose scope was that component), `owed`, or `refused` (with the refusal). Recorded separately from that are files supplied incidentally to another component's call, inventory gaps by scope and reason, and an unlisted directory by its scope alone.
- **The cost-cap test.**
  - The call allowance is above one.
  - The first stand-in's call is for component A, and its package includes a file of component B. It returns known usage that reaches the cost cap.
  - The second admission is refused, and the second provider never starts.
  - B's analysis is still owed.
  - The report shows A analysed, B's shared file as supplied incidentally, and B owed.
- **Ordinary resume.**
  - After `relay ingest limit` with the passphrase, `relay ingest resume RUN` on a published run continues discovery. Each invocation makes one call, for the first owed operation.
  - It finds B and leaves A's receipt and charge alone.
  - Today that command resumes only the inventory's publication, so this is new behaviour, said in USAGE.

**R-5 and R-6 (revised). Abrupt loss on both sides of the durable reply (I-10.6).**
- **The harness.** A stand-in provider can be made to pause at a named point, through a variable set only by the test. The test starts the CLI as a real process, waits for the pause, and sends `SIGKILL`.
- **Killed after launch, before the reply is durable.** The admission and the charge are kept, recovery reports the call `uncertain`, and nothing relaunches it by itself.
- **Killed after the reply commits, before application.** Recovery applies exactly one receipt, once.
- **A refresh killed on each side of the atomic binding** between operation and call. Before it, the operation is still owed with no call. After it, the operation is bound to a call that recovery settles.
- **Duplicate submission (I-10.1).** Two processes submit the same discovery operation before either launches, and one is refused. The operation is submitted again after it commits, and is refused without `--again`. The result is one launch, one allowance draw and one set of findings.
- The `BaseException` hold tests of version 1 stay, for the rollback paths.

**R-7 (revised). The conditions (I-10.6, I-10.7).**
- **Condition 1.** The test counts inventory scans by the classifier's walk, not by every Git read.
- **Condition 14.** Relay has no semantic index, and this is recorded as inapplicable. The test gives the stand-in irrelevant material, and shows that a citation of an invented location is refused. For a real location, it shows exactly what Relay checked: the path was given, the content identity matched, and the lines exist. It also states that whether the conclusion follows is not checked.
- **Condition 6.** The real adapter's tool policy, with a stand-in executable that tries a harmless write outside `.relay`. The write is refused by the policy, and the file does not exist afterwards.
- **Condition 7.** The denial is tested and the missing logging is stated (D-44).

**R-8 (revised). Each event marks a precise durable transition (I-10.8).**
- **`ingest.requested`** is emitted as a run's row is first recorded, once.
- **`ingest.failed`** is emitted only at a terminal transition that a run cannot leave. That is `relay ingest abandon RUN` (new: an operator's command, no passphrase, refused for a run whose theory is accepted), or `relay ingest forget` of a run that never had an accepted theory. A stop for budget, a grant, a question or a missing publication is not terminal, and emits nothing.
- **`ingest.completed`** keeps its present meaning, the inventory's publication, and USAGE maps it to section 9's `ingest.inventory.completed`. Theory acceptance is `ingest.theory.published`, which already exists.
- **`ingest.readiness.assessed`** carries the theory identity and the digest of the stored assessment, not the assessment itself.

The acceptance test stops for budget, resumes, publishes, and runs every command again. It then asserts the event identities and counts across the whole history, including no `ingest.failed`.

## Unchanged from version 1

- **R-4: the doctor's three checks.** Each also covers D-43's foreign calls and the late results.
- **Condition 16's monorepo test.**

## Questions for Astra

1. Is `kept`, as one new terminal state that every consumer reads as no completion, the right shape, or should authority be a flag on `applied`?
2. Does a discovery operation per run, stage and component fit, given that discovery today is one call per invocation with `--scope`?
3. Is `relay ingest release`, with the passphrase, acceptable as the only way to unblock a run whose owner host is gone?

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for slice I-10's design).
