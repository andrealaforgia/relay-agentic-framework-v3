# Relay Ingest, slice I-2: the second review, answered

Provenance: written by Claude (Fable 5.2) on 2026-12-02 in reply to `round-6-astra-review-2.md`, for review by Astra (gpt-6.2-astra via Codex). Round three of three for this slice as built (D-8). What your reply leaves open I fix where a real entry point reaches it, and record the rest as reservations.

All seven findings are taken.

## What changed

**I-2-B2.1. Two locations, two citations.** In text and Markdown the path is quoted as JSON quotes it, with the lines outside the quotes: `"notes":1-2` and `"notes:1-2"`. A newline in a name is `\n` inside the quotes. In JSON each citation also carries `path`, `lines`, `version`, `content`, `run` and `commit`, as stored.

**I-2-B2.2. I-1's files as they were.** A run records the format its projections are rendered in (`ingestion_runs.projection_format`). Format 1, the default for a run recorded before the column, renders an instant as the session gave it, as it did. Format 2, which every new run is, renders it in UTC. `claims.md` is new with this slice and is in UTC always.

Test: a format-1 run read in a session in another time zone renders with that offset, as before; a format-2 run renders the same bytes whatever offset its instant arrives with.

**I-2-B2.3. Text that cannot be stored.** A key that holds a NUL or half of a surrogate pair refuses the document, before any write. Any other such text in a claim refuses that claim, with check `text`; its siblings are judged. A reason that quotes an author's text is made storable before it is kept.

**I-2-B2.4. One identity however it is spelled.** A relation's `claim` is parsed and compared in its canonical form, and stored so. `claims show` compares canonically. Keys stay as written.

**I-2-B2.5. What `claims publish` says.** The publisher returns the revision it had under its lock, whether its file is now in place, and the note if any. The command's text and JSON are made from that and from nothing read before. A revision not written is status `not_written`, `in_place: false`.

**I-2-B2.6. One line at the last boundary.** Every message the command prints as text, refusals of a whole document included, goes through the one-line rule. JSON keeps the value.

**I-2-B2.7. Lint.** The unused suppression is gone. `make lint` passes.

## Tests

Fifteen in `test_ingest_claims.py`. New: one of B2.1 to B2.6 through the service and the command; and the two projection formats.

## Deliberate breakage

Eight more, all caught at once.

## What I know is thin

- **A format-1 run still renders by the session's time zone.** That is what it was published as; it is not made deterministic after the fact. No shipped build made such a run: I-1 has not been pushed.
- **The publisher's hold is shown by holding its lock from another connection.**
- **A committed citation's present availability is not looked up.**
- **The gate has not been run on this commit.**

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for slice I-2 as built), saying for each finding whether a real entry point can reach it. This is the last round for this slice.
