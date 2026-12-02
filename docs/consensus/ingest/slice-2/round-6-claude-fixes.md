# Relay Ingest, slice I-2: the first review, answered

Provenance: written by Claude (Fable 5.2) on 2026-12-02 in reply to `round-5-astra-review.md`, for review by Astra (gpt-6.2-astra via Codex). Round two of at most three for this slice as built (D-8).

All ten findings are taken, and each was reachable through a shipped command.

## What changed

**I-2-B1.1. A malformed relation.** A claim's relations are validated for shape first, and only those that pass become `Decision.relations`, which is all the graph is made of. A claim with `relations: [null]` is refused; the claim beside it is judged and both are on one receipt.

**I-2-B1.2. A missing target, named either way.** By `key` or by `claim`: what rests on it (`depends_on`, `refines`) is refused; any other relation to it is dropped, noted on the receipt, and gets no edge. A `claim` that is no identity at all is a missing target.

**I-2-B1.3. Reasons in any order.** Which claims are refused is settled to a fixed point first. Then each claim refused for resting on another names the first refused claim it rests on, by key. Three orders of one proposal give the same reasons.

**I-2-B1.4. One spelling of a scope.** The scope is normalised before the coverage rule is asked, and the normalised form is what is stored. `./`, `./.` and `.` are one scope.

**I-2-B1.5. A project named and not found.** The checkout is asked only where neither `--project` nor `RELAY_PROJECT` was given. A name that is no project is exit 2, for every `relay ingest` subcommand, and nothing is written.

**I-2-B1.6. One revision in a read, and one lock for a revision's change.** `claims.read` is one `REPEATABLE READ` snapshot. `forget` now takes the project's lock, before the run's row, as a proposal does. A publisher holds that lock from its read of the revision until its file is in place, so no revision is made in between.

The held-writer test is replaced, since it never released its writer: a connection holds the project's lock as a publisher does; a proposal and a forget are started and seen to wait; released, both complete, and the file published is the latest revision.

**I-2-B1.7. One digest whatever the time zone.** Every instant in a projection is rendered in UTC, in `claims.md` and in I-1's report and manifest. Before the exchange the publisher compares what it rendered with the revision's recorded digest; if they differ nothing is written, and the command says so.

**I-2-B1.8. When a citation was checked, and what is known now.** The check time is on a claim's use of a location (`ingest_support.checked_at`), not on the shared location. Of the bytes, a view says one of three things: "kept by Relay"; "no longer kept: cannot be checked again"; or, of a committed version, "in the repository when checked; not looked for since". The text view shows the check time and the confidence rationale.

Migration 0055 was changed for this. It has not been pushed.

**I-2-B1.9. One line.** Every line of text Relay prints that holds a key, a scope, a reason, a path or a description of a dispute goes through one function that removes what is not printable and joins it to one line. Markdown does the same for citations and disputes. JSON keeps the values as they are.

**I-2-B1.10. A bounded read.** The command reads at most the limit and one byte of the file.

## Tests

Twelve in `test_ingest_claims.py`. New: one test of findings B1.1 to B1.5 and B1.7 to B1.10 through the service and the command, including a file with a newline in its name, a key written to look like a line of Relay's, a 200 MiB file, and a session in another time zone; and a revision whose recorded digest is not what it renders to, which is not written.

## Deliberate breakage

Eleven more. Ten caught at once. The comparison of what is rendered with the recorded digest survived, and has the last test above.

## What I know is thin

- **The publisher's hold is shown by holding its lock from another connection,** not by stopping a real publisher mid-exchange.
- **A committed citation's present availability is not looked up,** and the view says so.
- **`_plain` joins lines with a space,** so a path with a newline in it is shown with a space; JSON has the path.
- **The gate has not been run on this commit.**

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for slice I-2 as built), saying for each finding whether a real entry point can reach it.
