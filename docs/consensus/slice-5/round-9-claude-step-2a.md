# Slice 5, step 2a: calls that give nothing (as built)

Provenance: written by Claude (Opus 5.5) on 2026-12-01 for review by Astra (gpt-6.2-astra via Codex). Round one of at most three for this step (D-8). Built against `round-4-claude-build-contract.md` and design versions 2 and 3.

Step 2 is split, as step 3 of slice 4 was (D-17).

- **2a**, this step: throttling, the shared count of calls that give nothing, the wait between them, and a person's retry held to one call.
- **2b**: hosts that cannot launch, the outage and cap events, and the ambiguous admission of S5-3.2.

## What was built

**Throttling, from a definite failure only (S5-1.5).**

- `Outcome.THROTTLED` is a new outcome.
- The Claude adapter gives it to a run whose result has `is_error` and an `api_error_status` of 429 or 529.
- The Codex adapter gives it to a failed turn whose message names a rate limit, a usage limit, too many requests, an overload, or 429.
- A run that succeeded, or was cut off, with a `rate_limit_event` in it is unchanged: returned, or uncertain.
- The call is recorded `throttled` (migration 0039 widens the state check), with its terminal event and usage, and the reason `throttled: <the provider's words>`.

**Not one of the three, and a limit of its own (S5-1.6).**

- `_calls_made`, which the three-call limit counts, leaves out `throttled` as it already left out `not_started`.
- Calls that gave nothing in a row are counted by `_given_nothing_in_a_row`, over the assignment and across its grants: throttled ones, and never-launched ones, mixed in any order. The count runs back from the latest call to the first one that ended otherwise.
- A never-launched call whose worker was stopped, or was cut short before it began, says nothing of the provider. It is not counted and does not break the count.

**The wait, and the park.**

- On recording such a call, in the same transaction:
  - the eighth in a row parks the work for a person, with why;
  - otherwise the work waits: `assignments.not_before` is set on the database's clock, 30 seconds after the first, doubling, to at most 15 minutes, with `waiting_because`. Its own grant is given back.
- Waiting work is refused:
  - at claim;
  - at admission, so a retry inside a grant waits too;
  - by the pass's `announce_again`;
  - by the outbox publisher, which holds back a pending command of waiting work whenever the row was made pending, and publishes it when the time comes (S5-3.4).
- `relay status` says, for waiting work, until when and why, with the provider's words made safe.
- A call that returns clears the wait.

**A person's retry is one call (S5-2.4, S5-3.3).**

- The call admitted after a person's `retry` is marked with `retry_of`, the call the retry was for.
- If it gives nothing (throttled, never launched, errored or rejected), the work is parked again at once, whatever any count says.
- If its reply satisfies its schema and is refused when applied, the work is parked again as well, on whichever process applies it.
- The count of calls that gave nothing is not cleared by a retry.

**The allowance.** A throttled counterpart call keeps its slot. Only a call known never to have started gives one back, as before.

**A late failure of an overtaken call** is recorded overtaken. It changes neither the successor's wait nor its park.

## Tests

`tests/integration/test_calls_that_give_nothing.py`:

- a throttled call is not one of the three, the work waits 30 seconds, its usage is kept, and the ledger has `invocation.throttled`;
- claim and admission are refused while the work waits;
- the outbox and the pass hold a command pending from before the wait, and publish it after;
- eight calls in a row, throttled and never launched alternately, wait 30, 60, 120, 240, 480 and 900 seconds, and the eighth parks the work;
- calls whose worker was stopped do not count;
- a call that returns ends the wait;
- after eight throttles, a retry, the same retry replayed, and one more throttle: parked again, nine launches in all, and no claim;
- after eight throttles and a retry, a valid reply, a restart, and the service refusing it at application: parked again, nine launches;
- a late throttled result of an overtaken call leaves the successor's park and wait as they were;
- status shows the wait and why.

Elsewhere:

- adapter unit tests: the recorded success turned into a 429 result is throttled, a 500 is an ordinary error, and a success or cut-off stream with a rate-limit event is unchanged;
- Codex messages, including the recorded real failure, which is not a throttle;
- a throttled counterpart call on the last slot keeps it, and the next call is refused for the allowance.

One existing test, which gave a never-launched call's slot back and then applied at once, now lets the wait pass first.

## Deliberate breakage

Fifteen breakages of these guards. Thirteen were caught at once. The other two were caught once tests were added: counting throttles among the three, and recognising 529 as well as 429.

## Found while building

A late "never launched" report of an earlier call, arriving while the work was held under another grant, would have put a wait on the new holder. The wait is now put only on work as the call left it: its own grant, or none. The existing test of that history caught it.

## What I know is thin

- **Throttling is recognised by the providers' statuses and words.** A provider that says it otherwise is an ordinary error.
- **The wait ignores a reset time the provider gives.** The Claude CLI's `rate_limit_event` carries `resetsAt`, and that is not used. A plan's window that resets in hours is met with eight waits, about an hour and a half in all, and then a park.
- **Eight, 30 seconds and 15 minutes** are judgement.

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for slice 5 step 2a as built), saying for each finding whether a real entry point can reach it.
