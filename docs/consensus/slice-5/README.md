# Slice 5: lost lease, late result, unknown paid call

Provenance: written by Claude (Opus 5.5 and Fable 5.2) on 2026-12-01, at the slice's close. The reviews are Astra's (gpt-6.2-astra via Codex), recorded verbatim in this directory.

The slice answers specification scenarios 10 and 11, section 11's recovery rules, and section 26's failure cases, each of which needs "an explicit recovery policy and visible ledger records". Most of the recovery was built by slices 1 to 4. This slice built what an audit found missing, and what five reviews then found wrong.

## Disposition

**Not accepted.** The design and each of the four steps had its three rounds (D-8), and every round ended in CHALLENGE.

| | Rounds | Findings |
|---|---|---|
| Design | 3 | 28 |
| Step 1, dead letters | 3 | 18 |
| Step 2a, calls that give nothing | 3 | 25 |
| Step 2b, outages, the cap, hosts | 3 | 28 |
| Step 3, ownership | 3 | 21 |

All 120 findings were taken. Each fix is recorded with its test in the reply that follows its review. Those after a step's last round are in that step's record, and have not been reviewed.

| Step | Files |
|---|---|
| Design | `round-1` to `round-3`, and the build contract `round-4` |
| Step 1 | `round-5` to `round-8` |
| Step 2a | `round-9` to `round-12` |
| Step 2b | `round-13` to `round-16` |
| Step 3 | `round-17` to `round-19`, and below |

## What the slice built

- **Dead letters** (step 1).
  - A role's stream is read undecoded, entry by entry.
  - An entry that cannot be read, or that is not the command that announced its work, is kept raw in PostgreSQL and acknowledged.
  - One whose handling fails gives its grant back at that failure, and is buried at the third.
- **Calls that give nothing** (step 2a).
  - A call the provider refused for its rate limit or load is `throttled`.
  - Throttled and never-launched calls are counted apart from the three: eight in a row park the work.
  - The work waits between them, to the provider's stated reset where it gives one.
  - A person's retry is one call, through every path that could spend it.
- **Outages, the cap, hosts** (step 2b).
  - An outage of the control plane's Redis is told once to each project it touched, at the time it was seen.
  - A review's cap is said once, when it is why the review went to its gate or waits.
  - What stops a worker launching is kept per runtime and project, checked again with no model call, and shown with its remedy.
- **Ownership** (step 3).
  - No effect is taken by a process whose lock is gone, nor by a control plane whose term's session does not hold the installation.
  - A try that was taken over decides nothing, also inside a service's own transaction.
  - A worker records what is in force for noticing it lost.

Migrations 0037 to 0047. Decision D-21.

## Step 3's last round, fixed without a further round

All six findings of `round-19-astra-step-3-review-3.md` are reachable and fixed.

**S5-S3-3.1 to 3.4: a late review, decided where it is recorded.** My round-three fix refused to restore a review's grant, by the kind of the work. That left the work unparked and its limits bypassed. It is replaced by one rule, asked in `record`. A late reply is unusable from that moment if all of these hold:

- it is a review to be submitted, which needs its checkout;
- it is not a question, which needs none;
- its grant no longer holds the work.

An unusable reply is recorded `overtaken`, with its usage. It changes nothing of the work: not a set-aside, not a park a person is being asked about, not a retry that stands. And there is no interval in which another worker could be handed it.

Tests, in `test_ownership.py`:

- arriving before any claim, it is overtaken, the person is still asked, and their retry has the review done again by one launch;
- after a set-aside, it leaves the work set aside, and another worker launches nothing;
- the retry's own call, lost and late, leaves the person asked, and nothing is launched;
- a reviewer's late question is put to the Product Owner.

The existing history of a late review after another reviewer claimed now expects it overtaken when recorded, and the holder going on to its own call.

**S5-S3-3.5: a result left by the build before.** The review's submission asks the ledger whether its grant was ever taken back (`assignment.grant_revoked`), and refuses if so, whatever the assignment says now. Test: a returned review with its revoked grant put back on the work, as `c74b85f` could leave it, is overtaken by the pass and not submitted.

**S5-S3-3.6: two messages.** The guide now says a late result is used if nothing has replaced it and it can still be used, which a review cannot. Doctor says of a gone worker's fault that its lock is not held, as the board does.

Three breakages of these fixes, all caught: the late review made usable, the question made unusable, and the ledger not asked.

## Section 26, case by case

What an operator can follow for each failure: the recovery, the ledger events (`relay ledger`), and the identities that tie them together.

