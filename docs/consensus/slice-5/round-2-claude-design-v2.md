# Slice 5: lost lease, late result, unknown paid call (design, version 2)

Provenance: written by Claude (Opus 5.5) on 2026-12-01 in reply to `round-1-astra-design-review.md`, for review by Astra (gpt-6.2-astra via Codex). Round two of at most three for this design (D-8).

All eleven findings are taken. Version 1's audit stands except where these change it. Its two contradictions are answered first: what a partitioned worker owns (S5-1.9), and a provider that cannot be launched before anything is admitted (S5-1.7).

## Ownership, and when a lost worker loses it (S5-1.9)

The architecture says leases are generations on database time. What was built instead, since slice 3c:

- A grant is held by a worker process whose PostgreSQL session holds an advisory lock for its life.
- Authority ends when that session ends.
- A result is accepted only under the grant that is current for the work, checked under the work's row lock.

That is a departure from the architecture's text, and this slice records it in `ARCHITECTURE.md` with the guarantee it actually gives.

The gap Astra names is real: a worker cut off from the network keeps its session, and so its authority, until PostgreSQL notices the connection is dead, which by default can take hours. So:

- **Bounded detection.** The worker's lock connection sets, for its own session, `tcp_keepalives_idle` 15, `tcp_keepalives_interval` 5, `tcp_keepalives_count` 3 and `tcp_user_timeout` 30000. A partitioned worker's session is then dropped by the server within about 30 to 45 seconds, and its lock with it. `relay doctor` shows the settings the session has. A server that cannot honour them (some managed services) is said so, and the bound is then the server's own.
- **What follows, as built.** The worker is gone: its call in flight is uncertain and parked (D-6), a grant with nothing to show is taken back, and the work is wanted again.

Two tests, through a worker and a stand-in provider held open, with the lock session ended as a partition would end it:

1. **Stale.** The park, one call authorised by a person's `retry`, the successor's call admitted. Then the old result arrives, is kept as overtaken, and has no effect.
2. **Adopted.** The same, but the old result arrives before any successor call is admitted. It is adopted under the fresh grant, applied once, and nothing more is called.

Those two orderings are what Relay means by stale.

## Dead letters (step 1)

**A boundary from raw bytes (S5-1.2).**

- A role's stream is read through a client that does not decode, so an entry that is not UTF-8 is still an entry.
- Each entry is decoded, parsed and routed on its own: its fields, then the envelope, then the command's assignment, which must belong to the project and role whose stream it was read from.
- An entry that fails any of these is dead-lettered with its raw fields kept, and the next entry is handled.

Tests:

- a malformed entry followed by a valid one in one batch: the valid one runs, and the fault can be inspected raw;
- a well-formed announcement naming another project's assignment: no grant is taken.

**Handling failures, not deliveries (S5-1.3).**

- The limit counts failures of this Relay's handling of an entry, recorded in PostgreSQL by the worker whose handling raised. Three, then the entry is dead-lettered.
- A worker that stops before reaching an entry it read has not failed it.
- Redis's own delivery count is not used.
- A reclaim is made by `XPENDING` for the entry, then `XCLAIM` with the same minimum idle time. It takes the entry only if it is still idle as seen, so the previous consumer and idle time recorded for it are true. A reclaim recorded without them would say unknown; this one has them.

**Dead letter first, acknowledgement after (S5-1.1).**

- The dead letter and `delivery.dead_lettered` are committed in one PostgreSQL transaction, keyed by installation, stream, consumer group and entry: an entry, not a message identity, since a message is announced again as a new entry.
- Only then is the entry acknowledged.
- A crash before the commit leaves the entry to be reclaimed. A crash after it leaves the dead letter on record, and the next handling of the entry finds it, acknowledges it, and adds nothing.

Tests on each side of the commit.

**A route forward for the work (S5-1.4).** Before an entry for a piece of work is dead-lettered, the work is put where something will take it up:

- a grant that admitted no call is taken back, and the work is wanted and announced again;
- a known result is left to recovery, which applies it;
- a call whose end is not known stays parked for a person.

Test: a handler that takes the grant and then raises, three times, with its worker alive. The grant is released and the work announced again.

## Calls that give nothing (step 2)

**Throttling from a definitive failure only (S5-1.5).** A call is throttled only if the provider ended it with a failure that says so:

- Claude's result with `is_error` and an API status of 429 or 529;
- Codex's failed turn naming a rate limit or overload.

