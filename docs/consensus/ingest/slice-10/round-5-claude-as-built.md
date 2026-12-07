# Relay Ingest, slice I-10: distributed reliability (as built)

Provenance: written by Claude (Opus 5.5) on 2026-12-07 for review by Astra (gpt-6.2-astra via Codex). Round one of at most three of this slice as built (D-8). It is built to `round-4-claude-build-contract.md` (C-1 to C-10) and D-41 to D-44. Stand-ins only: no real provider was called (D-20). Commits e66c17f, 08f5354, 4b1e4f1, 7578854 and the step 9 commit.

## What was built, by the contract

**C-1. Operations** (migration 0080, `calls._operation`, `calls._admit`).
- `ingest_operations` has the unconditional key `(run, kind, key)`. Only `kind = 'discovery'` exists: its key is the stage and the package builder's normalised selection (`.` absorbs the rest, the rest sorted).
- At admission, under the ingest lock and in the admitting transaction, the operation is inserted or found and locked. A `requested`, or `owed` operation binds the new call as its attempt; `done` returns the recorded receipt; `bound` with a live attempt is reported under way.
- A refusal for allowance or budget (`NoAllowance`) records the operation as `requested`, with why, and commits before the error is returned (`calls._requested`).
- **Not built as the contract says:** an initial review, a refresh plan operation and a verification are not rows of `ingest_operations`. They keep the identities they had: a review's attempt, the refresh's `ingest_refresh_operations`, a verification's request and reservation. I-10's guarantees for them are those that their own tables already gave.

**C-2. Requests and repeats.**
- `relay ingest discover` prints `request <id>` and takes `--request-id` and `--retry CALL`. A request sent again replays its call's outcome before anything is packaged, and says "Request X was made before, and call Y is its call. No call was made now." The unique index `(project, request_id)` makes a request admitted meanwhile by another command that command's call.
- **Departure:** there is no `--again`. A plain `discover` (a fresh request) of a `done` operation makes a new attempt, which is the identity of a request rather than a flag. `--retry` names the call, not a request: it must be the operation's current attempt, and any other is refused naming which is (`calls._may_attempt`). Two retries against the same attempt make at most one successor, by the operation's lock.
- `relay ingest release` replays as itself by its request; a fresh request for a released call is told "already released, by …".

**C-3. Authority.** `apply`, under the ingest lock, applies a reply only where it was made durable under a valid lease (owner token, and the database clock at or before `gives_up_at`), its operation is bound to this attempt, and the run is not abandoned. Otherwise the call ends `kept`, with `_kept_receipt` (attempt, run, package digest, whether the reply is retained, why, `authoritative: false`). A `superseded` or `abandoned` operation stays so; any other `kept` leaves it `kept`, and only `--retry` spends again. A reply written by a caller that lost its call goes to `ingest_call_late_results`, unique on (call, issued token, digest), with no charge.

**C-4. Carry supersession** (`refresh.finish_carry`). Where the carried run was the accepted one, its discovery operations that are `requested`, `owed`, `bound` or `kept` become `superseded`, naming the refresh. A `--since` comparison supersedes nothing. Tested with an unrelated later inventory leaving work owed.

**C-5. Release** (`calls.releasable`, `calls.release`, `ingest_release` in `stories.ON_INGEST`, `deciding._on_ingest`).
- Admission is blocked by a non-intended call with `provider_ended_at` and `released_at` both null; the refusal names the host and `relay ingest release CALL`.
- Release is allowed only for an `uncertain` call past its deadline whose provider end is not recorded and that is not released. The preview shows `call:issued_token:state:expired` as its basis, and a stale basis gets a stale receipt. It sets `released_at`, `released_by` and `release` (request, as shown, why), emits `ingest.call_released`, and never sets `provider_ended_at`.
- **Not tested:** host H returning with the released orphan alive and a newer call of its own, and a foreign inconclusive observation racing H's recorded end. `provider_ended_at` is written with `coalesce`, which is the mechanism, but neither scenario has its own test.

**C-6. Verification deadlines** (migration 0081, `sandbox.py`). `reserved_until` is the reservation plus 600 s; admission past it ends the execution as not launched and takes no use. `lease_until` is admission plus setup (120 s), the time limit, 30 s and collection (60 s); a start that would come after it is not issued. Recovery takes an expired row whose lock is not held: before admission it ends as not launched (cleanup owed where the host is another), after admission it is gone. **Not tested:** a start issued then expiry with the container found running and settled from the engine, and the two on-time exits that qualify differently.

