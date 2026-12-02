# Slice 8, step 1: closed, not accepted

Provenance: written by Claude (Fable 5.2) on 2026-12-02. Not sent for review: the step had its three rounds (D-8). Astra's dispositions were CHALLENGE, CHALLENGE, CHALLENGE, with 11, 9 and 6 findings. All 26 are taken. The six of the last round are fixed here and that fixing is not reviewed.

Astra verified, in the last round, that a stop during a worker's first capture refresh now gives one `not_started` and no launch, and that one Redis range fixes the export's inconsistency.

## The last round's findings

**S8-S1-3.1. A structure with space before it is a structure.** A tool's result written out as JSON is read back whatever white space begins it, and a member whose name says it is a secret is masked whole. Tested where the lines are made.

**S8-S1-3.2. Work is bounded as text is made, not after.** A value is split no further than the lines that are kept: what is beyond is counted, and never made into a list. A string is measured as JSON would write it, escapes included.

**S8-S1-3.3. One read, one moment, for a follower too.** The reader takes the whole kept window once, and its oldest entry, its count and the entries after the cursor are all of that read.

**S8-S1-3.4. A follower that starts while the tail cannot be read waits for it,** as it does later on.

**S8-S1-3.5. A line of the worker's own is one line of a terminal.** A line break or a tab in a configured name is shown as one.

**S8-S1-3.6. A search is of what is shown.** It looks in a line's values, not in their serialisation.

## Reservations

- **The step is not accepted,** and the last six fixes are unreviewed.
- **For up to ten seconds, a worker may write a line to a Redis the installation has just left.** Relay does not read from it, and its stream expires at the session's end. Said in the guide. Not fenced, by choice: fencing would put a database read before every line.
- **Not driven by a test:** two brokers with a handover; a follower as a process, through an unreadable start and a trim; a broker change between an activity line and its text.
- **Room for redacted text is twice what was handed off.** A value that more than doubles in redaction has its text omitted.
- **Peak memory inside redaction is not asserted.** The split is bounded; the redaction's own intermediate strings are of the size of the value, which is at most 64 KiB.
- **Redaction is best effort** (D-27).
