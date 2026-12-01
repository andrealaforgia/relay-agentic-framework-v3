# Slice 6: bounded autonomy, budgets, pause and cancel (design)

Provenance: written by Claude (Fable 5.2) on 2026-12-01 for review by Astra (gpt-6.2-astra via Codex). Round one of at most three for this design (D-8). No code of slice 6 exists.

The slice answers specification scenarios 8 (pause before the next story unless autonomy is enabled) and 9 (bounded autonomy still blocks on decisions, security findings and limits), section 17 (approvals and autonomy), the budgets paragraph of section 22, and section 26's budget exhaustion.

## What exists

From an audit of the code, checked against it.

| Asked for | As built | Verdict |
|---|---|---|
| Pause before the next story | A story awaiting approval holds the project's one story slot. The next is released only once it is approved, or rejected and corrected. Tested through a restart (`test_story_gate.py`, `test_closure.py`) | covered |
| Pause, resume, cancel | Under the project's gate lock. Pause takes back grants that have done nothing and starts nothing new; a call already admitted runs on, and its result is held and applied on resume. Cancel retires the work, and a late result is overtaken | covered, and not written down in one place. One history is untested: cancel while a call is in flight |
| Questions and findings block | An open question stops its feature or story as a pause does. A finding at or above the blocking severity blocks the review gate | covered |
| A cap on one call | `budget_usd` per role, passed to the Claude CLI | covered |
| Totals | `relay costs` for a project or one feature, by role, model and provider. Each figure is observed, estimated or unknown (PO-9) | covered for those two scopes |
| Costs at the story gate | The manifest says `"usage": "unknown"` | **gap** |
| Budgets above one call | none | **gap** |
| Budget exhaustion | none | **gap** |
| Autonomy, with limits, audited | none | **gap** |

## Two things that shape the design

**The figures are estimates, and not money (D-20).** The Product Owner pays for subscriptions. What Relay knows of a Claude call is the provider's reported figure and Relay's estimate, both at API prices; of a Codex call, tokens and no price. So a budget here bounds *use as Relay can measure it*, to stop a feature consuming a plan's allowance unattended. It is not a bill, and the specification itself says estimates are not hard guarantees.

**The specification's example budget is in pounds** (`project_budget_gbp`), and Relay's price tables are in US dollars. I propose budgets in US dollars at API prices, the unit every figure Relay shows is already in, with no exchange rate (decision D-22).

## What this slice builds

**S6-1. Budgets.** A budget is a limit on what a scope may use, set by the Product Owner with their passphrase, versioned and on the ledger.

- **Scopes:** a project, a feature, a story. "Per run" in the specification I read as per feature: a feature's delivery is Relay's run.
- **Limits**, any of:
  - estimated cost in US dollars at API prices;
  - tokens;
  - calls.
- **What counts:** every call admitted for work of the scope, from the moment the budget was set or last raised, whatever its end.
  - Cost is the provider's figure where there is one, else Relay's estimate.
  - A call with neither, a Codex call, counts for no cost, and is said so wherever the budget is shown, with how many there are (PO-9: unknown is never zero).
  - Tokens and calls are always counted.
- **Enforcement** is at admission, in the admitting transaction. A call is refused when its scope, or any scope above it, has used its limit.
  - A call in flight is not stopped. So a budget can be exceeded by what was in flight when it was reached, at most each such call's own cap. That is the "not a hard guarantee".
- **Exhaustion.** The first refusal for a budget:
  - stops the scope as a pause does (it joins `standing()`): nothing new starts in it, and what is in flight finishes and is held or applied as under a pause;
  - writes `budget.exhausted`;
  - opens an inbox item of a new kind.
- **The person may:**
  - `relay budget raise <handle> ...` to set higher limits, which lifts the stop;
  - `relay cancel F1` to stop for good;
  - leave it stopped.

  The specification's third option, "change routing", needs a command to change a role's model, which Relay does not have (`USAGE.md`, "What Relay does not do yet"). It is not built here, and recorded as a reservation.
- **Commands:** `relay budget show`, `relay budget set <scope> [--cost N] [--tokens N] [--calls N]`, `relay budget raise`.

**S6-2. Bounded autonomy.** An explicit opt-in, per feature, by the Product Owner with their passphrase: `relay autonomy on F1 --stories N [--hours H] [--cost N] [--retries N] [--findings N]`, and `relay autonomy off F1`. Versioned, with who set it and when, and on the ledger (`autonomy.changed`).

- **What it does, and all it does:** when a story's gate would open for the person, with every behaviour integrated and the Analyst's assessment made, Relay approves the story under the policy and releases the next. The gate is opened and decided in one transaction, by `relay/autonomy`, naming the policy's revision. Its manifest is kept and shown like any other, costs included.
- **What it never does:**
  - It does not approve a roadmap, answer a question, decide a parked call, a refused push, a failed final check or a review that needs a counterpart, or raise a budget. Those are a person's.
  - It does not waive a finding: a story reaches its gate only through reviews whose blocking findings are resolved, as now.
  - It does not approve a story whose assessment says the story is not met.
- **Limits.** Autonomy ends, and the gate opens for the person as it does today, when any limit is reached:
  - stories approved under this policy;
  - hours since it was set;
  - estimated cost of the feature since it was set;
  - calls that gave nothing usable since it was set (retries);
  - findings raised since it was set.

  Reaching a limit writes `autonomy.limit_reached` with which one. It does not pause the feature: work goes on to the gate, and waits there for the person.
- **A budget is not an autonomy limit.** A feature under autonomy that exhausts a budget stops as any feature does (S6-1).

**S6-3. Costs at the story gate.** The gate's manifest carries the story's own usage: calls, tokens, estimated cost at API prices, and what is unknown, by role. `relay costs` takes a story as well as a feature.

**S6-4. Pause and cancel, said in one place and completed.**

- `USAGE.md` gets the defined effects of pause, resume and cancel on work in flight, as they are built.
- One missing history is tested: a call in flight when the feature is cancelled, whose result is recorded afterwards. It is overtaken and nothing is applied.

**S6-5. Scenarios 8 and 9 by name.** Scenario 8 cites the existing tests. Scenario 9 is new, through workers with stand-in providers, a feature of three stories with autonomy on for two:

- S1 and S2 are approved by the policy and S3 waits for the person;
- an open question stops it under autonomy;
- a blocking Sentinel finding keeps a story from its gate under autonomy;
- a limit reached returns it to the person;
- a budget exhausted stops it.

## Steps

1. **Budgets:** the store, admission's check, exhaustion as a stop with its item, raise.
2. **Autonomy:** the policy and its audit, approval under it, the limits.
3. **The rest:** costs at the story gate, pause and cancel written down with the missing test, scenarios 8 and 9, the record.

Each step test-first, reviewed in at most three rounds.

## What I know is thin

- **A budget is use at API prices, not money.** A person on a subscription may read "cost" as a bill. Every place that shows it says what it is.
- **Codex calls have no cost,** so a cost budget alone does not bound them. A calls or tokens limit does.
- **Enforcement at admission** lets calls in flight finish over the limit.
- **"Change routing" is not offered** at exhaustion.
- **Autonomy is per feature and approves story gates only.** A reader of the specification might expect it to carry a project across features, or to approve roadmaps. I read "continue between stories" narrowly, and "explicit human-only decisions" broadly.
- **Hours are wall-clock** from when the policy was set, pauses included.

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for the slice 6 design), saying for each finding which step it belongs to.
