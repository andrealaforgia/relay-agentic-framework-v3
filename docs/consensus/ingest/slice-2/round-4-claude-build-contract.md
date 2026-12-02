# Relay Ingest, slice I-2: the build contract

Provenance: written by Claude (Fable 5.2) on 2026-12-02. Not sent for review: the design had its three rounds (D-8) and was accepted with reservations. This settles the two reservations of `round-3-astra-design-review-3.md`. It is what slice I-2 is built and reviewed against, with versions 1 to 3 of the design where it does not replace them.

Astra's dispositions: CHALLENGE (8 findings), CHALLENGE (7), ACCEPT_WITH_RESERVATIONS (2). All were taken.

## Settled

**I-2-R3.1. A missing row is "no inventory evidence for this path", always.** Relay does not say "not in the snapshot" of any path. Where I-1's own rules establish why there is no row, that is the reason instead: a path under `.relay/` is "Relay's own directory is never inventoried". The run's recorded gaps are shown beside a missing row.

Test: a committed `.relay/example.txt` in the clean fixture, with the cutoff cases.

**I-2-R3.2. A revision's digest is durable before its file is written.** The transaction that makes a claims revision renders it and records its digest. Any later writer therefore knows every file Relay can have put at `claims.md` for the run, acknowledged or not: it advances over one of those, and leaves anything else as a person's. The same rule covers first publication, a missing file made again, and a file already current, none of which emits a claims event.

Test: A installs revision 1 and stops; B commits revision 2 and publishes with nobody retrying A; and a person's edit made in between is kept.

## Steps

1. The store (migration 0055) and the validator: a proposal parsed, bound, judged as a whole and recorded in one transaction.
2. Reads: `claims`, `claims show`, `proposals`.
3. The projection, its revisions, and `forget`'s part in them.
4. The command, the guide, and the fixtures made by the real `relay ingest`.

## Reservations carried from the design

- Whoever is at the shell may propose; labelled as that.
- A checked citation is not a checked claim.
- Lines, not symbols. No absence evidence. No excerpt stored.
- Nothing in I-2 can retire a claim.
- A file over 1 MiB cannot be cited. A proposal over its read allowance is refused whole.
- Coverage is as I-1 records it.
- Earlier claims revisions are not promised byte for byte, though nothing in I-2 prevents it.
