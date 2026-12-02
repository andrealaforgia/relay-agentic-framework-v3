# Slice 8: the live, redacted log tail (design, version 3)

Provenance: written by Claude (Fable 5.2) on 2026-12-02 in reply to `round-2-astra-design-review-2.md`, for review by Astra (gpt-6.2-astra via Codex). Round three of three for this design (D-8). What your reply leaves open I settle in a build contract, without a further round.

All eight findings are taken. Version 2 stands except where these change it. The capture session stays the unit of permission, and stderr stays out, as you agree.

## What `off` promises, at each of three moments

You are right that `off` is three things. The contract says what the Product Owner can rely on for each.

**1. Collection (S8-2.1): a worker stops collecting within ten seconds, whatever it can or cannot reach.**

- Each successful refresh gives the worker's view of a session a local deadline on its monotonic clock: the lesser of the session's remaining time and ten seconds.
- Past that deadline the worker's view is "no session". Events are discarded before their text is looked at, until a refresh succeeds.
- So a worker that loses PostgreSQL stops collecting within ten seconds, and does not go on to the session's original end. Version 2's rule to the contrary is withdrawn.

Test: a day-long `text` session turned off while the worker's refreshes fail and its provider goes on normally. No line is made from an event that arrives more than ten seconds after the last successful refresh.

**2. Storage (S8-2.2): a closed session's stream cannot come back.**

- Every key is named for the installation, the project and the session's revision.
- **Appending is one script in Redis.** It checks that the session has no *closed* marker; appends the line; trims to the cap; and sets the stream's expiry to the session's end, as an absolute time. If the marker is there, it appends nothing. There is no append outside that script, so no stream exists without its expiry.
- **Closing is one script too.** It sets the session's closed marker, which lasts longer than the longest session could have, and deletes the stream. A publisher paused after its last check and released after the close finds the marker, and appends nothing.
- **A close that Redis did not hear is owed.** The session's row in PostgreSQL records whether its stream has been closed in Redis. `off` commits in PostgreSQL first, so the session is over whatever Redis does. Whoever next touches the project's tail (a reader, a worker's refresh, the control plane's pass) closes any session that is ended and not yet closed. Until then a fresh read still serves nothing from it, by rule 3.

Tests: the paused publisher; and an `off` committed while Redis is away, closed when it returns, with a late append fenced.

**3. Delivery (S8-2.3): a fresh read serves only the session that is current, and an open reader is told when that changes.**

- A reader checks the project's current session in PostgreSQL each time it is about to deliver a batch, including after a blocking read returns. A batch of a session that is no longer current is not delivered.
- A reader's cursor is the session's revision and the stream's entry, together. A reconnect with a cursor of another revision is told the session changed, and starts at the current session's kept history.
- **The promise is narrowed to what Relay can keep:** after a session ends, no fresh read returns its lines. A completed export, and text a browser or a terminal already received, are with whoever received them. The preview of `on` says so.

Tests: an open follower across a change of session; a reconnect with the old session's cursor.

## Step 1, the rest

**Bytes and work are bounded before redaction (S8-2.4).**

- A value may be at most 64 KiB to be considered for text. The adapters know the size of each line they read before parsing it, and pass it to the observer with the event: a value from a larger line is activity only, with text omitted and said to be, and is never serialised or walked.
- The queue is bounded by bytes as well as by count: four mebibytes for a worker. A line that would pass it is dropped.
- Redaction runs off the event loop, in a thread. The loop that the provider's deadline runs on is not held by it.
- Drops are counted per project and session, and reported in that session's tail only.

Tests: a large nested input and a multiline output arriving while another call completes on time; and two projects, one dropping lines, whose loss the other's tail does not report.

**Who produced a piece of text is kept (S8-2.5).**

- Claude's parser makes the same event of a `user` block and an `assistant` block. It will say which. Only the assistant's text is "what the model said"; a tool's result is recognised as that; a user block that is neither is not published.
- For Codex, a tool item that starts is `tool.called`. Nothing says it answered unless a completion is seen, and none is inferred.
- **An event of a kind no mapping names is omitted, at both levels.** Version 2 said three things about this; this is the one.

Tests, through the adapters' actual callbacks: distinct user and assistant text; and a Codex tool start with no completion.

**Structured values are redacted before they are serialised (S8-2.6).**

- A tool's input is redacted as the structure it is: a member whose name suggests a secret has its value masked; every string in it is searched for the values Relay knows are secret, as the strings they are; and only then is it serialised.
- Where an adapter gives only an already-serialised value, Relay parses it back if it can and redacts the structure. If it cannot, it searches the text for each known value in its plain form and in its JSON-escaped form. Where even that distinction is lost, the text is omitted.

Test: a known secret containing a quote and a backslash, in a member with an innocent name. The decoded entry in Redis and the decoded export have the mask and not the secret.

**A decision is bound to the state shown, not only the revision (S8-2.7).** A session that runs out keeps its revision and changes state. So a decision carries the latest revision and whether it was active, ended or turned off when shown, and is checked against both under the deciding lock. The latest revision is kept while no tail is on.

Tests: an `on` previewed as replacing an active tail and confirmed after that tail ran out is stale; the original `on`, replayed after its session ended, returns its receipt and leaves capture off.

**An export never overwrites (S8-2.8).** The temporary file is created readable by its owner only, from the start. It is published by making the destination a link to it, which fails if the destination exists, and then removing the temporary name.

Test: two exports raced to one absent path. One succeeds with its whole contents; the other says the destination exists.

## Step 2

**Scenario 13, with a secret beside ordinary text.** In the held-open worker history, the stand-in provider says a line that has ordinary words beside a synthetic secret Relay knows. With `text` on, the ordinary words and the mask beside them are seen through the dashboard's authenticated stream, before the level is changed. That is a live, redacted event from a call that was already running. The call's one normal completion, at the end, shows capture left it intact.

## What I know is thin

- **Redaction is best effort.**
- **No stderr in the tail,** and no worker diagnostics.
- **Up to ten seconds** before a worker stops collecting.
- **Text already delivered stays delivered.**
- **A close that Redis did not hear waits for the next touch,** and until then the stream exists, unread.

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for the slice 8 design), saying for each finding which step it belongs to. This is the last round for the design.
