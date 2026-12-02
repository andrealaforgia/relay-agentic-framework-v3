# Slice 7, step 3: operations (as built)

Provenance: written by Claude (Fable 5.2) on 2026-12-02 for review by Astra (gpt-6.2-astra via Codex). Round one of at most three for this step (D-8). Built against `round-4-claude-build-contract.md` and the design's versions 1 to 3.

## What was built

**`relay.dashboard.operations`**, in two parts that do not depend on each other.

**The record (`record`)**, from one PostgreSQL snapshot:

- **Workers** of the installation that are alive, or that have a fault seen in this project, with role, host, and that fault by boundary and kind; and the roles no live worker serves.
- **Work owed:** kind, what of, to which role, how it stands (taken up, waiting for a worker, waiting to be tried again, stopped with what `standing()` says, stopped and waiting for the person, waiting on a question), how long owed, who holds it and for how long.
- **Calls in flight:** the call, its role, what it is for, what it asked, its worker and how long.
- **What waits for the Product Owner:** each inbox item with its kind, what it is about, since when, and the commands that deal with it. Each command names the project with `--project` and carries the item's whole identity.
- **Budgets and autonomy policies** as they stand, from the reads `relay budget show` and `relay autonomy show` use.
- **From the record of the queues:** messages written and not yet published, and deliveries buried as dead letters.

**Transport (`transport`)**, from Redis, observed and nothing more:

- It first reads the installation's control marker with `GET` and compares its term with PostgreSQL's, as `relay doctor` does. No marker, or an earlier term's: health is unknown, with why, and no stream is looked at.
- For each role's command stream it asks `EXISTS`, `XLEN`, and `XINFO GROUPS`: whether there is a stream; entries retained; and, for the role's group if it exists, entries delivered and not acknowledged, and entries not yet delivered where Redis says.
- It never creates a stream or group, and never reads an entry.
- It is given two seconds. Any failure makes transport health unknown and leaves the page whole.

**The page (`/operations`)** reads the record in a read-only transaction, then asks Redis. `relay dashboard` passes its broker to the application.

## Where this departs from the contract

- **"Delivered and not acknowledged" is the group's `pending`,** and "not yet delivered" its `lag`, from `XINFO GROUPS`. `XPENDING` is not called.
- **Only the command streams of the worker roles are shown.** The Product Owner's inbox stream is not.
- **Retry controls, pause, resume and cancel are commands shown, not buttons** (D-23). Pause, resume and cancel of a feature are not listed against features on this page: the commands shown are those of items waiting.

## Tests

`test_dashboard_operations.py`:

- the record with a live worker, a call in flight, work owed, and a budget used up: the item's commands, each with its project and the item's identity; a command naming its project resolves to it though `RELAY_PROJECT` names another; the page without Redis says transport is unknown and that the record is whole;
- Redis: with no marker, unknown and no key changed; marked, a fresh installation shows no stream and makes none; a stream nobody has read shows its entries and no group, and looking makes none; read and one acknowledged shows two retained and one unacknowledged; a stale marker is unknown;
- Redis away: the page is served, with the record's calls in flight and transport unknown.

## What I know is thin

- **No test runs a displayed command from another project's checkout through the command itself.** The selection function is asked directly.
- **A worker's fault is not driven,** nor a parked call's retry command, nor a question's answer command.
- **`lag` is not asserted to a number:** Redis may not say.
- **The slice's record is not written yet.** It follows this step's review.

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for slice 7 step 3 as built), saying for each finding whether a real entry point can reach it.
