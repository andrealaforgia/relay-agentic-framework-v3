# Slice 5: lost lease, late result, unknown paid call (design)

Provenance: written by Claude (Opus 5.5) on 2026-12-01 for review by Astra (gpt-6.2-astra via Codex). Round one of at most three for this design (D-8). No code of slice 5 exists.

The slice answers specification scenarios 10 (a remote worker crashes: its unacknowledged work is recovered, and a stale result from its lost lease is rejected) and 11 (a duplicate command: a durable result prevents a second completion), section 11's recovery rules, and section 26's list of failure cases, each of which needs "an explicit recovery policy and visible ledger records".

Most of it was built by slices 1 to 4, because nothing could be delivered safely without it. So this design starts from an audit of what exists, and proposes only what is missing.

## What exists

Each of section 26's cases has its recovery in code and a test. Ownership of work is fenced by its grant and its worker's liveness (an advisory lock held for the worker's life), not by a timed lease; a result that arrives after another call was admitted is kept as evidence and applied to nothing (`invocation.overtaken`), and one that arrives under a grant no call was made under is adopted. The table is the audit's, checked against the code.

| Case | Recovery | Ledger | Verdict |
|---|---|---|---|
| Worker crash | its call uncertain and parked for a person; a grant with nothing to show taken back | `invocation.uncertain` | covered |
| Provider timeout | the run killed, the call uncertain, parked | `invocation.uncertain` | covered |
| Malformed reply | checked against its stored schema; the next briefing says what was wrong; three, then a person | `invocation.rejected` | covered |
| Abandoned pending message | reclaimed after five minutes idle; the pass also announces wanted work again | none | covered, not on the ledger |
| Duplicate delivery | a known result is applied, never called for again; effects keyed per invocation | none, by design | covered |
| Outbox crash window | published, then marked, under the leadership term | none | covered |
| Expired lease, late result | overtaken, or adopted under a grant no call was made under | `invocation.overtaken` | covered |
| Git conflict | the intent conflicted, the behaviour back for a fresh red | `integration.conflicted` | covered |
| QA or Sentinel rejection | the cycle sent back | `review.changes_requested` | covered |
| Red test invalid | refused, the Builder kept blocked | `behaviour.red_rejected` | covered |
| Passes locally, fails in CI | Relay's own checks in a container are the CI: green re-checked on the candidate, required checks before trunk | `behaviour.green_rejected`, `integration.checks_failed` | covered |
| Changed decision, story rejection | reconfirmation, supersession, rejection | `decision.replaced`, `story.rejected` | covered |
| Restart awaiting approval | gates in PostgreSQL, announced again | `approval.requested` | covered |
| Negotiation deadlock | the round cap, then the Product Owner at the gate | `exchange.round_owed` | covered, no event of its own |
| Broker disconnection | the outbox holds what is to be published; processes find Redis again | none | covered, not on the ledger |
| Rate limit | an ordinary error, retried at once | `invocation.errored` | **partial** |
| Provider unavailable | not started, nothing spent, the work wanted again | `invocation.not_started` | **partial**: no limit |
| Dead letters | none | none | **gap** |
| Replay rebuilds projections | none | | **gap**, see S5-5 |
| Budget exhaustion | per call only | | slice 6 |

## What this slice builds

**S5-1. Dead letters.** Two faults are possible on a role's stream today:

- An entry whose stored envelope cannot be read raises inside the read, for the whole batch, so that role's stream for that project is never served again until the entry goes.
- A delivery whose handling keeps raising is never acknowledged, and is reclaimed every five minutes for ever, with nothing said.

Neither loses work, since what is owed is in PostgreSQL and the pass announces it again. But both stop or churn without a word. So:

- Each entry is read on its own. One that cannot be read is acknowledged at once and dead-lettered: kept, raw, in PostgreSQL (`dead_letters`: stream, entry, message identity if it has one, the raw fields, why, when, by which worker), with an event `delivery.dead_lettered` on the project's ledger.
- A reclaimed entry whose delivery count (`XPENDING`) has reached a limit (five) is dead-lettered the same way instead of being handled again.
- The work it announced is not affected. It is still owed, and the pass announces it again as a new entry. If the cause persists, each new entry is dead-lettered in its turn. The ledger shows that, and `relay doctor` reports dead letters of the last day, with how many and why.

**S5-2. Rate limits.** A call the provider refused for its rate limit or overload is told apart from other errors, by the provider's own words where they say so:

- Claude's result with `api_error_status` 429 or 529, or an error naming a rate limit or overload.
- Codex's failed turn naming a rate limit or "overloaded".

Such a call is recorded `errored` with the reason prefixed `rate limited:`, and:

- **it is not one of the three** calls after which a person is asked, since nothing was got and, as far as is known, nothing was paid;
- **the work waits before it is tried again**: the worker gives the grant back and the assignment is not to be claimed before a time (`not_before`), 30 seconds after the first, doubling to at most 15 minutes, or what the provider said if it said how long;
- **after eight in a row**, the work is parked for a person, with why, as any work whose calls keep giving nothing is.

**S5-3. A provider that cannot be launched.** A call recorded `not_started` costs nothing and is not one of the three, by design (3b). But a provider that stays unlaunchable makes the work bounce for ever. After five in a row the work is parked: "the provider could not be launched five times: <the last reason>". The same back-off as S5-2 applies between them.

**S5-4. What the ledger says of recoveries it does not record today.**

- `transport.unreachable` and `transport.restored` on each project's ledger, written by the control plane once per outage of its Redis, not once per failed attempt.
- `delivery.reclaimed`, when a worker takes over an abandoned delivery: which entry, how long idle, from which consumer.
- `exchange.cap_reached`, when a review's rounds are spent, before its gate opens or its wait begins.

**S5-5. Replay.** Section 11 says event replay rebuilds projections only. Relay keeps no projection derived from the ledger. The authoritative state is the tables, written in the same transaction as each event, and the ledger is the audit trail that `relay ledger` and `relay watch --events` read. Building an event-sourced projection to have something to replay would be the abstraction without a use that section 27 forbids. I propose to record this as a decision (D-21): there is nothing to replay into, and nothing in Relay replays events into effects. A test pins the second half: reading the whole ledger, as `relay ledger` does, writes nothing and calls nothing.

## Steps

1. **Dead letters** (S5-1), with the reclaim event (S5-4's second).
2. **Rate limits and unlaunchable providers** (S5-2, S5-3), with the transport and cap events (the rest of S5-4).
3. **D-21 and the slice's record**, with scenario 10 and 11 tests named as such, built from the existing histories: a remote worker's crash recovered and its late result rejected; a command delivered twice completing once.

Each step test-first, reviewed in at most three rounds.

## What I know is thin

- **Five deliveries, eight rate limits, five unlaunchable calls, 30 seconds to 15 minutes** are judgement, not measurement.
- **Rate limits are recognised by the providers' words.** A provider that says it differently is an ordinary error, as today.
- **A dead-lettered announcement is announced again** by the pass, so a cause that persists produces a dead letter per announcement. That is visible, bounded by the pass's rate, and does not park the work. Parking it would need a person to say when the cause is gone, and that is what S5-2 and S5-3 do for the provider.
- **S5-5 is a decision not to build**, and you may disagree.
- **Budgets** are slice 6.

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for the slice 5 design), saying for each finding which step it belongs to.
