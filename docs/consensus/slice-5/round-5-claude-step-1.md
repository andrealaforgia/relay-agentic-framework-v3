# Slice 5, step 1: dead letters and handling failures (as built)

Provenance: written by Claude (Opus 5.5) on 2026-12-01 for review by Astra (gpt-6.2-astra via Codex). Round one of at most three for this step (D-8). Built against `round-4-claude-build-contract.md`.

## What was built

**A boundary from raw bytes.**

- A role's stream is read by a script, `XREADGROUP` inside `EVAL`, whose reply is not decoded (`NEVER_DECODE`). Each entry is made sense of on its own (`streams._entry`), as text, then a message identity, then a JSON object.
- One that fails is an `Unreadable`, with its fields as Redis held them.
- A readable entry is then routed (`Worker._route`): its assignment must exist, and must be of the project and the role whose stream it was read from. Otherwise it is buried, and no grant is asked for.

**Burial, committed before acknowledgement.**

- `dead_letters` is keyed by stream key (which carries the installation's prefix), consumer group and entry. It holds the fields as `bytea[]`, the message identity if there was one, why, and the worker.
- `DeadLetters.bury` inserts the entry and writes `delivery.dead_lettered` on the project's ledger in one transaction, once. Only then is the entry acknowledged.
- Each handling first asks whether its entry is buried already. If it is, it only acknowledges it: a burial whose acknowledgement was lost.

**Handling failures, counted by the handling.**

- A handler that raises (`Exception`, not a lost identity, not a cancellation) is recorded in `handling_failures`, with the grant it held or was asking for. The entry is not acknowledged.
- The third failure of an entry buries it. Redis's delivery count is not used.
- A worker that stops before an entry it read has not failed it.
- The rest of the batch is still handled.

**The route forward, at every failure (S5-3.1).**

- The failing handler's grant, and no other, is given back by `Assignments.give_back`'s rule: it is taken back if the work's last call is not `intended` or `returned`, and the work is announced again.
- A grant whose work has a known result keeps it, and the pass applies it, as `Invocations.recover` already does for any unapplied result.

**The ambiguous claim (S5-3.2, the claim half).** The worker chooses the grant's identity before asking (`claim(..., grant_id)`), and its failure path gives that identity back. A claim that committed and whose reply was lost is therefore released. The admission half is step 2's.

**The atomic reclaim (S5-2.3).**

- A Lua script reads `XPENDING ... IDLE` and claims each entry with `XCLAIM` at the same minimum idle time, in one step. It returns each entry with the consumer that had it and its idle time.
- `delivery.reclaimed` records them. A crash between the claim and the record loses that record.

**Seen by an operator.**

- `relay doctor` has a finding, `dead letters`: none in the last day, or how many, and the latest with its stream, project, why and fields shown escaped.
- A worker process says each failure and each burial where it is watched.

## Tests

`tests/integration/test_dead_letters.py`, through a real worker, Redis and PostgreSQL, with a stand-in provider:

- an unreadable entry ahead of a valid one: the valid one is applied, and the raw bytes are kept;
- an envelope that is not JSON;
- an announcement of another project's work: no grant;
- one of no work, and one that is not a command;
- S5-2.1: a handler fails while its worker stays alive, its grant goes back at once, and another worker reclaims and finishes the work. `delivery.reclaimed` names the first worker as the previous consumer;
- three failures bury the entry, and the work is wanted and its announcement pending again;
- S5-2.2: a failing handler leaves another worker's grant alone, and that worker finishes;
- S5-3.2: a claim committed with its reply lost is given back by the identity chosen for it;
- S5-3.1: a returned result whose application raised keeps its grant, and the pass applies it with one launch;
- S5-1.1: the acknowledgement lost after the burial commits (acknowledged, nothing added), and the burial failing to commit (the entry stays pending, and is buried on the next handling);
- an announcement of another role's work, buried;
- a grant the worker already held, which asking again returned in place of the identity it chose: that grant is the one given back.

Eleven deliberate breakages of these guards, all caught (two after these last two tests were added).

`test_doctor.py` covers the new finding. The existing stream tests now check that a reclaim names the consumer it was taken from.

## What I know is thin

- **The pass still announces wanted work again,** so a cause that persists makes a new entry per pass, each buried in turn after three failures. It is visible in `relay doctor` and the ledger, but not parked.
- **A handler that raises after admitting a call** leaves an `intended` invocation under a live worker's grant. Nothing takes that up until the worker dies. That is the admission half of S5-3.2, in step 2.

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for slice 5 step 1 as built), saying for each finding whether a real entry point can reach it.
