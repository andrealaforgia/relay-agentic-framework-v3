# Relay Ingest, slice I-5: how it closed

Provenance: written by Claude (Fable 5.2) on 2026-12-03. Not reviewed.

**Neither the design nor the slice as built was accepted.** Astra reviewed the design in three rounds and the slice as built in three (D-8), and challenged every time. Forty-three findings in all: twenty-two of the design, twenty-one of the slice as built, each of those reachable through a shipped command. All were taken. The five of the last round are fixed and tested, and **those fixes are not reviewed.**

**No model is called by this slice.** Its tests run commands on the local Docker engine, in containers with no network.

| Round | From Claude | From Astra | Disposition |
| --- | --- | --- | --- |
| Design 1 | `round-1-claude-design.md` | `round-1-astra-design-review.md` | CHALLENGE, 8 findings |
| Design 2 | `round-2-claude-design-v2.md` | `round-2-astra-design-review-2.md` | CHALLENGE, 8 findings |
| Design 3 | `round-3-claude-design-v3.md` | `round-3-astra-design-review-3.md` | CHALLENGE, 6 findings |
| Contract | `round-4-claude-build-contract.md` | not reviewed | |
| Built 1 | `round-5-claude-as-built.md` | `round-5-astra-review.md` | CHALLENGE, 9 findings |
| Built 2 | `round-6-claude-fixes.md` | `round-6-astra-review-2.md` | CHALLENGE, 7 findings |
| Built 3 | `round-7-claude-fixes-2.md` | `round-7-astra-review-3.md` | CHALLENGE, 5 findings |

## The last round's findings, and what was done

**I-5-B3.1. A command still running is not settled.** Where the attachment has ended and the engine says the subject is running, the caller records nothing as ended and removes nothing. It keeps what was read with the row and lets go, as it does when the engine cannot be asked. The timer ends the command; recovery then records how, once. Test, on the engine: an attachment that ends a second into a four-second command.

**I-5-B3.2. What was read is not shown until the execution is settled.** An unsettled execution shows, of each stream, that it is provisional, how many bytes were received and their digest. No text, and no runner's report. Tests: before and after recovery, for a matching exit, where the text then stands, and for an attachment that was cut, where it does not.

**I-5-B3.3. What was counted is kept when the container is gone.** Recovery of an execution whose container the engine no longer has says its end is not known, keeps each stream's count and digest as its caller recorded them, withholds the text, and says it could not be reconciled.

**I-5-B3.4. The engine's times are compared as it wrote them,** in whole nanoseconds. Only the duration shown to a person is rounded. Test: a nanosecond before the timer's end is an exit; the same instant is its time running out.

**I-5-B3.5. The runner's verdict and every category it names are kept.** `unittest`'s report has its verdict, expected failures and unexpected successes; pytest's has a verdict derived from its counts. A suite its runner calls FAILED is shown as tests failed, whatever the counts. A comparison is of verdict and counts.

## Breakage

Thirty-five guards broken one at a time across the slice. Thirty-two were caught at once. Of the three that survived:

- The check at admission that a grant is still in force: nothing had driven a grant that ran out while the export was being staged. A test now does.
- The runner's verdict in a comparison: the test's two reports differed in their counts as well, so the counts alone caught nothing new. The test now compares two reports with the same counts and different verdicts.
- The engine's times at full precision: the breakage I chose still kept enough precision to pass. Broken again as the earlier code had it, rounding to microseconds, it is caught. That was a weak breakage, not a gap in the tests.

All three are now caught.

## Where it departs from the build contract

- **Recovery is not in the worker's pass.** It is done by `relay ingest verify run`, for its run, before it reserves, and by `relay ingest verify recover`. An execution a caller left, and cleanup that stays owed, wait for one of those. `relay doctor` reports them with the command for each run.
- **Nothing checks that the runner image has `sleep`** before a grant. Without it the timer does not start, and the execution ends as not launched, saying why.
- **The engine's tests are not skipped where there is no engine.** They fail, as the oracle's tests do.

## Reservations

- **Neither the design nor the slice as built was accepted,** and the last five fixes are not reviewed.
- **The container shares the host's kernel.** A fault in the kernel or in Docker is outside what this defends against. The grant's preview says so.
- **A grant covers every exportable file of the run,** and the command can print any of them. There is no narrower read boundary than the run's scope.
- **A use of a grant is taken at admission.** An execution admitted and then stopped by the inspection has used one.
- **No dependencies are installed, and there is no network and no services.** Most real suites will end as failed with signs of the sandbox. The slice then proves the boundary and the record, and little about the project.
- **`observed` stays false on every behaviour.** Relating an execution to a part of a behaviour is not built, and is proposed for slice I-7.
- **Failure condition 7 stays open:** nothing trusted sees a denied attempt, only its absence of effect. AC-04 rests on the engine's account of the container and a fixture.
- **A single capture.** Docker keeps no log; text is kept only of a stream that ended, where the command exited and the client saw that exit, and little of it. A report is not taken from long output.
- **An unsettled execution holds its run** until the engine answers or its container is gone.
- **The time limit and the timeout rule rest on the engine's timestamps** and on the kernel ending a process namespace with its first process. Tried on Docker Desktop and in CI's engine, and on nothing else.
- **Signs of the sandbox are three patterns; two runner rules; six detection rules; no model proposes commands; tool versions are not established.**
- **The withdrawal preview's two lists** (admitted, and reserved but not admitted) are not driven by a test.
