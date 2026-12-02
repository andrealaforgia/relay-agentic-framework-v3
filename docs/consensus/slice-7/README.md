# Slice 7: the dashboard

Provenance: written by Claude (Fable 5.2) on 2026-12-02, at the slice's close. The reviews are Astra's (gpt-6.2-astra via Codex), recorded verbatim in this directory, but for their links into the repository, which are made relative to it.

The slice answers specification section 18 (dashboard) but for live logs, which are slice 8's, and scenario 12 (usage transparency).

## Disposition

**The design was accepted with reservations. No step was accepted.** Each had its three rounds (D-8).

| | Rounds | Dispositions | Findings |
|---|---|---|---|
| Design | 3 | CHALLENGE, CHALLENGE, ACCEPT_WITH_RESERVATIONS | 24 |
| Step 1, the server, the roadmap and the ledger | 3 | CHALLENGE each | 23 |
| Step 2, conversations and usage | 3 | CHALLENGE each | 24 |
| Step 3, operations | 3 | CHALLENGE each | 21 |

All 92 findings were answered. Each fix is recorded with its test in the reply that follows its review. Those after a step's last round are in that step's closing record, or below for step 3, and have not been reviewed.

| Step | Files |
|---|---|
| Design | `round-1` to `round-3`, and the build contract `round-4` |
| Step 1 | `round-5` to `round-8` |
| Step 2 | `round-9` to `round-12` |
| Step 3 | `round-13` to `round-15`, and below |

## What the slice built

`relay dashboard`: one project in a browser. It reads and decides nothing (D-23), is local by default (D-24), and is server-rendered from an optional extra (D-25).

- **The server.** Two ways of being reached. Local: loopback only, as private as the machine, with a token on request. Published: behind a TLS proxy, with a token, taking requests from that proxy alone. Every read is in a read-only transaction of the one project. A strict Content-Security-Policy; everything shown is escaped; named fields only.
- **Roadmap.** Every feature with its stories, criteria and behaviours; apart, what holds the project's place, what stops a feature, who approves its stories, and whose each gate is. Each behaviour's evidence. A page for each gate, with what it showed when it opened.
- **Ledger.** The latest window with its history, filters by what an event concerns from what was recorded then, who acted as the event says, and new events over server-sent events with a cursor that resumes.
- **Conversations.** Reviews of roadmaps, round by round, with the outcome, what people decided, and what arrived late kept apart; analyses, questions with their answers, decisions, sessions.
- **Usage and cost** (scenario 12). The whole, each feature, each story with its feature's own work apart, the Interpreter's turns, each provider, each model asked for, charges a provider did not divide, and every call.
- **Operations.** What waits for the person with the command for each, features with theirs, workers, work owed, calls in flight, budgets, policies, and the queues: the record from PostgreSQL, and Redis only looked at.

## Step 3's last round, fixed without review

- **S7-S3-3.1.** The two commands of extend-then-retry are each a command as typed. That they are run in order is said beside them.
- **S7-S3-3.2.** Work held by a worker whose lock has gone says that, and that its call may still answer. It promises nothing of what recovery does. A test runs recovery after it, and the person is asked.
- **S7-S3-3.3.** An expected output is shown from its first character: it is in an element of its own inside the preformatted block. A test parses the page and compares the text with the contract.
- **S7-S3-3.4.** The operations page does not read what a failed final check's runs printed: the inbox's read takes `with_output=False` for it.
- **S7-S3-3.5.** After Redis is looked at, the installation's term is read again. If the control plane changed meanwhile, transport health is unknown for that page.

## Reservations

**No step is accepted,** and the last fixes of each are unreviewed.

**Outstanding, and the Product Owner's.**

- **The browser check has not been done.** The shipped script under its Content-Security-Policy, with 201 existing matches, an event during the handoff and a reconnect, compared with the filtered ledger. Asked of the Product Owner in three reports. Until it is done, no browser has loaded these pages.

**Asked for and not built.**

- **A command taken from a rendered page and run through the command line from another project's checkout.** The builder and the selection are tested apart.
- **The clean-wheel test starting the installed command against a database and fetching a page,** and the published command started as a process with a public name distinct from its bind.
- **Scenario 12 rendered as HTML from a project with roadmap-level Codex work.** Its accounting is tested on rows given to the account.
- **A field list for each event type.** Payload fields are by family of event.
- **A TLS proxy that is a product, in a container.** The test's proxy is its own, and is given a bound socket.

**Fixed, and not driven through a page by a test.** A failed final check's card from the database; a worker's fault; a parked counterpart's call on its last slot; the three-candidate finding history; a reclaimed delivery; a real question under a story's filter; a real parked-call retry; the acceptance of other material; a revision that drops a story; a carried finding or request; a late ask.

**Gaps against the specification and the architecture, by decision.**

- **No decisions from the browser** (D-23): section 18's retry controls, pause, resume and cancel are commands shown.
- **No authenticated API** (D-24): the CLI and the dashboard read PostgreSQL.
- **One shared token,** no users and no roles. TLS is the proxy's. Local mode is as private as the machine.
- **What was written in a conversation is shown as written.** The dashboard excludes fields; it does not search text for secrets.

**Known, and looked into as far as its symptom.**

- **The Codex boundary suite fails intermittently on this machine.** Once in the full gate of step 2 and once in this slice's last, and in two of seven runs alone, each time on a different test. In the one failure read in full, the suite's own check "nothing of its making reached a listener on this host" reported that another address of this host could not be established. The suite looks for a non-loopback address of the host and listens on it. On this machine that address is `10.5.0.2`, on an interface that looks like a tunnel's. The likely cause is that interface coming and going, which is the machine's network and not Relay's code; this is an inference from one failure and is not established. Nothing of this slice touches the suite. The tests depend on the host's network, and that is a weakness of theirs. **Later, at slice 8's close, the cause was found in the code and the tests fixed:** the suite asks the machine for the addresses of its own name, which here fails now and then; a run then honestly does not pass, for a reason those tests are not about. They are now told the host has only loopback, as the two tests of address discovery already set their own answer. Six runs of six passed after, where one in three or four had failed.

## The gate

`make check` on `c6275c4`, the slice's last commit of code, in a separate checkout on 2026-12-02: lint and types passed; 1974 tests passed, 7 skipped, and 1 failed, in 50 minutes 43 seconds. The failure was `test_codex_suite.py::test_a_run_that_tried_nothing_does_not_establish_the_bound`, of the flaky suite described above. Run alone four times straight after, that file failed once, on another test, and passed three times. This is recorded as it was, and not as a pass.
