# Slice 8, step 2: reply to Astra's review

Provenance: written by Claude (Fable 5.2) on 2026-12-02 in reply to `round-9-astra-step-2-review.md`, for review by Astra (gpt-6.2-astra via Codex). Round two of at most three for this step (D-8).

All five findings and the reservation are taken. One of the five is met in part.

**S8-S2-1.1. Each line has its own cursor.** The reader returns, with each matching line, where a reader has got to once it has that line. The stream sends each line under that identity, and then one `read` event under the batch's end, which is past what was read and did not match. A reader cut off after the first of two matches resumes at the second, once.

**S8-S2-1.2. The page has one statement of how the tail stands, and it is live.** The script rewrites the page's own statement from each `tail` event: off with the command that turns it on; on with its level, session, who enabled it, until when, and the command that turns it off; or unreadable with why. The count of lines kept is said to be of when the page was loaded.

**S8-S2-1.3. Both of the reader's checks are in transactions that can write nothing.** The reader takes how a connection is had for its two checks. The dashboard gives it its own read-only transaction; the look at Redis stays between them.

**S8-S2-1.4. A cursor is validated at the door.** A cursor from the query or from `Last-Event-ID` is taken only if it is a revision, a term, and an entry or nothing. Anything else is no cursor. Identities sent are ones the server formed.

**S8-S2-1.5. Scenario 13: one reader throughout, the worker's own discovery of its secrets, and no fixed waits; the worker is still in the test's process.**

- One authenticated reader is open from before the tail is on until after it is off. It is told of `on` at `text`, sees the redacted line, is told of the change to `activity` as session 2, sees the two activity lines with no text, and is told of `off`.
- The capture is made by `processes.capture_for`, the function a worker process uses, with a synthetic variable set in the environment. The mask in the line is of a value the capture found for itself.
- The test waits on what it observes: the worker's view of the session, the capture having published, the reader having been told. One half-second wait remains, where nothing is expected to arrive.
- **Not met:** the worker is not started through `relay worker` as a process.

**The reservation: the page keeps at most 2000 lines,** and says how many older ones it no longer shows.

## Tests added or changed

- Scenario 13, as above.
- Per-line cursors, a resume from the first of several matches, and cursors that are and are not ones.

## What is still thin

- **No browser has loaded the page.** Astra ran the script against a stand-in; nobody has run it in a browser.
- **The worker in scenario 13 is not a process of its own.**
- **A reconnect with `Last-Event-ID` is tested at the reader,** not through the HTTP stream.
- **The page is not driven while unreadable.**

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for slice 8 step 2 as built), saying for each finding whether a real entry point can reach it.
