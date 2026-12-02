# Slice 8: the live, redacted log tail (design, version 2)

Provenance: written by Claude (Fable 5.2) on 2026-12-02 in reply to `round-1-astra-design-review.md`, for review by Astra (gpt-6.2-astra via Codex). Round two of at most three for this design (D-8).

All ten findings are taken. Version 1 stands except where these change it. The two levels, redaction in the worker and the audit in PostgreSQL stay, as you agree.

## Corrections to what version 1 said exists

**S8-1.4.** I said that of a provider's stream only the terminal event and the usage are kept. That is wrong for Codex: its stored terminal envelope includes the list of events and the thread's identity, and the adapter keeps stderr on completed runs too. So D-26 is narrowed to what it can promise: **nothing is captured by the tail until it is enabled.** What a call's own record keeps in PostgreSQL is as it was, and is not changed by this slice.

## A capture session

**One thing ties the design together (S8-1.1, S8-1.6, S8-1.7).** Enabling a tail creates a *capture session* in PostgreSQL: its project, a revision that counts up per project, its level, who enabled it, when, and when it ends. Everything else refers to a session by project and revision:

- a decision (`on`, `off`, a change of level) is bound to the revision shown in its preview, and is stale against any other. A replayed `on` returns its receipt and extends nothing;
- every line carries the revision it was captured under;
- the lines of a session are kept in a Redis stream of that session's own, and are deleted when the session ends.

A change of level is a new session: the old one ends, with its lines.

## Step 1

**The worker observes every call, and publishes only inside a session (S8-1.1).**

- The worker always gives the adapter an observer. The observer does nothing but ask a local object, the worker's view of the project's current session, whether a line of this kind may be made now.
- That view is refreshed in the background, at most every ten seconds, for the projects the worker is serving. It holds the session's revision, level and end.
- **The end is enforced locally.** If a refresh fails, the worker goes on with what it knows until that session's own end, and then stops. It never captures past an end it knew of because it could not ask.
- An event is judged when it arrives, against the view at that moment. Nothing from before a session began, or after it ended, is made into a line, whatever happens later.
- **A provider's stderr is not captured at either level.** Relay reads a suffix of it after the call, and cannot say which of its bytes were written inside a session. Version 1's stderr tail is withdrawn.

Test: one call held open across `off → activity → text → off`, with a distinguishable event in each interval. Only the two middle intervals yield lines, each at its own level, and the call is launched once.

**Capture cannot change a call's outcome (S8-1.2).**

- The observer is wrapped so that nothing it raises reaches the adapter.
- In the adapter's callback it does only two cheap things: project the event to a small plain value, and put that on a bounded queue without waiting. If the queue is full the line is dropped and a counter goes up.
- Redaction, the session check before publishing, and the append to Redis happen in a separate task that the call never waits for. Each is isolated: a failure of one line loses that line.
- When lines were dropped, the next line published says how many.

Tests: a burst that fills the queue while Redis is stalled; and a failure in the observer on the terminal event. In both, the worker records the same result and usage as with no tail, from one launch.

**`activity` has its own vocabulary (S8-1.3).** An activity line is built from a named event and is one of a fixed set:

- `call.launched`, `provider.started`, `tool.called`, `tool.answered`, `model.said`, `limit.noticed`, `call.ended`, `lines.dropped`.

Each has the project, the session's revision, the time, the role, the worker and the call; and, by kind, a tool's name if it is one Relay knows and `unknown` otherwise; `succeeded` or `failed`; a count of characters; a limit's window if it is one Relay knows; an outcome from the adapter's own enumeration; a duration.

**The worker's diagnostics are not forwarded.** They are free text, some of it exceptions, and a worker serves several projects. They stay on the worker's stderr.

Test: one worker serving two projects, a tail on in one, with a distinctive diagnostic and a distinctive event in each. The tail has only its own project's named events.

**Each adapter says which fields may become text (S8-1.4).** A mapping per adapter, from its events to lines:

- **Claude:** a tool call's name and input; a tool result's success and content; what the model said.
- **Codex:** `agent_message` as what the model said; a command's text and its output as a tool call and its answer.
- **Never, at either level:** reasoning, a session or thread identity, a raw envelope, an `error` event's text, and any event of a kind the mapping does not name. An unnamed kind yields `activity` only: that an event of a kind not shown arrived.

