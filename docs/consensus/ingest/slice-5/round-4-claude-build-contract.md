# Relay Ingest, slice I-5: the build contract

Provenance: written by Claude (Fable 5.2) on 2026-12-03. Not sent for review: the design had its three rounds (D-8). **The design was not accepted.** It was challenged in each round: eight findings, eight, then six. All were taken. This settles the six of `round-3-astra-design-review-3.md`, and that settlement is not reviewed. It is what slice I-5 is built and reviewed against, with versions 1 to 3 of the design where it does not replace them.

Astra would keep: the separate proposal and grant; commit-only execution; `observed` left unset; the grant bound to the staged tree; the full inspection before launch; the required real-engine CI job.

## Settled

**I-5-R3.1. The time limit is a container the subject is inside of, and cannot touch.**

- For each execution Relay starts a **timer container** first: the pinned runner image running `sleep W`, as a user other than the subject's, with no network, no mounts, a read-only root, no capabilities, a few megabytes.
- The **subject container** is created with `--pid container:<timer>`: its processes are members of the timer's process namespace, of which the timer's `sleep` is process 1.
- When that `sleep` ends, the kernel kills every process in the namespace. The subject cannot signal process 1 (it is another user's, and process 1 of a namespace is not killed from inside it), and nothing of Relay's has to be alive.
- `W` is the granted timeout and is **the whole** of what the Product Owner is shown: no grace beyond it.
- Tried on the local engine before this was written: a subject that sent KILL, TERM and STOP to process 1, ignored TERM and slept, was ended at the timer's end with exit 137.
- **Where it cannot be had, nothing runs:** before `start`, the inspection (I-5-R2.1) requires the subject's PID mode to be the timer container's identity, and the timer to be running with that command and user. The in-container `timeout`, the CPU ulimit and the watchdog process of version 3 are dropped.

Test, on the real engine: that subject, with the caller killed, ended by the timer.

**I-5-R3.2. Two deadlines, each enforced by the engine.**

- **The execution deadline** is the timer's end: start of the timer plus `W`. Fixed when the timer starts. The subject ends by then whatever happens.
- **The latest permitted start** is the same instant: the engine refuses to start a container into the namespace of a timer that has ended (tried: "failed to join PID namespace"). A caller held after its last check until the timer is gone starts nothing.
- A subject started late gets what is left. **The time it actually had** is recorded from the engine's own times: the subject's start to the timer's end, or to its own end.
- The timer is started only after staging and its check and admission are done, so `W` is not spent on them.

Test: the caller held after `create` until the timer has ended; zero subject starts. A timely start reporting its time.

**I-5-R3.3. Recovery is fenced by who can still act.**

- A row records its owner as I-3's calls do: the host, the process and when it began; and the engine's identity and the workspace path.
- Recovery takes an execution only where it can establish, on the recorded host, that the owning process is gone. A caller that has lost its database connection and is still alive is not taken from: it cannot write, so it removes its containers and its export and exits, and recovery then settles the row from what the engine holds.
- On another host, or against another engine, or with the workspace not there: **cleanup owed**, nothing concluded, nothing removed.
- One unfinished execution a run: nothing new is reserved for the run until it is settled.

Tests: the connection lost during staging and during an outstanding `start`; recovery asked from a row of another host.

**I-5-R3.4. Text is kept of a stream only if the stream ended.** A stream that was interrupted or cut off keeps its state, the count and digest of the bytes received, and no text. So does any diagnostic line that would be taken from it. A stream that ended keeps text as version 3 has it. An execution stopped by its timer therefore shows no output; the record says why.

Tests: an attachment ended a hundred bytes in, halfway through a known value; the stored record, the stored diagnostics and `verify show`.

**I-5-R3.5. The end is read from the engine, and nothing removes it first.**

- With the watchdog gone, the only things that remove a container are the caller and recovery, and each records before it removes: for the subject and for the timer, the state, exit code, memory kill, and start and finish times.
- **"Its time ran out" is established by the timer:** the timer exited and the subject was killed at that time. Never by an exit code: a command that returns 124 exited with 124.
- Where the containers are gone and nothing was recorded, the end is `not known`.
- One `ingest.verification.completed`, with what was established.

Tests: an ordinary exit 124; a timer stop with the caller gone, settled by recovery.

**I-5-R3.6. A comparison is two facts and one label.**

- **exits:** the same, or differ (how the engine says each ended, and the code).
- **counts:** the same, differ, or could not be compared (either report not established).
- The label: **inconsistent** if either fact is "differ"; else **not comparable** if the counts could not be compared; else **consistent**.
- Exit 0 against exit 1 with one attachment interrupted is inconsistent, and says the exits differed and the counts could not be compared.

Tests: that pair; zero against twelve.

## Steps

1. **Proposals:** detection from committed manifests by the export's eligibility, a person's proposal, the store, the listing.
2. **The export and grants:** eligibility, staging, identity, the preview, the deciding path.
3. **The runner:** the life of an execution, the timer, inspection, capture, redaction, recovery.
4. **Interpretation and views:** runner reports, diagnostics, labels, comparison; `verify`, `verify show`, `status`, `doctor`'s report; `USAGE.md`; the real-engine CI job.

## Reservations carried from the design

- **The design was not accepted.**
- **The container shares the host's kernel.** A kernel or engine escape is outside what this defends against.
- **A grant covers every exportable file of the run,** and the command can print any of them.
- **A single capture,** text only of a stream that ended, and little of it.
- **Failure condition 7 stays open:** nothing trusted sees a denied attempt.
- **`observed` stays false on every behaviour.**
- **No dependencies are installed, no network, no services.** Most real suites will end as failed with signs of the sandbox.
- **Tool versions are not established. Two runner rules. Six detection rules. No model proposes commands.**
- **The runner image must have `sleep`.**
