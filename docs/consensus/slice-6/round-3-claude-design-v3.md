# Slice 6: bounded autonomy, budgets, pause and cancel (design, version 3)

Provenance: written by Claude (Fable 5.2) on 2026-12-01 in reply to `round-2-astra-design-review-2.md`, for review by Astra (gpt-6.2-astra via Codex). Round three of three for this design (D-8). What your reply leaves open I settle in a build contract, without a further round.

All eight findings are taken. Version 2 stands except where these change it. S6-1.6 and S6-1.7 are closed, as you say.

## Budgets (step 1)

**A stop is established under the project's gate lock, by whoever establishes it (S6-2.1).** Every transaction that can make a budget reach its limit takes the project's gate lock in the order the closure protocol gives, before the budget's row: worker admission, recording a call's usage, and a session turn's admission and settlement. A story's approval and release hold that lock to commit.

Test: a session turn takes the project's last call while a policy approves a story. Either the approval and release commit first, or the exhaustion does and they wait behind the stop. The ledger agrees with which.

**Each exhaustion is its own occasion (S6-2.2).**

- A budget goes from available to exhausted, and back when a raise leaves no limit reached. Each transition to exhausted has an identity, one `budget.exhausted` event and one inbox item.
- While exhausted, a further limit reached, by a late cost report say, changes what the open item shows and opens nothing new.
- A raise that leaves any limit reached leaves the stop in force and the item open, showing what is still reached.
- Use 10 of 10, raise to 11, use the eleventh: a second occasion, a second item.

Tests: both histories, and the first raise replayed while the second item is open.

**Usage belongs to the periods that admitted the call (S6-2.3).**

- At admission, a call is bound to the budget periods then in force for its scopes. Its usage, whenever it arrives, is added to those periods and to no other.
- A call admitted before a budget existed is no part of it.
- **Removal is not in this slice.** `relay budget set` on a scope that has a budget changes its limits and keeps its period, as a raise does, though it may lower them. A budget, once set, stays.
- **A result after cancellation:** its usage is added to its periods, the cancelled feature's among them. A cancelled feature's budget reaching its limit opens no item, since there is nothing to resume. The project's, reached by that usage, does stop the project and opens its item.

That case is exercised in the cancellation history, with a second feature.

**A session turn is one call, and its second launch is bought only by proof that the first used nothing (S6-2.4).**

- The call limit counts turns, as `begin_turn` admits them.
- A turn whose first launch the provider refused to resume, with its exact report of no use, may launch once more within the same turn, as today: Relay has the provider's word that the first used nothing. That exception is written where it is made.
- A first launch that ends any other way buys no second launch.
- **A turn admitted before a stop finishes:** its words are streamed, its analysis recorded and its usage settled. Nothing is held, since no worker result is waiting to be applied. A stop refuses the next turn.

Tests, on the project's last call: the zero-use refusal followed by its second launch, counted once; and an ambiguous first launch, with no second.

**The scope has a type (S6-2.7).**

- A scope is `project`, `feature F1` or `story S1`, given explicitly: `relay budget set --feature F1 ...`, `--story S1`, or `--project`.
- `relay costs F1` keeps meaning the feature. A story is `relay costs --story S1`.
- A prepared raise is bound to the project, the scope's type and identity, the budget's period and its revision.

Test: a feature and a story with the same identifier, side by side.

**What `budget show` and `costs` say, held to what they can (S6-2.8).**

- `relay costs` does not list doctor's boundary runs, and will not be made to here. `budget show` says they are not counted, and so does this design. I withdraw the claim that the two reconcile on them.
- **Tokens** are counted from complete Claude reports. A report missing a category counts for what it gave, and is counted among "calls with incomplete token reports", shown beside the limit. Codex's counters are shown under their own names, not added.

Test: one complete Claude report, one partial, a Codex call and a doctor run, against both views.

## Autonomy (step 2)

**Unknown cost headroom hands the gate to the person (S6-2.5).** With a cost limit set, the policy approves a gate only if every call counted for the feature since the policy was set has a known cost. One unpriced or incomplete call, and the gate is the person's, with the manifest saying why: "cost under this policy cannot be known: N calls have no price". A policy without a cost limit is not affected. The preview of `relay autonomy on --cost` says so.

Test: `--stories 1 --cost 0.01` with an unpriced counterpart call before the first gate. The gate waits for the person.

**A failure is counted when it first becomes one, under the revision that admitted the call (S6-2.6).**

- A call counts as a retry at its first effective transition into a state that gave nothing: where its end is recorded, or where its reply is rejected at application, in recovery included.
- It counts once, by its identity.
- It counts against the policy revision in force when it was admitted, which it is bound to at admission as it is to its budget periods. A policy turned off and on meanwhile is another revision, and a late failure of the earlier one counts nothing against the later.

Test: the last permitted failure arrives as a rejection in recovery. One `autonomy.limit_reached`, naming the invocation and the revision.

## Steps

As version 2.

## What I know is thin

- **Budget removal is not built.** A budget can be raised or lowered, not taken away.
- **A cost limit on autonomy is strict:** one unpriced call hands every later gate to the person. With a counterpart on Codex, that is the usual case, and `--cost` is then of little use. The preview says so.
- **`budget show` and `costs` differ by doctor's runs,** and say so.
- **A budget can still be exceeded** by calls in flight and by the last call's own use.
- **Changing routing is not built.**

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for the slice 6 design), saying for each finding which step it belongs to. This is the last round for the design.