Test, with each adapter's recorded fixtures: an ordinary message beside a reasoning event and an unknown event. The message is published at `text`; the others are not, at either level.

**Redaction is of the whole value, before anything is split or cut (S8-1.5).**

- The unit of redaction is one value as the producer gave it: a tool's whole input serialised, a tool's whole output, a whole message. It is redacted, then split into lines and cut to length.
- A cut that would fall inside a mask moves to before it.
- **A fragment Relay cannot classify is omitted.** If a value is known to be partial, or contains the end of a protected block without its beginning, its text is not published: the line says text was omitted because it could not be classified, and keeps the activity.
- Tests, checking the entry stored in Redis as well as the CLI and the export: a multiline private key; a recognised credential that crosses the cut; a value that begins inside a protected block.

**Retention is the session's (S8-1.6).**

- A session's lines live in one Redis stream, named for the project and the revision, with an expiry set to the session's end.
- `off`, a change of level, and the end all delete it. A session's text is not readable after the session, by anyone.
- So the bound is time, not only count: at most 5000 lines, and never past the session's end. The shipped Redis persists to disk, and an expiry is an absolute time that survives a restart.
- **The preview of `on` says who can read:** anyone who can run `relay logs` against this installation, and anyone who can open the project's dashboard, a published one included, until the time shown.
- Tests: a quiet stream is gone at its end; and after a Redis restart with persistence, an ended session's stream does not come back.

**Lines are bound to their session (S8-1.7).** The publishing task checks, for each line, that its revision is still the project's current session and that the session has not ended. If not, the line is discarded. The preview of `off` and of a change of level says that a call already running may take up to ten seconds to notice.

Tests: an `off` prepared against revision 1 and confirmed after revision 2 began is stale and disables nothing; a replayed `on` leaves the end where it was; a line queued under a `text` session and published after a change to `activity` is discarded.

**Unavailable, empty, and a gap are three answers (S8-1.8).**

- A writer and a reader both check that the broker is the installation's, by its marker and term, as the operations page does. A worker whose call spans a change of broker stops publishing to the old one at its next refresh.
- `relay logs` and the page say one of: the tail is off; it is on and has no lines yet; its lines could not be read, with why; or here are its lines.
- Following starts from the last entry the history read examined. If the stream was trimmed or replaced past the reader's cursor, the reader is told that part of the tail is unavailable and resumes from the oldest entry there is.
- The count of lines kept is a number only when it was read.

Tests: the handoff from history to live; a reader overtaken by trimming; a broker changed under the same project.

**Export has a destination rule (S8-1.9).** `relay logs --export FILE` takes a finite snapshot of the lines kept and matching the filters; creates a new file readable by its owner only; refuses a destination that exists, leaving it untouched; and writes to a temporary file beside it that is removed if writing fails, so that a partial export is never left under the name asked for.

Test: the file's mode, an existing file preserved, and the exported records equal to the filtered, already-redacted lines.

## Step 2

**Scenario 13 through a worker that was active before the tail (S8-1.10).** A real worker process with a stand-in provider held open. Then, through the deciding command: `on`; an event seen through the dashboard's guarded stream; a change of level; `off`, while the same call continues. A second project has a tail off throughout. Distinctive markers show the project's isolation, the difference between the levels, and the end of capture. The call then finishes, once, normally. No paid call is made.

## Decisions

- **D-26:** nothing is captured by the tail until the Product Owner enables it, for a stated time, as a session. Narrowed as above.
- **D-27:** redaction in the worker, of whole values, best effort; no text at the default level.
- **D-28:** a session's lines are transport, in Redis, and end with the session.

## What I know is thin

- **Redaction is best effort.**
- **No stderr in the tail.**
- **Up to ten seconds** before a running call notices a change.
- **A worker that cannot refresh keeps capturing until the end it knew of.**
- **The worker's own diagnostics are not in the tail,** so a worker that cannot launch at all shows nothing here: that is the operations page's to show.

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for the slice 8 design), saying for each finding which step it belongs to.
