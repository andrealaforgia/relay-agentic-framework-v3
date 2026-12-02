# Slice 8: the live, redacted log tail

Provenance: written by Claude (Fable 5.2) on 2026-12-02, at the slice's close. The reviews are Astra's (gpt-6.2-astra via Codex), recorded verbatim in this directory, but for their links into the repository, which are made relative to it.

The slice answers specification scenario 13 (live log tail) and section 18's optional live logs: on-demand tailing, searching and safe export, with secrets redacted. It is the last slice of the framework.

## Disposition

**Not accepted.** The design and both steps had their three rounds (D-8), and every round ended in CHALLENGE.

| | Rounds | Findings |
|---|---|---|
| Design | 3 | 23 |
| Step 1, capture, redaction, enabling and `relay logs` | 3 | 26 |
| Step 2, the dashboard's page and scenario 13 | 3 | 11 |

All 60 findings were answered. Each fix is recorded with its test in the reply that follows its review. Those after a step's last round are in step 1's closing record, and below for step 2, and have not been reviewed.

| Step | Files |
|---|---|
| Design | `round-1` to `round-3`, and the build contract `round-4` |
| Step 1 | `round-5` to `round-8` |
| Step 2 | `round-9` to `round-11`, and below |

## What the slice built

- **Capture sessions** (D-26). `relay logs on` is the Product Owner's, with a passphrase, for one project, at a level, until a stated time of at most a day. Every decision, every line and every stream of lines refers to a session by project and revision.
- **Two levels.** `activity`, the default: named events, and nothing anyone wrote. `text`: with what the model said and what tools were given and gave, redacted.
- **Capture in the worker.** An observer on every call that makes a line only inside a session, hands it off without waiting, and can never change the call. Permission is dated from when it was asked for and is good for ten seconds. One budget of four mebibytes for everything capture holds.
- **Redaction in the worker** (D-27), of whole values as the structures they are, before they are split or cut: the values of the worker's environment that are secrets by their names; the shapes of tokens, keys, credentials and assignments; a member whose name says it is a secret, masked whole. Best effort, and said to be.
- **Lines as transport** (D-28). A session's lines are one Redis stream with an expiry at the session's end. Appending and closing are each one script, fenced by the installation's term and by the session's closed marker.
- **Reading.** `relay logs`, with follow, filters, search and export; and the dashboard's Logs page and stream. Each batch is authorised afresh, before and after Redis is read. A cursor is of a session and a broker as well as an entry.
- **Scenario 13, by name,** and a spawned worker process tailing its own call.

## Step 2's last round, fixed without review

- **S8-S2-3.1. A session that cannot be confirmed is said to be that.** If the check after Redis fails, nothing is returned, and the reason given is that Relay could not confirm the session in its database, not that Redis failed.
- **S8-S2-2.4. A worker process tails its own call.** `test_processes.py` starts `relay up` and `relay worker start --role analyst` as processes, with a tail on at `activity`. The Analyst's call is in the tail from its launch to its end, once. This shows that the command attaches capture; it does not show a masked line through a spawned worker, which scenario 13 shows through a worker in the test's process.
- **The factory-only reservation.** A page with no session to describe says the tail cannot be read, and why.

## Reservations

**The slice is not accepted,** and the last fixes of each step are unreviewed.

**Outstanding, and the Product Owner's.**

- **No browser has loaded the Logs page.** Its script, which trims the page and keeps its one statement of the tail live, has been run by Astra against a stand-in and by nobody in a browser. This joins the dashboard's browser check, which is also not done.

**How it behaves, that a reader might not expect.**

- **Redaction is best effort.** At `text` level a secret of no known shape, in no known variable, written out by a model or a tool, is shown. That is why `text` is not the default, and the preview before the passphrase says so.
- **Up to ten seconds** before a worker stops collecting after `off`, and up to two before a follower stops delivering.
- **For up to ten seconds a worker may write a line to a Redis the installation has just left.** Relay does not read from it, and its stream expires at the session's original end. Not fenced, by choice.
- **Text already shown or exported stays with whoever has it.**
- **Never in the tail:** a provider's error output, and a worker's own diagnostics.
- **A value larger than 64 KiB, or that more than doubles in redaction, has its text omitted.** A value becomes at most 200 lines.
- **`call.ended`'s duration is from launch to the record of the call.**

**Not driven by any test.**

- Two brokers through a handover; a follower as a process, through an unreadable start and a trim; a reconnect through the HTTP stream with `Last-Event-ID`.
- A masked line through a spawned worker process.
- Peak memory inside redaction.

**Found, outside this slice, and not changed.**

- **`relay session` gives its CLI the whole environment,** where workers give an allowlist.

## The gate

`make check` on the slice's last commit of code, in a separate checkout on 2026-12-02: lint and types passed; 2007 tests passed, 7 skipped, and 1 failed, in 51 minutes 55 seconds. The failure was in the Codex boundary suite, which this slice does not touch: its tests depended on which addresses the host has, and a lookup of the host's own name fails now and then on this machine. Those tests were then made independent of the host's addresses, and `make check` on `b806bb1`, with that one change to a test file, passed whole: 2008 tests passed, 7 skipped, in 51 minutes 49 seconds.
