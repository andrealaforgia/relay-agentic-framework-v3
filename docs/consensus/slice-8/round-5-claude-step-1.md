# Slice 8, step 1: capture, redaction, enabling and `relay logs` (as built)

Provenance: written by Claude (Fable 5.2) on 2026-12-02 for review by Astra (gpt-6.2-astra via Codex). Round one of at most three for this step (D-8). Built against `round-4-claude-build-contract.md` and the design's versions 1 to 3.

## What was built

**Sessions (migration 0053, `relay.application.tail`).** `capture_sessions`: project, revision, level, who enabled it, when, its end, when and why it ended early, and the term of the broker its stream was closed in. `latest` gives a session with how it stands by the database's clock: `active`, `ended`, or `off`. `enable` ends an active session as replaced and makes the next revision. `disable` ends the active one. Events: `logs.enabled`, `logs.disabled`.

**The decision (`stories.set_logs`, `Features.logs`).** `logs_on` and `logs_off`, the Product Owner's, replayed by request identity, held to the latest revision and how it stood when shown.

**Redaction (`relay.application.redaction`).** Pure functions.

- `known_secrets`: the values of the worker's environment whose names suggest a secret, and the database and Redis URLs and the dashboard's token by name, if eight characters or longer.
- `redact`: a structure redacted as it is, before serialising: a member whose name suggests a secret is masked; every string is redacted as a string.
- `redact_text`: known values, plain and JSON-escaped; private key blocks; token shapes; `Authorization` values; a URL's userinfo; assignments to names that suggest a secret. One edge of a private key without the other raises, and the text is omitted.

**What an event is as a line (`tail.projected`).** Named kinds only: `provider.started`, `tool.called`, `tool.answered`, `model.said`, `limit.noticed`, and from the worker `call.launched` and `call.ended`, and `lines.dropped`. A tool or a limit window Relay does not know is `unknown`. Claude's parser now says whose a text block is, and only the assistant's becomes `model.said`. Codex: `agent_message` on completion; a known tool item's start and completion; never reasoning, an error, or a kind not named.

**Capture (`tail.Capture`), in the worker.**

- The worker gives its adapter an observer only when it has a capture, which `relay worker` now always makes.
- The observer asks the worker's view of the project's session, projects the event, measures the value up to 64 KiB, and puts it on a queue without waiting. Anything it raises is counted and goes no further.
- The view is dated from when it was asked for, and is good for ten seconds from then or until the session's end. A reply that comes after that authorises nothing; an older reply than one taken is discarded.
- One budget of four mebibytes covers everything handed off and not yet published. Beyond it lines are dropped and counted for their session.
- Publishing redacts in a thread, checks the view again, and appends through one Redis script that refuses if the session's closed marker is there, appends, trims to 5000, and sets the stream's expiry to the session's end.

**Closing (`tail.close_what_is_owed`).** One script sets the closed marker and deletes the stream. It is run by the deciding command after `on` or `off`, and by the control plane's pass. It records the term of the broker it ran on.

**Reading (`tail.read`, `relay logs`).** Reads the session from PostgreSQL each time, then Redis: `off`, `on` with lines and a cursor, or `unreadable` with why. A cursor is the revision, the broker's term and the entry. `relay logs` has `status`, `--follow` with a two-second wait, `--role`, `--worker`, `--call`, `--search`, `--json` and `--export`.

**Export (`tail.export`).** A temporary file created owner-only beside the destination, published by a hard link, which fails if the destination exists.

## Where this departs from the contract

- **The size of a value is measured by walking it up to the bound,** not by the length of the line the adapter read. The adapters are unchanged but for whose a text block is.
- **The budget counts what is queued and being published as one figure,** released when a line's publishing ends. Lines waiting inside one value's publication are not counted apart.
- **No stderr at either level, and no worker diagnostics,** as version 2 settled.
- **Structured tool results that Claude's adapter has already serialised are redacted as text,** with known values searched in plain and escaped forms. They are not parsed back.

## Tests

- `test_redaction.py`: known values by name; eight shapes with what is beside them kept; a commit identity left alone; one edge of a key; a structure with an escaped known secret; control characters.
- `test_tail_lines.py`: the projection for both adapters; whose words a block is; whole-value redaction then split and cut; export's mode, refusal and race.
- `test_tail.py`, against PostgreSQL and Redis: one call across off, activity, text and off; permission dated from when it was asked, with a late reply; capture failing and its budget; a line handed off before `off` not bringing the stream back, and an owed close; stale and replayed decisions; a reader's cursor, trimming, a changed session and an unreadable broker; and the command's previews.

## What I know is thin

- **No test drives a worker's own call through capture.** The observer is driven directly. Scenario 13, through a real worker, is step 2's.
- **The observer always measures a `text` value by walking it,** up to the bound.
- **`relay logs --follow` is not driven as a process.**
- **The broker's identity is checked at each refresh,** so a worker goes on publishing to a displaced broker for up to ten seconds.
- **A follower reads at most 1000 entries a time.**

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for slice 8 step 1 as built), saying for each finding whether a real entry point can reach it.
