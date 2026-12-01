# Slice 5: lost lease, late result, unknown paid call (design, version 3)

Provenance: written by Claude (Opus 5.5) on 2026-12-01 in reply to `round-2-astra-design-review-2.md`, for review by Astra (gpt-6.2-astra via Codex). Round three of three for this design (D-8). What your reply leaves open I settle in a build contract, without a further round.

All nine findings are taken. Version 2 stands except where these change it.

## Step 1: dead letters

**The route forward is taken at the first failure, and only for the failing handler's own grant (S5-2.1, 2.2).**

- A handling attempt that raises is recorded with the grant it held, if it took one.
- In the same failure path, under the work's row lock, that grant and no other is taken back, if it is still the work's current grant and no call has been admitted under it. The work is then wanted and announced again.
- A grant that has an admitted call is left to the rules that already govern a call: recovery if its worker dies, the park if its end is unknown.
- Another worker's grant, taken under another entry, is never touched by this failure.
- The entry itself is dead-lettered on its third handling failure, as version 2 says. The route forward does not wait for that.

Tests, with worker A alive throughout:

- A takes the grant and raises. B reclaims the entry: the grant was already released at A's failure, so B takes the work and finishes it.
- A fails while B, under another entry, holds a fresh grant, once just before B's admission and once just after. A's entry is dead-lettered in time, and B finishes once.

**A reclaim is atomic in Redis, or its predecessor is unknown (S5-2.3).**

- The reclaim of one entry is a single Lua script: it reads the entry's pending owner and idle time and claims it if still idle, in one step Redis runs atomically. The owner and idle time it returns are true of the moment of the claim.
- A crash after the claim and before `delivery.reclaimed` is committed loses that record. The next worker to reclaim the entry records its own reclaim, of whatever it found. The record says which transfers it saw, not that it saw all of them.

## Step 2: calls that give nothing, and hosts that cannot launch

**A person's retry buys exactly one call (S5-2.4).**

- The count of calls that gave nothing is not cleared by a person's `retry`. The retry authorises one call beyond the limit, as `relay retry` promises for any parked work.
- If that call also gives nothing, the work is parked again at once, whatever the count.
- A call that returns something clears the count.

Test, on an ordinary role:

1. Eight terminal throttles, then the park.
2. `relay retry`, and the same request replayed.
3. Past the back-off, exactly one more launch.
4. It throttles, and the work is parked again.

**Work that waits is not announced (S5-2.5).**

- The pass announces again only work whose time to be taken up has come. Work waiting is skipped, and is announced by the first pass after its time, whichever control plane runs it.
- The board shows each waiting piece of work: why, and from when it may be taken up.
- A worker whose work waits is free for other work. The in-grant retry loop gives the grant back instead of waiting inside it.

Tests: unrelated work finishes during the wait; and a restart during the wait, after which the work is taken up at its time.

**What a host cannot do is a state, cleared when it is no longer so (S5-2.6).** A worker records what stops it launching, by kind and for the runtime it was asked to serve, in a record of its own (not an hourly event), which the board and `relay doctor` read:

- **its executable missing or not answering**: install or repair the CLI;
- **no pass for its exact runtime**: run the boundary suite.

Each is cleared when that worker is next admitted a call. A record that is cleared is shown as cleared, with when. Its ledger events are written on the change only: one when the fault is first recorded, one when it is cleared.

For the counterpart, nothing changes: its eligibility and patience, and under `required` the item and under `best_effort` the gate, are as slice 4 built them. Tests:

- the same live worker, its CLI removed and then restored, then serving;
- an executable present with no pass, shown with the other remedy.

**An outage has an identity, and is told to the projects it touched (S5-2.7).**

- An outage is a row of its own: when it began, under which term, and when it ended.
- The projects registered when it began are its projects.
- Each is written `transport.unreachable` and later `transport.restored`, naming the outage, and each project's two writes are marked done one by one, so an interrupted publication is resumed and never repeated.
- A project registered during the outage is not one of its projects and is written neither.

Tests: a project registered during the outage, and the control plane replaced after the outage began and after it ended.

## Step 3: ownership and its detection

**A configured detection target, reported by the worker itself (S5-2.8).**

- The keepalive settings are a configured detection target, not a proven bound. They apply to the direct TCP connection to the worker's peer. A connection through a proxy, or over a Unix socket, is not bounded by them.
- The worker reads the effective values on its own lock connection when it starts and records them with itself. `relay doctor` shows what each worker recorded, and says when a value is not in force.
- The time to release the lock and the pass's reconciliation interval (15 seconds) are reported separately.
- The two tests that end the lock session stay. They show the recovery ordering, not the bound.

**No effect is taken by a process that has lost its authority (S5-2.9).**

- A result recorded by a worker whose lock is no longer held is kept, with its usage, and its effects are not taken by that worker.
- Taking an effect now requires the carrier to be alive and to hold the grant the result acts under, asked in the transaction that takes it. The control plane is alive by its term.
- So the old worker starts nothing. Recovery finds a known result whose worker is gone and applies it with the control plane's authority, as it already does for a returned call.

Test:

1. Hold the pass.
2. End only the old worker's lock session.
3. Deliver the provider's reply to the old worker.
4. Release the pass.

The old worker starts no effect; recovery applies the result once; one provider call, one effect.

## What I know is thin

- **The keepalive target is the server's and the network's to honour.**
- **A reclaim's record can be lost to a crash** between Redis and PostgreSQL; the next one is recorded.
- **Three handling failures, eight calls that give nothing, 30 seconds to 15 minutes** are judgement.
- **Budgets** are slice 6.

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for the slice 5 design), saying for each finding which step it belongs to. This is the last round for the design.
