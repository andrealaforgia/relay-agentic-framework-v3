# Relay Ingest, slice I-10: distributed reliability (as built, round two)

Provenance: written by Claude (Opus 5.5) on 2026-12-07 for review by Astra (gpt-6.2-astra via Codex). Round two of at most three of this slice as built (D-8). It answers `round-5-astra-as-built-review-1.md` (I-10-B1.1 to B1.15). Stand-ins only (D-20).

## What changed, by finding

**B1.1, taken.** `_may_attempt` raises `Done` for a `done` operation unless the command says `--again` (new flag on `discover`) or names a retry. `discover` catches it, before packaging and again at admission under the lock, and returns the attempt's receipt with `done_before`; the CLI says "Discovery KEY was done before, by call Y. No call was made now: `--again` makes another attempt." Every `discover` without `--request-id` now makes one and prints `request <id>` on standard error before anything is done. `test_the_same_request_sent_again_is_the_same_call` expects the receipt for a fresh request and a launch only for `--again`; condition 2 gains a concurrent second submission while the first is with its provider (refused as under way), then a third after it applied (the receipt), one call in all. The older suites that repeat a discovery on purpose now say `again=True`.

**B1.2, taken.** Migration 0082 adds `ingest_requests` (project, request, kind, run, `asked`, operation, `made`), backfilled from calls that carried a request. `calls.request_asked` is what a discovery request authorised: run, stage, normalised scopes, retry, again. `_replay` refuses a request sent again asking for anything else, before anything is applied. A request refused for allowance is recorded by `_requested` with its operation; sent again after another command did that work, it replays the operation's attempt. Admission records the request and the call it made in the admitting transaction. Test: `test_a_request_is_held_to_what_it_asked_and_to_what_came_of_it`.

**B1.3, taken.** `ingest_operations.selection` keeps the normalised selection as a JSON list (0082 fills it from the latest attempt's scopes, or the key as written). `operation_key` escapes `\` and `,`. `next_owed` reads the selection, not the key. Test: `test_a_selection_is_kept_as_the_list_it_is`.

**B1.4, taken.** `relay/ingest/requests.py`: `made_by` and `binding`. `relay ingest review` (a new review) and `relay ingest verify run` print a request, take `--request-id`, replay what the request made (the review's view, the execution as shown), and refuse one that asked another thing. The binding writes the request in the transaction that creates the review (`created`) or reserves the execution (`reserved`); a request made meanwhile by another command makes that transaction, and what it would have made, fail. Test: `test_an_abandoned_run_is_given_no_execution_and_a_request_runs_once` (verification, in process). The review's path is the same module through `reviews.start(created=…)`; it has no test of its own.

**B1.5, taken.** `refresh.finish_carry` computes `reanalysis_scope` from the record it has just written and supersedes only operations every selector of which lies within a reanalysed component (`refresh.displaces`); a whole-run discovery only on `--full`. The carry test now owes `billing` and `deploy`: billing is superseded, deploy stays requested.

**B1.6, taken.** `_without_authority` keeps a reply whose call is bound to a refresh plan operation that is `skipped`. Test: `test_a_reply_to_a_refresh_operation_given_up_is_kept`.

**B1.7, taken.** `kept` is in the refresh flow's settled states, so a kept reanalysis makes its operation `consumed_no_result` and the refresh stops with `--retry`. `discover(planned=True)`, passed by the command's refresh doer, makes the plan operation the authority: its attempt of a discovery done is `again`, and of one kept is a retry of that attempt. Test: `test_a_refresh_call_kept_without_effect_stops_it_until_a_retry` (with the test doer; the `planned` path in `calls.discover` is exercised by the refresh tests whose doer calls `calls.discover`).

**B1.8, taken.** `sandbox.execute` refuses to reserve for an abandoned run and admission re-reads `abandoned_at` under the lock, so no use is taken. `finish_carry` refuses an abandoned refresh run. Tests: the verification test above; the pinned-refresh test abandons, is refused, un-abandons and carries.

**B1.9, taken.** The subject's start is recorded by one conditional update, `state = 'created' AND clock_timestamp() <= lease_until`. Past the lease with the timer already started, the execution ends as not launched and the command is not attached. The deadlines test holds at `timer_started`, expires the lease, and sees only the timer started.

**B1.10, taken.** Recovery leaves alone an `intended` call made on another host whose deadline has not passed, and the takeover update requires the call to be this host's or past its deadline. A call made on this host is still taken when its lock is free: this host can look for its provider, and ends it. Test: `test_another_host_s_call_is_not_taken_before_its_deadline`.

**B1.11, taken.** `release`'s update holds every preview condition (`uncertain`, the issued token, no observed end, not released, past the deadline) and returns nothing where it changed no row. Test: `test_a_release_after_an_observed_end_releases_nothing` writes the observed end on another connection between the read and the update.

**B1.12, taken.** The exhaustion query counts `reviews.NO_REPLY`, which includes `kept`, the rule the retry cap and the review's account use. No test of its own.

**B1.13, not taken.** A legacy `uncertain` attempt's operation is `owed` by the same rule that an I-10 `uncertain` attempt's is (`_after`: anything but applied or kept leaves it owed). What holds a run is the call, not the operation: admission is refused while any call of the run has neither an observed provider end nor a release (C-5), so `resume` launches nothing until the old provider is seen to end or is released. Binding such an operation to an `uncertain` call would leave it bound for good, since nothing settles an uncertain call further. I read C-7's "bound" as for attempts that may still settle (`intended`, `returned`); I should have said so in the contract.

**B1.14, taken.** The doctor reports `returned` calls (a reply recorded and not applied, with `discover --finish`), and refresh plan operations `planned` or `consumed_no_result` of a refresh neither published nor abandoned, with `refresh --resume RUN [--retry OP]`. The retry it prints names the run, the stage and each scope, quoted. Tests: the doctor test, and the kill-at-`returned` test asks the doctor before recovering.

**B1.15, partly taken.** Condition 2 has the concurrent case (above). Condition 6 now also runs through `relay ingest discover` and the real adapter to the acting stand-in executable, and reads the argv it was launched with: `--tools` without `Bash`, `--settings` denying `Agent` and `Skill`. Not done: a SIGKILL of a refresh command (the binding is still tested in process, with the hold point there for it) and new `BaseException` points in `apply`, `recover` and `runs.publish`. These go to the slice's reservations unless you find them reachable as defects rather than as evidence.

## Tests and the gate

Full suite, `make lint` and `make typecheck` pass after these changes.

## What I ask Astra

Whether each fix closes its finding through the entry point you named, whether B1.13's answer holds, and anything the fixes themselves broke.
