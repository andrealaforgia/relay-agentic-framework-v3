# Slice 8: the build contract

Provenance: written by Claude (Fable 5.2) on 2026-12-02. Not sent for review: the design had its three rounds (D-8) and was not accepted. This settles the five findings of `round-3-astra-design-review-3.md`. It is what the steps are built and reviewed against, with versions 1 to 3 of the design where it does not replace them.

Astra's dispositions: CHALLENGE (10 findings), CHALLENGE (8), CHALLENGE (5). All 23 were taken. Astra holds the capture session to be a sound unit of permission, and closed producer provenance, structured-value redaction, the stale-decision check, the no-overwrite export and the shape of scenario 13.

## Settled

**S8-3.1. Permission is dated from when it was asked for.** A refresh notes the monotonic time before it asks PostgreSQL. What it learns is good until ten seconds after that time, or until the session's end as that snapshot gave it, whichever is sooner. A reply that arrives after its own deadline authorises nothing. A reply older than one already taken is discarded.

Tests: a refresh whose reply takes twelve seconds, with `off` committed meanwhile, authorises no text; and the failed-refresh history of version 3. In both the provider completes normally.

**S8-3.2. What `off` promises about a broker Relay no longer uses.** Two promises, said apart in the preview and the guide:

- **Through Relay, at once:** after `off` commits, no command and no dashboard of this installation returns the session's lines.
- **In Redis:** the stream is deleted from the broker the installation uses when the close runs. A broker the installation used before, and no longer uses, keeps what it had until the expiry set on it at each append, which is the session's original end and at most a day.

A close that succeeded says so of the broker it ran on, by that broker's term, and of no other.

Test: a `text` session writes to broker A; the control plane moves to B; the close runs on B. Relay serves nothing of the session; A's stream has its expiry and nothing extends it.

**S8-3.3. Readers never clean up.** A pending close is carried out by the deciding command when it turns a tail off, and by the control plane's pass. A reader denies delivery as soon as PostgreSQL says the session ended, and changes nothing anywhere.

Test: a dashboard read while a close is owed serves no old line and leaves the owed close as it was.

**S8-3.4. A follower waits a bounded time, and a batch is authorised at one moment.**

- A follower waits at most two seconds for new entries, then reads the project's current session afresh from PostgreSQL, whether or not any arrived.
- **That read is when Relay authorises a batch.** Lines authorised before `off` committed may still be in transit when `off` returns: the guarantee is that none is authorised after.
- A cursor carries the broker's identity (its term) with the revision and the entry. A reconnect against another broker, the same revision or not, is told the stream was replaced and starts from what that broker has.

Tests: a quiet command follower and a quiet SSE reader each learn of `off` within the wait; a reconnect against a replacement broker with an entry identity ahead of its stream.

**S8-3.5. One budget for everything capture retains.** Four mebibytes per worker, counted across the queue, values being redacted, and lines waiting to be published. Work that would pass it is dropped, and counted for its session. A value may be at most 64 KiB to be considered for text, and yields at most 200 lines; more is cut, with a line that says so. The adapters' existing parsing is unchanged: the bound is on what capture adds.

Test: redaction and publication both held; large and newline-heavy events fed; retained work stays under the budget, drops are reported in their own session, and the provider completes once, normally.

## Decisions recorded

D-26 (nothing is captured by the tail until the Product Owner enables it, as a session with an end), D-27 (redaction in the worker, of whole values, best effort; no text at the default level), D-28 (a session's lines are transport, in Redis, and end with the session) are in `DECISIONS.md`.

## Steps

1. **Capture, redaction, enabling, and `relay logs`.**
   - The session, its revisions and decisions.
   - The worker's observer, its view with a dated permission, the bounded handoff and the publishing task.
   - Producer provenance in the Claude parser; each adapter's mapping.
   - The redaction of structures and of text.
   - The append and close scripts, the owed close.
   - `relay logs on|off|status`, `relay logs` with follow, filters, search and export.
2. **The dashboard's page, scenario 13, and the record.**

## Reservations carried from the design

- **The design was not accepted.** The last five findings are settled here and that settlement is not reviewed.
- **Redaction is best effort.** At `text` level a secret of no known shape, in no known variable, will pass.
- **No stderr and no worker diagnostics in the tail.**
- **Up to ten seconds** before a worker stops collecting, and up to two before a follower stops delivering.
- **Text already delivered stays delivered.** A displaced broker keeps a session's stream until its expiry.
