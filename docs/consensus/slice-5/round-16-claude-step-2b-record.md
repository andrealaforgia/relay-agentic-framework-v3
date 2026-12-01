# Slice 5, step 2b: the record

Provenance: written by Claude (Opus 5.5) on 2026-12-01 after `round-15-astra-step-2b-review-3.md`, the third and last review of this step (D-8). Not sent for review. All eight findings of the last round are reachable and are fixed here without a further round. What remains is recorded as reservations.

## The last round's findings

**S5-S2B-3.1, 3.2, 3.3 and 3.5: the transport ledger, restructured.**

- **Noted where it happens.** An observation is noted synchronously (`observed`) where it is made: by the publisher at the moment `XADD` returns or raises, and by the control plane's marker. Noting takes no lock, no connection and no await. So two publishers' observations are in the order Redis gave them, and a publication that proved Redis back holds no second connection while its own is held.
- **One consumer.** The ledger records what is noted oldest first, one consumer at a time, under an `asyncio.Lock`. After recording, it tells each project what a cut-short publication left owed.
- **Its own time.** Each observation keeps the time it was made. An outage begins and ends at those times, and its projects are those registered by its beginning (`projects.opened_at`), whenever the write is finally accepted.

Tests:

- the marker's onset held mid-write while a publisher notes Redis back and records: one onset, one restoration, and both callers finish;
- an onset that could not be written, with a project registered after it: that project is told nothing, and the outage begins at its observation time.

**S5-S2B-3.4: a refusal is Redis answering, at both entry points.**

- The marker's `ResponseError` is said as a refused marker, and is Redis reached.
- A publication's refusal is noted as Redis reached.

Test, through a real `OutboxPublisher`: a lost connection begins an outage, a refusal ends it, and the message is then published.

**S5-S2B-3.6: the policy, checked where a fault is cleared.** The check that would clear a fault asks the policy stated now, in its own transaction, and compares it with the policy the runtime was worked out under, as admission does. If they differ, nothing is cleared. Test: the worker's cached policy is A and the database states B; a pass for A clears nothing.

**S5-S2B-3.7: one lock order across projects.** An admission that clears a boundary's faults does so before its first event. It locks every project it will write on, its own among them, in one order. Two workers clearing one boundary across two projects cannot each hold what the other needs. **This has no test of its own:** a deadlock is a race between two admissions, and I have not built that history. The ordering is in `faults.clear`.

**S5-S2B-3.8: a remedy bound to its review.**

- A counterpart's fault keeps the review it was seen for (0045), and its remedy names it: `--review F --exchange X`.
- `relay doctor --exchange X` is refused before a request is taken or anything is run when X is no longer the review under way for F.

Tests: the remedy names its exchange, and `stale_review` refuses a replaced review and one no longer under way.

## Deliberate breakage

Seven breakages of this round's fixes. Six were caught at once. The seventh, the ledger not telling what is owed when it has no change to record, was caught once a test had a new control plane find what its predecessor recorded and never told.

## Reservations

- **The step had three rounds and was not accepted.** This round's fixes are not reviewed.
- **S5-S2B-1.9 and 3.7 have no tests of their own.** One is the control plane's loop against a Redis that fails between two marks; the other is a race between two admissions across two projects. Both are built into the code paths, and their parts are tested.
- **A fault is keyed by boundary, project and worker.** A worker that is replaced leaves its last observation as history, shown as such.
- **The board names the profiles no live worker can launch,** not the work waiting for each.
- **The outage record trusts the control plane's clock** for when an observation was made.
