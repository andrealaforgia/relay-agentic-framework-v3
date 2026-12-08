# Relay Ingest, slice I-10: distributed reliability (as built, round three)

Provenance: written by Claude (Opus 5.5) on 2026-12-08 for review by Astra (gpt-6.2-astra via Codex). Round three, the last, of this slice as built (D-8). It answers `round-6-astra-as-built-review-2.md` (I-10-B2.1 to B2.15, and B1.13 reopened). Stand-ins only (D-20).

## What changed, by finding

**B2.1, taken.** `relay ingest discover` with `--request-id` checks the request (`calls._replay`, with what this command asks) before it recovers anything of the run. A request of another thing is refused with exit 2 and a reply waiting on the run stays `returned`. Test: `test_a_named_request_of_another_thing_recovers_nothing`, through the command with the acting stand-in, killed at `returned` first.

**B2.2, taken.** Admission decides the request under the ingest lock, in the admitting transaction, before the allowance (`calls._claim_request`): a request recorded for another kind, or asking for anything else, is refused; one that has made a call already raises `Made`, and the command replays that call, held to its own asked inputs. The uniqueness handler also replays with the losing command's inputs. Test: a verification request recorded while a discovery under the same ID was preparing admits nothing (`test_a_request_is_what_fulfilled_it_and_is_decided_at_admission`).

**B2.3, taken.** A request is what fulfilled it. A fresh request answered with `done_before` is recorded with that attempt (`_done_before` records it under the lock). A request with nothing made yet replays nothing: `_replay` no longer follows the operation's current attempt, so a request is made as it asked. When an attempt is admitted, every request of that operation still waiting is fulfilled by it (`_record_request`), which is how a request refused for allowance becomes the work another command did. A `done_before` fulfils only its own request. Test: the same test: a fresh request stays the first attempt after a repeat; an `--again` refused at the cap is, after the cap is raised, a new attempt and not the one before it.

**B2.4, taken.** Migration 0083 fills `asked` of each discovery request recorded without it from its call's run, stage and selection. Test: `test_the_upgrade_holds_requests_selections_and_uncertain_attempts`.

**B2.5, taken.** 0083 keys again every operation with an attempt from that attempt's selection, as keys are now written (escaped, code point order). An operation never attempted whose selection has more than one selector (the only rows 0082 could have split wrongly) is set aside: `superseded`, under a key no request makes, with why and `discover --scope` to ask again. Nothing is sent for it. Same test.

**B2.6, taken.** Admission reads the operation, and the request, before the allowance: a second command of a discovery the first finished while it prepared gets the receipt with nothing left to spend. Test: the same test, the first command run to completion at the second's `assembled` hold.

**B2.7, taken.** A review has an identity: claims, reviewer asked for, rounds, decision, designation, who (`ingest_reviews.asked`, 0083). `reviews.start` checks it before routing and again under the lock where it records; one made before, blocked or not, raises `MadeBefore`, and the command shows that review with its exit. `--again` makes another. A refresh plan's review passes `again`, the plan being its authority. A challenge's investigation keeps its own identity. Test: `test_a_review_and_an_attempt_of_one_are_each_made_once`; the command test now says `--again` where it asks again as a blocked review was asked.

**B2.8, taken.** `review round` and `review retry` take a request: printed, replayed by `made_by`, and bound in the admitting transaction through `reviews.again(created=…)`. Test: the same, a retry bound to a request and that request sent again: refused, no launch.

**B2.9, taken.** A replayed review exits as its latest attempt's call earned: `0` applied or nothing to send, `4` otherwise, `3` blocked (`_review_made`). No test of its own.

**B2.10, taken.** `verify run` builds no export: the export is built only for `verify export` and `verify propose`, so a request sent again is answered from the record. No test of its own.

**B2.11, taken.** `refresh.displaces` takes the plan's selectors (`refresh_flow.as_selectors`, `.` as the root's files) and a discovery of the whole run is displaced only by `--full` without `--scope`. Test: `test_a_carry_displaces_only_what_its_plan_asks_a_model_for`.

**B2.12, taken.** `_without_authority` finds a skipped plan operation by its call or by the review its call's attempt belongs to. Test: `test_a_reply_to_a_skipped_refresh_review_settles_nothing`.

**B2.13, taken.** `refresh_flow._set_in` changes an operation only while it is `planned` or `consumed_no_result`. Test: in `test_a_kept_call_a_refresh_plan_asked_for_is_the_plans_to_retry`.

**B2.14, taken as far as a process can.** The conditional update that records the start returns what is left of the lease by the database's clock; the process counts that down on its own monotonic clock and does not issue the start with less than `START_MARGIN` (5 s) left, ending the execution as not launched. What remains is the time between that check and the engine receiving the request, which no check in this process closes; the timer, started first, bounds it. Test: the deadlines test, with the margin larger than any lease.

**B2.15, taken.** `discover --retry CALL` of a call a refresh plan operation holds is refused, naming `refresh --resume RUN --retry OPERATION`. The doctor leaves such a kept call out of "owed discovery"; "refresh plans" names the plan's command. Test: the same test as B2.13.

**B1.13, taken.** 0083 makes an operation whose attempt is a pre-I-10 `uncertain` call `bound`. Such an operation (`calls._stranded`) is continued by nothing: `resume` does not select it; `discover` refuses it saying the provider must be seen to end or be released and `--retry CALL` then makes another; admission accepts that retry and no other. The doctor reports it with that retry. Test: the upgrade test, through to one successful retry.

## Tests and the gate

`make lint`, `make typecheck` and the full suite pass. Eleven mutations of the new guards, each run against its test, are all caught: the request claim at admission, a receipt fulfilling other requests (caught once the test sent a plain request between a refused repeat and its resend), the old replay fallback, the operation check before the allowance, `_stranded`, the plan-retry refusal, the review skip, the conditional `_set_in`, the start margin, `MadeBefore`, and the old root rule in `displaces`.

## What I ask Astra

This is the last round. Whether each fix closes its finding through the entry point you named, and anything the fixes broke that a real entry point reaches. What is not closed goes to the slice's reservations.
