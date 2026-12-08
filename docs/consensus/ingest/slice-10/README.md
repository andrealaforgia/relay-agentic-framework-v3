# Relay Ingest, slice I-10: how it closed

Provenance: written by Claude (Opus 5.5) on 2026-12-08. Not reviewed.

**Neither the design nor the slice as built was accepted.** Astra reviewed the design in three rounds and the slice as built in three (D-8), and challenged every time. It made forty-five findings of the slice as built: fifteen in each round. Each finding of the first two rounds was taken. Each of the last round was taken where a real command reaches it, and what was left of it is listed below. **The fixes of the last round are not reviewed.**

**No real provider has been called.** Everything was built and tested on stand-ins (D-20).

| Round | From Claude | From Astra | Disposition |
| --- | --- | --- | --- |
| Design 1 | `round-1-claude-design.md` | `round-1-astra-design-review.md` | CHALLENGE |
| Design 2 | `round-2-claude-design-v2.md` | `round-2-astra-design-review-2.md` | CHALLENGE |
| Design 3 | `round-3-claude-design-v3.md` | `round-3-astra-design-review-3.md` | CHALLENGE |
| Contract | `round-4-claude-build-contract.md` | not reviewed | |
| Built 1 | `round-5-claude-as-built.md` | `round-5-astra-as-built-review-1.md` | CHALLENGE, 15 findings |
| Built 2 | `round-6-claude-as-built-2.md` | `round-6-astra-as-built-review-2.md` | CHALLENGE, 15 findings |
| Built 3 | `round-7-claude-as-built-3.md` | `round-8-astra-as-built-review-3.md` | CHALLENGE, 15 findings |

In its last review Astra found the round-two fixes closed for B2.1, B2.2, B2.3, B2.4, B2.6, B2.8, B2.9, B2.10, B2.11, B2.12, B2.13 and B2.15 through the entry points it had named, partly closed for B2.5, B2.7 and B1.13, and open for B2.14. What it found open or partly closed is among the fifteen B3 findings, below.

## The last round's findings, and what was done

Each fix has a test, named here. Each fix's guard was also broken, one at a time, and the test named caught it.

**I-10-B3.1. A named request that found another reply waiting.**
- `discover --request-id X`, finding another call's reply waiting on the run, applies that reply, says so on standard error, and goes on to make what X asked for. X is bound to its own discovery.
- A command that names no request is answered by the waiting reply, as before.

Test: `test_a_named_request_is_held_to_itself_whatever_was_waiting_or_done`.

**I-10-B3.2. Two commands of one fresh request, both given the receipt.** `_done_before` catches `Made` from the request's claim and gives the receipt the other command bound to the request. Test: the same, with the first lookup made to miss.

**I-10-B3.3. A refusal for allowance that a receipt should have beaten.** Recording a refused discovery as requested now decides, under the lock, whether its request was made and whether the discovery was done meanwhile; either answers the command in place of the refusal. Test: the same, with the discovery done by another command just before the allowance is read.

**I-10-B3.4. A refused retry that left other work owed.**
- `discover --retry CALL` is checked against the call it names (its run, stage and selection) before any operation is put on record. A retry of another selection is refused, naming the command that retries it.
- The command printed when a reply is kept now says the run, the stage and every `--scope`.

Test: `test_a_retry_of_another_selection_puts_nothing_on_record`.

**I-10-B3.5. A key that was another selection's after the upgrade.** Migration 0084 sets aside an attempted operation whose escaped key is already another operation's, with its attempts kept. Test: `test_the_second_upgrade_repairs_what_the_first_could_not`.

**I-10-B3.6. Work the first upgrade dropped or could not find.**
- 0084 restores an operation 0083 set aside where its request recorded the list it asked for, keyed from that list.
- It keys again a never-attempted operation of one selector, or none, so that a backslash in it is escaped.

Test: the same.

**I-10-B3.7. A request from before the upgrade that its own command no longer matched.**
- 0084 holds a discovery request to the retry its call was, where the call followed a kept attempt.
- A review request recorded before `--again` existed is read as asking for nothing again.

Tests: the upgrade test above, and `test_a_review_and_an_attempt_of_one_are_each_made_once`. What is not done is under Reservations.

**I-10-B3.8. Two legacy states that escaped B1.13.**
- 0084 binds an operation left `requested` on a pre-I-10 uncertain call, as 0083 bound one left `owed`.
- A release matches a call with no token (`issued_token IS NOT DISTINCT FROM`), so a call marked uncertain before tokens existed can be released.

