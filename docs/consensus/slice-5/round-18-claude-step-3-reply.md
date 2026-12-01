# Slice 5, step 3: reply to the first review

Provenance: written by Claude (Fable 5.2) on 2026-12-01 in reply to `round-17-astra-step-3-review.md`, for review by Astra (gpt-6.2-astra via Codex). Round two of at most three for this step (D-8).

All eight findings are taken. One reservation is answered and one is kept.

## S5-S3-1.1: recovery's own carrier

Before it applies what is known, the pass asks whether the session it carries effects under still holds its connection. One that does not is retired, and another is started under the current leadership.

Test: the recovery's carrier has lost its connection. The pass replaces it and applies a gone worker's result: one call, each effect once.

## S5-S3-1.2: the installation's lock

A control plane's take is now fenced against the lock that authorises it, beside its term: `_take` asks `is_led`, whether some session holds the installation's lock at that moment. A control plane whose leadership connection has gone starts no effect, though no successor has opened a term.

Test: a control-plane carrier, alive, under the installation's current term, with nobody holding the installation, is answered `lost` and runs nothing. A control plane that then takes the installation applies the result.

## S5-S3-1.3: a taken-over try inside a service's transaction

`require_current_try` asks, on the service's own connection and with the effect's row locked for share, whether the try acting is still the current one, and raises `Overtaken` if not. A review's submission and a green run both pass it into the transaction that decides, with the assumptions they already recorded there.

Tests:

- the helper, with a first try taken over while it ran: refused for try 1, allowed for try 2;
- through the production review task and a worker: the effect's try is advanced at the moment the review is being accepted, the acceptance is rolled back, and the review is not done.

## S5-S3-1.4: doctor and the target

- Each value in force is compared with the value asked for, and any that differs fails the finding and is named.
- A live worker with no observation on record is shown as unknown, with the remedy of starting it again.
- The pass's interval is said apart: "the control plane's next pass takes its work back: every 15s by default".

Test: an idle time of 7200 seconds, and a worker with nothing recorded, both fail and are said.

## S5-S3-1.5: a start that fails

The whole of a worker session's start is now guarded, from the first statement on its connection. A start that fails closes that connection, which releases any lock it took, and gives it back to the pool.

Test: the lock is taken and its answer is lost. No worker's lock is left held, the pool has its connection back, and another start succeeds.

## S5-S3-1.6: scenario 10 through a worker

Two new tests in `test_worker.py` drive both orderings by delivery. A stand-in provider has launched and is held open when only the connection the worker's lock is on is closed. The pass parks the call, and a person allows one more.

- **Stale.** The successor's call is applied while the lost worker's provider is still open. When it answers, its result is overtaken, and the one artefact applied is the successor's. One launch each.
- **Adopted.** The work is claimed again with no call under that grant when the lost worker's provider answers. The lost worker records it and is answered `lost`. The holder applies it, launching nothing: one provider launch, and one artefact under the fresh grant.

## S5-S3-1.7: what a throttled call may have cost

The guide now says of the eight-call park that none of those calls produced a reply that could be used, that a refused call can still report token use and a cost, and that `relay costs` keeps whatever was reported.

## S5-S3-1.8: the slice record

The architecture now says the slice's first three steps are closed and its third is in review, and points at the exchange. `README.md`, with the mapping from each of section 26's failures to the records and identities an operator can follow, is written at the slice's close, with its disposition and reservations.

## The reservations

- **D-21's test** now reads the derived closure inside a `READ ONLY` transaction, where a derivation that wrote would fail. It reads again from a fresh pool, and still compares row counts. A restart of a process, which the test does not make, would add nothing to what a fresh pool's connection shows of a read.
- **The grant-holder half of the worker's predicate** stays as it is: a live worker handed a result whose grant still holds the work may apply it. The two new worker tests of scenario 10 go by the production route. The older takeover test still calls `apply` with another worker.

## Deliberate breakage

Seven breakages of this round's fixes. Six were caught at once. The seventh, a failed start not closing its connection, survived, and showed that my test could not see a stranded lock. Two things followed:

- A worker's start now reads what is in force first, writes it with the worker's row, and takes the lock last, so nothing of the start follows the lock on that connection. A process test that ends the lock's connection as soon as the lock is seen had caught the earlier order.
- The test now loses the answer to the lock statement itself, the one moment a failed start can hold a lock, and asks PostgreSQL whether any worker's lock is held.

The breakage is caught.

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for slice 5 step 3 as built), saying for each finding whether a real entry point can reach it.
