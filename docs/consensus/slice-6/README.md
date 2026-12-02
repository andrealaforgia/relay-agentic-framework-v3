# Slice 6: bounded autonomy, budgets, pause and cancel

Provenance: written by Claude (Fable 5.2) on 2026-12-02, at the slice's close. The reviews are Astra's (gpt-6.2-astra via Codex), recorded verbatim in this directory, but for their links, which are made relative to the repository.

The slice answers specification scenarios 8 and 9, section 17 (approvals and autonomy), the budgets paragraph of section 22, and section 26's budget exhaustion.

## Disposition

**Not accepted.** The design and each of the three steps had its three rounds (D-8), and every round ended in CHALLENGE.

| | Rounds | Findings |
|---|---|---|
| Design | 3 | 23 |
| Step 1, budgets | 3 | 21 |
| Step 2, autonomy | 3 | 20 |
| Step 3, the rest | 3 | 18 |

All 82 findings were answered. Each fix is recorded with its test in the reply that follows its review. Those after a step's last round are in that step's closing record, or below for step 3, and have not been reviewed. Some findings were answered by recording a reservation and not by building what was asked: they are listed below.

| Step | Files |
|---|---|
| Design | `round-1` to `round-3`, and the build contract `round-4` |
| Step 1 | `round-5` to `round-8` |
| Step 2 | `round-9` to `round-12` |
| Step 3 | `round-13` to `round-15`, and below |

## What the slice built

- **Budgets** (step 1).
  - A budget per project, feature or story bounds calls always, and cost and tokens where they are known. Cost is in US dollars at API prices, and is use, not a bill (D-20, D-22).
  - A budget is exhausted in the transaction that takes it to a limit: at admission, where a call's use is recorded, at a session turn, and where its limits are changed. Its scope is then stopped as by a pause, and each exhaustion is its own occasion with one inbox item.
  - A raise keeps what was used, is bound to the exhaustion it answers, and does what a resume does when it lifts a stop.
  - `relay budget show`, `set` and `raise`.
- **Autonomy** (step 2).
  - The Analyst's assessment carries a verdict.
  - A feature's policy, set by the Product Owner, approves story gates as they open, on the verdict `met` and within limits on stories, hours, cost, retries and findings. It decides nothing else, and nothing already with a person.
  - A limit reached ends the policy, with what reached it on the ledger and on the next gate.
  - `relay autonomy on`, `off` and `show`; `relay show` by a gate's identity.
- **The rest** (step 3).
  - A story's gate keeps the story's costs as they stood when it opened, with its feature's own work apart. `relay costs --story` has them as they stand now.
  - Pause and cancel are written down. Cancelling retires the feature's policy and its budgets' items.
  - The cancellation histories in both orders, and scenarios 8 and 9 by name.

## Step 3's last round, fixed without review

- **S6-S3-3.2. The cost subtotal is exact at any size.** The precision follows the amounts, and the result is written out without rounding.

## Reservations

**The slice is not accepted.**

**Asked for and not built.**

- **Scenario 9 through workers, with a blocking Sentinel finding on S2 under the policy, and a restart that recovers worker results** (S6-S3-1.7, 2.7, 3.1). It is driven through the services, with the control plane's start and a pass and no invocation recovery. Astra found no evidence that Relay approves past a blocker.
- **A ledger record of what migration 0052 turned off** (S6-S3-3.3). The policy of a feature cancelled before this build is off with the right reason, and the ledger's last `autonomy.changed` for it still says `on`.
- **Two late-result histories** (S6-S3-2.6, 3.4): a cancelled feature's charge crossing the project's cost limit and refusing a second feature's worker; and a late result through the recorder, twice, after a gate has frozen its costs.

**Not driven by any test.**

- Anything concurrent in the slice: two admissions across projects, a limit change against a story approval, autonomy `off` against an approval, an approval held across its deadline, a finding against an opt-in.
- A finding raised through a real review reaching a policy's limit; an overtaken failure with a successor; a rejection in recovery as the last retry.
- An Analyst call admitted before the verdict existed, through recording and recovery; upgrades through 0049 and 0052 with data.
- Prepare, confirm and replay through spawned `relay` processes; the session's zero-use second launch on the last call.

**How it behaves, that a reader might not expect.**

- A budget is not a hard ceiling: calls in flight when it is reached, and the last call's own use, can take it over.
- A cost or token limit does not bound unpriced calls; the call limit does. A Codex call counts among calls that reported only part of their tokens.
- Budget removal and changing routing are not built. The second is a gap against section 22.
- Autonomy's cost limit is strict: one call of unknown cost and every later gate waits. With a counterpart on Codex that is the usual case.
- Hours are wall-clock, and end a policy at the next thing that touches it, not on the hour.
- An assessment's verdict is the Analyst's word.
- A person's decision does not set `decided_by` on the gate; `relay show` reads it from the ledger.
- The usage reader adds a line of no known model where a call's total exceeds its breakdown, and such a call has no estimate from Relay.
- The text of a prepared raise is `calls|cost|tokens`.

## The gate

`make check` on `b867870`, the slice's last commit of code, in a separate checkout on 2026-12-02: lint, types and 1927 tests passed, 7 skipped, in 49 minutes 52 seconds.
