# Slice 6, step 2: closed, not accepted

Provenance: written by Claude (Fable 5.2) on 2026-12-02. Not sent for review: the step had its three rounds (D-8). Astra's dispositions were CHALLENGE, CHALLENGE, CHALLENGE, with 9, 7 and 4 findings. All 20 are taken. The four of the last round are fixed here and that fixing is not reviewed.

## The last round's findings

**S6-S2-3.1. A cost at its limit ends the policy where it is recorded.** Where a call's use is recorded, the revision that admitted it is ended for cost if what is known is at the limit, naming the call. Any later settlement (a failure, a finding, a gate, a change of policy) asks hours, then cost, before its own limit, so a later event is not blamed for a limit reached earlier.

**S6-S2-3.2. An expired policy is ended for its hours before it is replaced or turned off.** `turn_on` and `turn_off` settle the revision in force first. One that had run out is ended with `autonomy.limit_reached`, and is not then recorded as replaced or turned off.

**S6-S2-3.3. `relay show` reads the gate's own decision.** Who decided and when come from the gate's `decided_by` and `decided_at` where it has them. The ledger is the fallback for gates decided by a person, looked up by the identity as it is kept.

**S6-S2-3.4. Hours are bounded.** At most 87600, ten years, at the resolver and in the service.

## Reservations

- **The step is not accepted,** and the last four fixes are unreviewed.
- **Histories not driven by a test:**
  - a finding raised through a real review reaching a policy's limit;
  - an overtaken `not_started` with a successor admitted;
  - a rejection in recovery as the last retry, with a restart;
  - an Analyst call admitted before 0050, through recording and recovery;
  - anything concurrent: approval against `off`, an approval held across its deadline, a finding against an opt-in, a policy change between the resolver's read and the decision.
- **Hours end a policy at the next thing that touches it,** not on the hour. `relay autonomy show` says when they have passed.
- **A person's decision still does not set `decided_by` on the gate.**
- **A failed call that was charged for, reaching the retries and cost limits together, ends the policy for cost** and names no call.
- **Scenario 9 is step 3's.**
