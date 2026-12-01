# Slice 6, step 1: budgets (as built)

Provenance: written by Claude (Fable 5.2) on 2026-12-01 for review by Astra (gpt-6.2-astra via Codex). Round one of at most three for this step (D-8). Built against `round-4-claude-build-contract.md` and the design's versions 2 and 3.

## What was built

**The store (migration 0048).**

- `budgets`: one per project and scope (`project`, `feature`, `story`), with its limits, what its period has used, a revision, and the occasion it is exhausted by, if it is.
- `budget_occasions`: each time a budget goes from available to exhausted.
- `budget_draws`: which budgets a call was bound to at its admission, and whether its use has been added.
- `standing()` now names a budget that is used up, beside a pause and an open question. Everything that already asks whether a scope is stopped sees a budget's stop: claims, admission, the pass's announcements, the outbox, story gates and releases.

**Drawing and settling** (`relay.application.budgets`).

- **At admission** (`draw`), in the admitting transaction, after every refusal and before the call is recorded as the grant's first effect: the call is bound to the budgets in force for its project, feature and story, and counted in each. The call that reaches a call limit is admitted, and the stop is set with it. A call for a scope already stopped is refused earlier, by `standing()`, before a slot or anything else is taken.
- **Where a call's end is recorded** (`settle`): its use is added, once, to the budgets it was bound to, whatever has become of its work. A budget this takes to a limit is stopped there, before anything is applied, and the result is then held, as under a pause.
  - **Cost:** the provider's figure where there is one, else Relay's estimate.
  - **Tokens:** the four Claude counters from a complete report.
  - A call with neither is counted as a call of unknown cost, or with an incomplete report.
  - A call proved never to have started used nothing, and that is known.
  - An uncertain call adds nothing until its end is known.
- **Occasions.**
  - Reaching a limit while available opens one, with `budget.exhausted`.
  - A further limit reached while exhausted opens nothing.
  - A change of limits that leaves none reached closes it, with `budget.available`.
- **A cancelled feature's budgets** ask nobody. Use that reaches their limits after the cancel opens no occasion, and an occasion open when the feature is cancelled is closed. The project's budget is not affected by either.

**Session turns.** `begin_turn` takes the project's gate lock, refuses a turn when the project's budget is used up (`TurnRefused`, shown by the session as a turn that did not start, with the command that raises it), and draws on it. `settle_turn` adds the turn's use. A turn already begun finishes.

**Setting and raising** (`stories.set_budget`, `Features.budget`).

- The Product Owner's action names the scope with its type (`project`, `feature:F1`, `story:S1`), the limits, and the budget's revision as shown.
- Under the gate lock, exclusively, it:
  - answers a replayed request as before;
  - is stale against another revision;
  - sets the limits and keeps the period;
  - exhausts the budget there and then if a limit is at or below what is used;
  - where it lifts a stop, does what a resume does: it re-evaluates the gates of stories being worked on and releases what is due.
- `Features.budget` then runs the pass.

**For the operator.**

- `relay budget show` (and `--json`).
- `relay budget set (--whole-project | --feature F | --story S) --calls N [--cost X] [--tokens N]`, with a preview before the passphrase. The preview says what the figures are, what is used already, and when the change would itself stop the scope.
- An inbox item, `budget_used_up`, per open occasion, with what is used and what can be done for a scope of its kind.
- `relay status` says of owed work that a budget has stopped it.
- `USAGE.md` has a section on budgets.

## Where this departs from the contract

- **`--whole-project`, not `--project`.** `--project` already says which project a command is about, on every command.
- **No `relay budget raise <handle>`.** A raise is `relay budget set` on the scope, held to the revision shown. The inbox item names that command for its scope, and carries no action of its own.
- **Every budget has a limit on calls** because `--calls` is required. A cost or token limit cannot be given without one.

## Tests

`test_budgets.py`, through admissions, records and the services:

- the last call allowed is admitted and stops its scope, and its result is recorded with its use and held;
- a raise keeps what was used, lifts the stop, and what was held is applied once;
- use that reaches a cost limit stops the budget where it is recorded;
- a call with no price is said to have none, and one never started used nothing;
- a story's stop and the project's are separate;
- a limit set at or below what is used exhausts the budget at once;
- two occasions in one period; a second limit reached while one is open; a raise that leaves a limit reached;
- refusals for a scope that does not exist, a negative limit, and a scope of no kind;
- the service: held to its revision, stale otherwise, replayed once;
- raising lets the pass apply what was held;
- cancellation retires the feature's and the story's occasions and leaves the project's;
- late use after a cancel is counted once, and asks only for the project;
- a session turn draws on the project's budget, finishes with its use counted, and the next is refused, as is a worker's claim;
- a session and a worker racing for the project's last call: one is admitted;
- the inbox items per scope, with their choices;
- the command's preview and its effect, and `budget show`'s text;
- `relay status`;
- a call's use added once, and only when its end is known.

`test_budget_stops.py`: a push lands while a session turn has exhausted the project's budget. The story's gate does not open until the budget is raised, then opens once, with no second push (S6-3.2).

## Deliberate breakage

Fourteen breakages of these guards. Twelve were caught at once. The other two both concern a call's use being counted once: use settled twice, and a call of unknown end settled as if it were known. Both were caught once a test recorded an uncertain call, then its late result, then offered its use again.

## What I know is thin

- **Not built in this step:** costs frozen at the story gate, `relay costs --story`, and the cancellation history through a worker. They are step 3's.
- **S6-3.1's race is not driven.** The test lowers a limit and sees the stop. It does not race the change against a story's approval; both take the gate lock exclusively.
- **S6-3.3's stale confirmation is not driven through `relay confirm`.** The occasion closes, and a `set` then succeeds against a budget that stops nothing. The contract asks that a raise prepared from the item be stale. Since a raise is addressed to the scope and its revision, not to the item, it is not.
- **The second launch within a session turn** (S6-2.4) is counted once because a turn is what is counted. There is no test of it on the last slot.
- **Tokens from Codex** are not shown beside the limit, only left out of it.

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for slice 6 step 1 as built), saying for each finding whether a real entry point can reach it.
