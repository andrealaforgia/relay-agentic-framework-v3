# Slice 5, step 2a: the record

Provenance: written by Claude (Opus 5.5) on 2026-12-01 after `round-11-astra-step-2a-review-3.md`, the third and last review of this step (D-8). Not sent for review. What a real entry point can reach is fixed here without a further round; the rest is recorded as reservations.

## The last round's findings

**S5-S2A-3.1: a late reply refused at application.** A late result keeps the call's retry authorisation whatever it is, a reply included, since the reply may yet be refused when applied. Test: a retry, then the first call's late reply, refused by the service and released by recovery. The retry's call is the second call, and its throttle parks the work again.

**S5-S2A-3.2: a newer decision.** A late result that gave nothing, of a call a person has already authorised a retry of, leaves that decision standing. It does not park the work again, and only a window the provider says is shut is kept shut. Test: a retry of a retry, then the second call's late throttle with a reset two hours away. The work is not parked, it waits two hours, and the next call is admitted as the newer retry's.

**S5-S2A-3.3: a holder that claimed first.** A late throttle reaches only a call parked as uncertain, and another worker holds that work only after a person's retry. So the branch of S5-S2A-3.2 is the one that meets it: it leaves the holder's grant alone and shuts the window to it, and its admission is refused until the reset. Test: after the retry, B claims; A's late refusal arrives; B still holds the work, and its admission is refused. A separate branch I had added for a holder without a retry could not be reached, and a breakage of it survived, so it is removed.

**S5-S2A-3.4: round two's database. Not fixed; a reservation.** No database that lasts ran the round-two `0039`. Of the fourteen schemas with a migration record on the local server, none has its checksum, and that build was never pushed. A database made by it cannot start this build. The mechanism to admit it (`SUPERSEDED`) would skip the stronger backfill, so I have not added it for a database that does not exist.

**S5-S2A-3.5: a retry not yet made, across the upgrade.** Migration 0041 restores, from the decision's `invocation.retry_authorised` event, the authorisation of a call that a late result cleared on the build before, if no call has been admitted since. Test: the marker is cleared and 0041 is run as written. The next admission is marked the retry's.

**S5-S2A-3.6: the oversized integer.** The range is checked first, by exact comparison: an integer too large for a float is out of it, and NaN is in no range. The test now uses `10**400` itself.

**S5-S2A-3.7: a stream that cannot be read on.** An `OSError` reading the Claude CLI's output ends the run as uncertain, with the reason, and keeps the limit notices read so far. Test: the pipe fails after the notice.

**S5-S2A-3.8: a refusal in double quotes.** Only what a diagnostic quotes singly or in backticks, its arguments, is set aside before reading. Double quotes hold a message passed on, which is read. Test: `upstream error: {"message":"You have hit your usage limit"}` is a throttle; the quoted model `'overloaded'` is not.

## Found by the full run of step 1

Step 1's worker made its dead-letter store from `invocations.pool`. A worker started with none, as the process test of a lost lock does, failed to start at all, and the full run on step 1's commit failed that test every time. The store is now made from the worker session's own pool. That is a fix to step 1, committed with this record, and the next full run covers both steps.

That run's one other failure, in the Codex boundary suite, passed when run on its own, and failed while my breakage runs loaded the machine.

## Deliberate breakage

Seven breakages of this round's fixes. Six were caught. The seventh, of the branch for a holder without a retry, survived because that branch could not be reached, and it was removed.

## Reservations

- **The step had three rounds and was not accepted.** This round's fixes are not reviewed.
- **S5-S2A-3.4,** above: a round-two database cannot start this build.
- **A reset kept from an earlier report of a call does not govern a later throttle of it.** Astra found no route that reports one call twice in that order, and neither did I.
- **The upgrade statements are tested as written,** on the histories they are for, not by running the migrations in turn from a database at 0038.
- **Throttling is recognised by the providers' statuses and words.**
- **Eight calls, and 30 seconds doubling to 15 minutes,** are judgement.