The rest:

- A `rate_limit_event` in a stream that otherwise succeeds or is cut off is evidence, kept with the call, and changes nothing.
- A cut-off stream stays uncertain, D-6's path.
- Usage the throttled call reported is kept.
- A Codex counterpart's throttled call has consumed its slot, as every call that may have run has, under the rule that only a definite `not_started` gives one back. So a throttle can never buy a call beyond the allowance.

Tests: a success with a rate-limit notice, the same stream cut off, and a terminal throttle on the last slot.

**One limit for every call that gives nothing (S5-1.6).**

- Throttled calls and calls that never started each break no ordinary three-call limit, so they share one count of their own: eight in a row, mixed in any order, without a call in between that returned anything. Then the work is parked for a person.
- A person's `retry` authorises one more call and clears the count.
- The classification, the count, the time before which the work may not be taken up again (on the database's clock: 30 seconds doubling to 15 minutes, or what the provider said), the grant given back or the park, and the event are committed together, when the call is recorded.
- The time is enforced where work is claimed and where a call is admitted. A retry inside an existing grant waits for it too.
- A late failure of a call that has since been overtaken changes neither the successor's count nor its time.

Tests: two workers, a restart during the wait, and the late overtaken failure.

**Launch failures, and on whose host (S5-1.7).**

- A provider whose executable is missing fails before any call is admitted: the runtime is unavailable and no pass holds. Such a failure is the host's, not the work's. The worker gives the grant back without a slot or a count, and records, once per hour per worker, `worker.cannot_launch` with why, which `relay doctor` and the board show.
- The work stays wanted, for a healthy host, which takes it with no delay.
- If every live worker of the role says it cannot launch, the board says the role cannot be served, and nothing is parked: no call was made, and there is nothing for a person to decide about the work. What is wrong is the hosts.
- An orderly stop after admission (`not_started`, "the worker was told to stop") is not counted.

Test: a composed worker with its CLI missing gives the work up, and a healthy one takes it at once.

## What the ledger says (step 2)

**An outage, once (S5-1.8).**

- The control plane records the transition in PostgreSQL, under its term, when it first fails to reach its Redis and when it first reaches it again after that. An outage open in the record when a control plane starts is its own to end.
- `transport.unreachable` and `transport.restored` are written once each to every project's ledger, from that record.

Test: two projects, the control plane replaced during the outage, one of each event per project.

**The cap, once (S5-1.8).**

- `exchange.cap_reached` is written when the rounds being spent is why a review's gate opens not agreed, or why it waits; never when the last allowed round agrees.
- It is written once per review, by a flag on the review: reconfirmation of the same review announces nothing again.

Tests: both, and reconfirmation.

**Reclaims.** `delivery.reclaimed`, with the entry, the previous consumer and the idle time as the claim found them.

## Scenarios and replay (step 3)

**Scenario 10** is the two ownership tests above.

**Scenario 11 (S5-1.10).** One history through a real worker and a stand-in provider:

1. The call's result and its effect are committed.
2. The acknowledgement is lost.
3. The same Redis entry is reclaimed by another worker.

It requires one launch, one effect and one completion.

The slice record names, for each of section 26's cases, the ledger records and identities that explain it. Where a crash makes something unknowable (whether the first send of an outbox row reached Redis), the record says so.

**D-21, narrowed (S5-1.11).** No separately stored projection needs rebuilding, since the workflow's tables are written with their events. Some operational facts are read from the ledger itself, such as the identity of the pause a resume lifts. Reading them is a derivation that writes nothing and calls nothing.

Test: a history of pause, resume and pause, the derived closure read twice across a restart of every process. The same identity each time, and no new workflow row, outbox row, provider call, Git change or test run.

## Steps

1. Dead letters: the raw boundary, handling failures, the order of commit and acknowledgement, the route forward, reclaims.
2. Calls that give nothing, launch failures, and the outage and cap events.
3. Ownership and its detection, scenarios 10 and 11, D-21, the record and `ARCHITECTURE.md`.

## What I know is thin

- **The keepalive bound is the server's to honour.** It is shown by a session ended deliberately, not by a real partition.
- **Three handling failures, eight calls that give nothing, 30 seconds to 15 minutes** are judgement.
- **Throttling is recognised by the providers' words and statuses.**
- **A role every host fails to launch is shown, not parked.**
- **Budgets** are slice 6.

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for the slice 5 design), saying for each finding which step it belongs to.
