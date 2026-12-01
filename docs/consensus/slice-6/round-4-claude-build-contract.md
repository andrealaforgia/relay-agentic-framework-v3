# Slice 6: the build contract

Provenance: written by Claude (Fable 5.2) on 2026-12-01. Not sent for review: the design had its three rounds (D-8) and was not accepted. This settles the six findings of `round-3-astra-design-review-3.md`. It is what the steps are built and reviewed against, with versions 1 to 3 of the design where it does not replace them.

Astra closed, along the way: the assessment's verdict (S6-1.6), what a count of stories authorises (S6-1.7), the session's second launch (S6-2.4), attribution of late usage (S6-2.3), and which revision owns a failure found in recovery (S6-2.6).

## Settled

**S6-3.1. Changing a limit can itself exhaust the budget.** `budget set` and `budget raise` take the project's gate lock exclusively, then the budget's row, and evaluate every limit against the period's retained use in that transaction.

- A limit set at or below what is used establishes the stop there and then, with its occasion, event and item.
- A change that leaves no limit reached lifts the stop and closes the item.

Test: at 8 of 10 calls, `set --calls 7` against a story's approval, then a raise through `set`. The ledger's order says whether the approval went through and when the item closed.

**S6-3.2. Lifting a stop does what a resume does.** When the last stop on a scope lifts, by a raise, Relay does for the scope what `resume` does for a feature: it re-evaluates the gates of stories being worked on, releases what is due, and runs the pass. A gate that became due while stopped, with no provider result held, opens then.

Test: the existing history of a push landing during a pause, run with the project's budget exhausted by a session turn. After the last stop lifts there is one gate, and no second push or provider call.

**S6-3.3. Cancelling retires an exhaustion item already open.** Cancelling a feature closes the open exhaustion items of the feature and of its stories. A raise prepared from one of them is stale when confirmed. A stop on the project stays, with its item. Late usage still reaches its periods once.

Test: S1's budget exhausted, a raise prepared from its item, F1 cancelled, the raise confirmed.

**S6-3.4. Autonomy's cost limit goes by the evidence of the whole call.** For each call counted under the policy, its cost is:

- **known**, if the provider gave the whole call's cost or Relay estimated it, whatever its token report lacks;
- **known and zero**, if the call is proved never to have started;
- **unknown**, if it has no price (Codex), or is unresolved: in flight, or uncertain.

A gate is approved under a cost limit only if every counted call's cost is known and their sum is under it. A later report informs the next gate, and a gate already handed to the person stays theirs.

Tests: a definite non-launch and a priced call with a partial token report permit an otherwise eligible gate; an unresolved call hands it to the person.

**S6-3.5. Replaying an opt-in renews nothing.**

- `relay autonomy on` is a request. Replayed under its request identity, it returns its receipt with the same revision, deadline and count consumed, and changes nothing.
- A fresh opt-in on a feature that has a policy is a new revision with new limits, and its preview says that it replaces the one in force and what that one had left.
- An approval checks the policy's deadline against the database's clock after it holds the decision's locks. One that waited past the deadline leaves the gate with the person.

Tests: the replay after a restart, with the approval consumed; and an approval held across the deadline.

**S6-3.6. A gate decided by the policy can be read.** `relay show` takes a gate's durable identity as well as an inbox handle, and shows any gate of the project, open or decided, read-only: its manifest as frozen, who or what decided it, under which policy revision, and its digest. `autonomy.approved` on the ledger carries that identity.

Test, in scenario 9: after a restart, S1's gate is read by its identity, with its assessment, costs, policy revision and digest, while S3's is the only gate awaiting approval.

**The wording, corrected.** `relay budget show` and `relay costs` both leave out doctor's boundary runs. `budget show` says so. They do not differ on them.

## Steps

1. **Budgets.**
   - Scopes with a type; periods; limits with a call limit always.
   - Stops established under the gate lock at admission, at recording, at a session turn's admission and settlement, and at `set` and `raise`.
   - Occasions and their items.
   - The shared allowance with session turns.
   - Nesting.
   - Lifting a stop as a resume.
   - `relay budget show|set|raise`.
2. **Autonomy.**
   - The assessment's verdict.
   - The policy, its revisions and audit.
   - Approval under it, held to its deadline and its limits.
   - What retries and findings count.
   - The cost rule of S6-3.4.
   - `relay autonomy on|off|show`.
   - `relay show` by gate identity.
3. **The rest.**
   - Costs frozen at the story gate, and `relay costs --story`.
   - Pause and cancel written down.
   - The cancellation histories, in both orders.
   - Scenarios 8 and 9.
   - D-22 and the slice's record.

## Reservations carried from the design

- **The design was not accepted.** Three rounds, 23 findings, all taken; the six of the last round are settled here and that settlement is not reviewed.
- **A budget bounds use as Relay measures it, at API prices, and is not money** (D-20, D-22).
- **A budget can be exceeded** by calls in flight when it was reached, and by the last call's own use.
- **Budget removal and changing routing are not built.** The second is a recorded gap against section 22.
- **Autonomy's cost limit is strict,** and of little use where a counterpart's calls have no price.
- **Hours are wall-clock.**
- **An assessment's verdict is the Analyst's word.**
