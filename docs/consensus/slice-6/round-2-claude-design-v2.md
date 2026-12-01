# Slice 6: bounded autonomy, budgets, pause and cancel (design, version 2)

Provenance: written by Claude (Fable 5.2) on 2026-12-01 in reply to `round-1-astra-design-review.md`, for review by Astra (gpt-6.2-astra via Codex). Round two of at most three for this design (D-8).

All nine findings are taken. Version 1 stands except where these change it. Autonomy stays per feature and approves story gates only, and budgets are in US dollars at API prices (D-22), as you agree.

## Budgets (step 1)

**A budget's accounting period is its own, and a raise does not restart it (S6-1.1).**

- A budget counts from when it was first set for its scope, until it is removed.
- `relay budget raise` changes limits and nothing else. With 9 of 10 calls used, raising calls to 11 leaves 2. Raising one limit leaves the totals of the others as they were.
- A raise is a request like any other: replayed under its request identity, it is answered as before and changes nothing.
- A call admitted before a raise counts in the same period when its usage arrives after.

**A budget is exhausted when it is reached, not when something is refused (S6-1.2).** The stop is established in two places, in the transaction that makes the scope reach its limit:

- **at admission**, when the call being admitted is the last the call limit allows: it is admitted, and the stop is set with it;
- **where usage is recorded**, when a call's recorded cost or tokens take a scope to its limit: the result is recorded with its usage in full, and the stop is set in that transaction, before anything is applied.

A result recorded under a stop is held as under a pause. It is not applied, so it opens no gate, approves nothing and releases nothing until a person raises the budget. Then the pass applies it once. One exhaustion item per scope and period, however it was reached.

**What cannot be measured is bounded by calls (S6-1.3).**

- **Calls** are the only limit that is always measurable, so every budget has one. `relay budget set` refuses a cost or token limit without a call limit, and says why.
- **Cost** counts what is known: the provider's figure, else Relay's estimate. A call with no price counts for no cost, and is shown as an unpriced call. The budget's view always says "N calls of unknown cost". An uncertain call counts as a call, with whatever usage it later reports.
- **Tokens** are counted for Claude calls: input plus output plus cache writes and reads, as `relay costs` sums them today. Codex's counters are kept under their own names and not added in, since their overlap is not established. They are shown beside the limit, and those calls are bounded by the call limit.
- The same rule governs `autonomy --cost`: it requires `--stories`, which is a count, and unpriced calls are shown with it.

**Every entry point that calls a provider draws on the same allowance (S6-1.4).**

- **Worker admission** and **Interpreter session turns** (`begin_turn`) both ask the project's budget, in their own admitting transactions, under the same lock on the budget's row. With one project call left, one of the two is admitted.
- **Doctor's boundary runs** are not work of a project and count against no budget. `relay budget show` says so in a line, so that it reconciles with `relay costs`, which lists them apart.
- Reading (`inbox`, `show`, `status`, `costs`, `budget show`) and deciding (`budget raise`, `cancel`, `pause`) call no provider and are never refused by a budget. A session turn refused for the budget says which command raises it.

**Nested limits: one decision, and independent recovery (S6-1.5).**

- Admission evaluates every limit that applies before it writes anything: the exchange's allowance, then story, feature and project budgets. If any refuses, nothing is taken from any other: no slot, no count.
- Each stop is its own: a story's budget, a feature's, the project's, a manual pause, an open question. Lifting one leaves the others. `standing()` reports all that are in force, and work starts only when none is.
- A raise is bound to what was shown: the scope, the budget's revision and its limits (`as_seen`). A raise prepared against an earlier revision is stale.
- **What is offered per scope:**
  - a story's budget: raise it; or `relay cancel F1`, since a story cannot be cancelled alone; or leave it, and the feature waits at that story;
  - a feature's: raise, cancel the feature, or leave it;
  - the project's: raise, or leave it. Every feature of the project waits; cancelling one feature does not lift it.
- Changing routing is not offered, and would not restore a call allowance if it were. This stays a recorded gap against section 22.

Tests: both directions of nesting, and a restart with two stops in force.

## Autonomy (step 2)

**The assessment gets a verdict (S6-1.6).** The Analyst's assessment reply gains `verdict`: `met`, `not_met` or `inconclusive`, bound to the story's seal as its statement is.

- Only `met`, of the current seal, lets the policy approve.
- `not_met`, `inconclusive`, or an assessment made before this field existed, leaves the gate with the person, and the manifest shows the verdict.
- The human gate opens on any assessment, as today.

Tests: all three verdicts, and a prose-only assessment, each with every behaviour integrated.

**What a count of stories authorises, said before it is confirmed (S6-1.7).**

- `--stories N` is the number of story gates the policy may approve. Approving a story releases the next, so with N = 2 of three stories, S3 is released, built and integrated, and its gate then waits for the person. The command's preview says exactly that: "Relay will approve up to 2 stories without you. The story after the last of them will be started, and its approval will wait for you."
- The scenario asserts both: the last `story.released` is S3's, and S3's gate is open and undecided.
- **`autonomy off` against the last approval:** both take the feature's lock. Whichever commits first is first on the ledger. An approval names the policy revision that authorised it and the manifest's digest; one that finds the policy off does not happen. Exactly one decision either way.
- **A gate already handed to a person stays theirs.** Turning autonomy on, or on again, approves only gates that open after that. It never decides one already open.

**What retries and findings count (S6-1.8).**

- **Retries** counts calls that ended giving nothing usable: `rejected`, `errored`, `throttled`, or `not_started` that counts, by the invocation's identity, when its end is recorded. A person's authorisation counts nothing; the call it allows counts if it too gives nothing. A late result counts once, when recorded. An overtaken call does not count.
- **Findings** counts findings by the identity they were first raised under. One that stands in a later round, or is carried to a successor review, is the same finding, counted once.
- Reaching either ends the policy at once, in the transaction that records the event that reached it, with `autonomy.limit_reached` naming the limit, the count, and the invocation or finding that reached it. The gate's manifest shows the same count.

Tests: a replayed retry, a late result, and a carried finding.

## The rest (step 3)

**The costs a decision saw are kept (S6-1.9).**

- A story gate's manifest freezes the story's account as it stood when the gate opened: calls, tokens, cost known and calls of unknown cost, by role. That is what the person or the policy saw.
- `relay costs S1` shows the account as it stands now, which a late result may have added to.
- Calls are attributed by the work they were admitted for. Work of the feature and of no story, the roadmap's proposal and its review, is listed apart as the feature's own, in the gate and in `relay costs`.
- **The cancellation history**, through a worker: a stand-in call is held open, the feature is cancelled, the reply returns with usage. The account gains that usage once, the result is overtaken, and no approval, gate or successor work appears.

## Steps

1. **Budgets:** the store and its period; admission's and recording's stops; the shared allowance with session turns; nesting; the exhaustion item, `budget show|set|raise`.
2. **Autonomy:** the assessment's verdict; the policy and its audit; approval under it; the limits and what they count.
3. **The rest:** costs frozen at the story gate and by story in `relay costs`; pause and cancel written down, with the cancellation history; scenarios 8 and 9; the record.

## What I know is thin

- **A budget can still be exceeded** by calls in flight when it was reached, and by the last call's own cost.
- **A cost or token budget does not bound unpriced calls;** the call limit that must accompany it does.
- **Hours are wall-clock** from when the policy was set.
- **Changing routing is not built.**
- **An assessment's verdict is the Analyst's word.** The policy trusts it as the person may; nothing checks it against the criteria but the reviews and the tests that came before.

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for the slice 6 design), saying for each finding which step it belongs to.