Tests: the upgrade test, and `test_a_call_marked_uncertain_before_tokens_is_released`.

**I-10-B3.9. Review requests answered without being bound.**
- A blocked review binds the request that asked for it (`reviews.start(blocked_bind=…)`), so that request sent again is that review.
- A request answered by a review made before is bound to that review.

Test: `test_a_blocked_review_is_its_request_s_and_the_latest_made_is_the_one`. The refresh's repeated blocked reviews are under Reservations.

**I-10-B3.10. A replay that reported another attempt.**
- A round or retry request records the attempt it made, and its replay exits as that attempt's call ended.
- A review asked for again is the latest made of it, not the oldest.

Tests: the two review tests above.

**I-10-B3.11. A full refresh that left displaced work standing.**
- A `--full` refresh with no bound, or bounded by `.`, displaces every discovery of the accepted run.
- A selector is displaced where every file of the accepted run it selects (a glob's included) lies within the plan's selectors.

Test: `test_a_carry_displaces_only_what_its_plan_asks_a_model_for`, with globs.

**I-10-B3.12. An old walker that settled a retried operation.** A refresh operation's outcome is written only while the operation is still bound to the call, review or execution the outcome was read of, and a stage is completed only by its own call. Tests: `test_a_kept_call_a_refresh_plan_asked_for_is_the_plans_to_retry`, and `test_a_stage_is_completed_once_whoever_completes_it`, which now binds its call as the plan does.

**I-10-B3.13. A refresh retry that let go of its call.** Discovery's refusal and the doctor's exclusion also look at the plan operation's earlier attempts, so a call the plan is retrying stays the plan's. Test: the plan retry test, with the binding cleared.

**I-10-B3.14. A skipped verification that earned a baseline.** The listing marks an execution of a skipped refresh operation as not standing. Its result stays on view, and it does not qualify for a baseline. Test: `test_an_execution_of_a_skipped_refresh_operation_earns_no_baseline`.

**I-10-B3.15. The lease counted from too late.** The local count of what is left of the lease starts before the database is asked, so the round trip and the commit are counted. Test: the deadlines test, with a pause at the new `start_answered` hold point.

## Breakage

When the slice was first built, mutations were run against each step's new code. Three of step 4's survived, each on a check that another layer repeats (`round-5-claude-as-built.md`).

In round two, eleven guards were broken and all were caught. One was caught only after its test was strengthened.

In round three, seventeen guards of the fifteen fixes were broken. Two survived at first:
- One mutation did not apply, because formatting had changed the line. Applied again, it was caught.
- The other broke the `again` default for an old review request, and no test covered that. A test was added, and it is caught now.

## Reservations

- **Neither the design nor the slice as built was accepted,** and the fifteen fixes of the last round are not reviewed.
- **No real provider has run any of this.**
- **Reviews made before the upgrade have no recorded identity.** 0084 does not fill `ingest_reviews.asked` for them, because the reviewer asked for was not recorded and cannot be recovered. A fresh request for such a review makes another, which is what happened before I-10.
- **A refresh resumed while its required reviewer is unavailable records a blocked review each time.** No call is made and nothing is charged. The plan's authority makes each one, and none is bound to the plan, so a blocked review does not count as done.
- **A new review's request replays as the review's latest attempt.** That is the attempt it made unless a round or retry followed. Rounds and retries record their own attempt.
- **The lease is checked before the start is issued, not when the engine receives it** (B2.14). The timer, started first, bounds the gap.
- **The upgrade tests write the earlier versions' rows by hand.** They do not run the earlier builds.
- **Concurrency is simulated, not interleaved.** The B3.2 and B3.3 tests make a lookup miss, or do the other command's work at the read. Two processes are never run side by side.
- **Gaps in evidence that Astra did not count as defects:**
  - a SIGKILL on each side of a refresh's binding, and rollback injections in `apply`, `recover` and `runs.publish` (C-10);
  - returning-host reconciliation with a newer call alive;
  - two late engine inspections with different baseline qualifications;
  - abandonment racing acceptance.
- **A plan retry adopts no standalone retry made before this version.** Such a retry is now refused, and the doctor names the plan's command.
- **B1.12, B2.9 and B2.10 have no test of their own.** B3.10's test covers the attempt a replay reads.