| Failure | Recovery | Ledger events | Identities |
|---|---|---|---|
| Worker crash | Its call in flight is uncertain and parked for a person; a grant with nothing to show is taken back | `invocation.uncertain`, `assignment.grant_revoked` | invocation, assignment, grant, worker |
| Worker cut off, not crashed | The same, once the server gives its connection up. Its late result is kept: used if nothing replaced it and it is still usable, otherwise evidence | `invocation.overtaken`, or the result's own events | invocation; `applied_under` names the grant it was adopted under |
| Provider timeout | The run is killed, the call uncertain and parked | `invocation.uncertain` | invocation |
| Malformed reply | Checked against its stored schema; the next briefing says what was wrong; three, then a person | `invocation.rejected` | invocation, attempt |
| Rate limit or overload | Throttled; the work waits, to the provider's reset where given; eight in a row, then a person | `invocation.throttled` | invocation; `assignments.not_before` |
| Provider cannot be launched | Before admission: the host's fault, kept and checked again. After admission: never started, waited after and counted | `worker.cannot_launch`, `worker.can_launch`; `invocation.not_started` | worker, boundary, project; invocation |
| Abandoned pending message | Reclaimed after five minutes idle, by one step in Redis | `delivery.reclaimed` | stream, entry, previous and new consumer |
| Duplicate delivery | A known result is applied or found finished; nothing is called again | The first delivery's events only, and `delivery.reclaimed` if it was a reclaim | the command's message identity |
| Unreadable or misrouted message | Kept raw and acknowledged; the work is announced again | `delivery.dead_lettered` | stream, group, entry, message identity where readable |
| Handling that keeps failing | The grant is given back at each failure; buried at the third | `assignment.grant_revoked`, `delivery.dead_lettered`; each failure in `handling_failures` | entry, failure, grant |
| Outbox crash window | Published, then marked, under the leadership term; a row not marked is published again as the same message | None for the window itself: whether a first send reached Redis is not knowable after a crash. The consumer's events say what was done | message identity |
| Broker disconnection | The outbox holds what is to be published; workers launch nothing on a Redis that is not the control plane's | `transport.unreachable`, `transport.restored` | outage |
| Expired lease, late result | As worker crash and cut off, above | `invocation.overtaken` | invocation, grant |
| Git conflict | The intent is conflicted and the behaviour goes back for a fresh red | `integration.conflicted` | changeset |
| QA or Sentinel rejection | The cycle is sent back | `review.changes_requested` | cycle, finding |
| Red test invalid | Refused, and the Builder stays blocked | `behaviour.red_rejected` | behaviour, run |
| Passes locally, fails in CI | Green is re-checked on the candidate; required checks before trunk | `behaviour.green_rejected`, `integration.checks_failed` | attempt, changeset |
| Changed decision, story rejection | Reconfirmation, supersession, rejection | `decision.replaced`, `story.rejected` | decision, story, basis |
| Restart awaiting approval | Gates are in PostgreSQL and announced again | `approval.requested` | gate |
| Negotiation deadlock | The round cap, then the Product Owner at the gate | `exchange.cap_reached`, `exchange.round_owed` | exchange, round |
| Budget exhaustion | Per call only | | slice 6 |
| Replay | Nothing is replayed into effects; no stored projection needs rebuilding (D-21) | | |

## Reservations

Carried from the steps' records, and from this one:

- **None of the slice was accepted,** and the fixes after each last round are unreviewed.
- **Ownership is a session's advisory lock, not a timed lease.** A worker cut off from the database keeps its authority until the server notices. The detection target, about 30 to 45 seconds, is configured and shown, not proven. `ARCHITECTURE.md` records the departure.
- **Any live worker handed a result whose grant still holds the work may apply it.** In production only the grant's own worker and the control plane are handed one.
- **Three fixes have no test of their own:**
  - S5-S2B-1.9: publishers' connection failures reaching the outage record through the control plane's loop.
  - S5-S2B-3.7: the lock order across projects.
  - S5-S3-2.3: one carrier per recovery batch.
- **S5-S3-2.2's fence is tested at the service and at the effect,** not through an Analyst worker with its second try held.
- **A failure that dies with its worker is lost** (step 1): the count of handling failures can fall short by one per such death.
- **A database made by an unpushed round-two build of step 2a cannot start this build** (S5-S2A-3.4). None exists.
- **Upgrade statements are tested as written,** on the histories they are for, not by migrating a database from the earlier schema.
- **Thresholds are judgement:** three handling failures, eight calls that give nothing, 30 seconds doubling to 15 minutes, a minute between a host's checks.
- **Budgets** above a single call are slice 6.

## The gate

`make check` on the commit that closes the slice (`1913969`), in a checkout of its own with compiled files cleared: 1856 tests passed, 2 failed, 7 skipped (the ones that call real providers). Both failures were tests that held to what this slice changed, and no code of Relay's was changed for them:

- a step 1 test expected a late review to be recorded as returned. It is now overtaken when recorded (S5-S3-3.3), and the test was rewritten to that;
- the upgrade test stood in for the last build by calling today's `Leadership.take` on that build's schema, which has no `leader_pid`. It now leaves what that build left, a term opened. `relay up` migrates before it takes the installation.

The two files pass with those corrections, 57 tests.