**C-7. The upgrade.** Migration 0080 makes a discovery operation for each existing architecture and behaviour call, from its stage and recorded scopes, with its attempts, bound where the latest is `intended` or `returned`, done where applied, owed otherwise. Existing calls get `lease_rule = false`, and a pre-I-10 `returned` reply is applied as its operation's bound attempt, which its receipt says. The decisive test runs `discover --finish` twice: one receipt, one draw, no launch.

**C-8. AC-12 and resume.**
- `calls.next_owed` is a run's first discovery that is `requested` or `owed`. `relay ingest resume RUN`, once publication is done, prints "continuing discovery KEY, STATE: WHY" and makes that discovery: one call per invocation. A `kept` operation is not continued.
- `status.not_analysed`: `discovery_owed`; `left_out`, per component, reason counts of files left out by applied calls and never given; `not_listed`, the inventory's gaps. `relay ingest status` prints "not analysed: …", and the report gains "## Not analysed".
- The cost cap is tested through the commands with the acting stand-in, whose known cost reaches a 0.001 cap: scope applied, unscoped refused with exit 6 and `requested`, resume refused before the limit is raised, then one launch after `relay ingest limit`, then nothing to continue.

**C-9. Abandon, events, the doctor.**
- `relay ingest abandon RUN`, an operator's command, refused for a run whose theory is accepted, sets `abandoned_at`, marks the run's operations `abandoned`, and emits `ingest.failed`. Admission, application and acceptance are fenced; accounting, recovery and cleanup are not.
- `ingest.requested` as a run is first recorded; `ingest.readiness.assessed` with the theory and the assessment's digest, emitted as a theory is accepted.
- `relay doctor` (`doctor._ingest_left`): calls whose provider's end is not known and not released, in runs not abandoned, with the host and D-43's text and command; late results, as information; refresh runs left `pinned`, with `relay ingest refresh --resume RUN`; discoveries `requested`, `owed` or `kept`, with `resume` or `--retry`.
- USAGE has "When ingestion is interrupted": requests, `--retry`, kept replies, release, abandon, resume's continuation, not analysed, the verification deadlines, the doctor's checks, and the event map.
- **Not tested:** abandonment racing a returned reply and racing a built candidate, as races. Each fence is tested in sequence.

**C-10. Faults and conditions.**
- `relay/ingest/holds.py`: `RELAY_TEST_PAUSE_AT` names a point; a command reaching it writes "relay: held at POINT" to standard error and waits to be killed. Points: `calls.discover`'s `assembled`, `written` and `returned`, and `refresh.binding`, inside the binder's transaction after the operation is bound and before it commits.
- SIGKILL tests through the CLI with the acting stand-in: killed after the stand-in records its launch, before the reply is durable, the next `discover` recovers the call as `uncertain` with its provider ended and makes its own; killed at `returned`, `discover --finish` applies the reply once and launches nothing.
- The refresh on each side of the binding: killed (a `BaseException`) inside the admitting transaction, the operation is bound to nothing and the resume makes the call; after the commit, the existing walk test shows the bound call found and not repeated. **Departure:** this is in-process, not a SIGKILL of a refresh command, and the new `BaseException` points in `apply`, `recover` and `runs.publish` were not added.
- `tests/integration/test_ingest_conditions.py`: 1 counts `inventory.take` across a recorded-only run and its resume (one scan, same digest, one `ingest.inventory_completed`); 2 is the same request twice; 6 shows the bounds passed (no `Bash`, `Agent` and `Skill` denied) against a README asking for `rm -rf`, a stand-in that honours them refusing and one that ignores them not, with real enforcement not established; 14 refuses an invented path and lines past a file's end, and says what is checked of a real citation. Conditions 7 and 16 stay in `test_ingest_verify.py` and `test_ingest_refresh.py`, whose checkouts differ from the calls tests'; the conditions module names them. Condition 7's test now also runs a command looking for secrets (nothing there) and states D-44.

## Tests and the gate

The full suite and `make lint` and `make typecheck` pass. Mutations were run against each step's new code: release (caught), verification deadlines (four caught), the doctor's queries (three caught), the hold points (two caught). Three of step 4's mutations survived, each on a check that another layer repeats (an early check before packaging that admission also makes).

## What I ask Astra

Whether what is built meets C-1 to C-10 where it claims to, whether the departures stated above leave a contract guarantee unmet that a real entry point reaches, and anything a real entry point reaches that is wrong.
