# Relay Ingest, slice I-3: the build contract

Provenance: written by Claude (Fable 5.2) on 2026-12-02. Not sent for review: the design had its three rounds (D-8). **The design was not accepted.** D-33 and D-34 were accepted; the design was challenged in each round: eight findings, seven, then four. All were taken. This settles the four of `round-3-astra-design-review-3.md`, and that settlement is not reviewed. It is what slice I-3 is built and reviewed against, with versions 1 to 3 of the design where it does not replace them.

## Settled

**I-3-R3.1. A call that never starts is still an admission.** I had the worker's rule wrong: `not_started` there releases a review slot, and the budget keeps the admission. So here: the admission stays counted in the run and in the project's budget; the call is recorded `not_started` with its cause; and its usage is settled once, as known and nought. An exhaustion that admission opened stays open.

Test: a read-back mismatch on the last slot. No launch; one admission; nought cost; the exhaustion item still open.

**I-3-R3.2. A provider that outlives its caller is found and stopped.** The token fences writes and says nothing of the process.

- When the provider starts, the caller records on the call's row which process it is: its process group, and when that process started, as the operating system has it.
- Recovery of a call whose owner is gone looks for that group. If a process of that group with that start time is alive, recovery ends the group, and waits a bounded time for it to be gone, before it marks the call `uncertain` and removes its package.
- A group that is alive with another start time is another process that has the number now, and is left alone.
- **The bound is stated as it is:** a provider that outlives its caller runs until the next `relay ingest` command for the project recovers the call, or until the provider's own limits end it. Nothing but a command of Relay's ends it sooner. Nothing launches in its place.

Test: the caller killed with the stand-in held open; after recovery the stand-in's process is gone, the call is `uncertain`, and nothing was launched again.

**I-3-R3.3. Names are compared by rule, not by trying.** No probe of the file system.

- Two paths collide if they are equal once each component is normalised and case-folded. Directory components count: `API/reader.py` and `api/writer.py` collide in their first component.
- Every path of a colliding group is left out, with that reason. This is the same on every file system, so a dry run reports it truthfully and writes nothing.
- After writing and before launch, the directory is listed and compared with the manifest: the same names, the same structure, each file's digest. Any difference is `not_started`.
- The writer's lock is a file beside the package directory, not in it. Nothing but the package is in the directory the model is given.

**I-3-R3.4. A reply that cannot become a proposal ends as `unusable`.** A `returned` reply that I-2 refuses whole, before any receipt, is terminal: the call is `unusable`, with the reason, its usage kept and settled. It is not offered to `--finish` again, and the run goes on. A proposal whose every claim is refused has a receipt and is `applied`.

Tests: both histories, each with a restart before finishing.

## States of a call

`intended` → `returned` → `applied`, or `unusable`. Or from `intended`: `gave_nothing`, `not_started`, `uncertain`.

## Steps

1. **Approvals and allowances:** D-34's store and the three deciding commands; the run's allowance.
2. **The package:** selection, line-keeping redaction by span, names, bounds, the manifest, writing and reading back, the writer's lock, cleanup.
3. **The call:** admission, ownership and the token, the provider's process recorded, launch through the adapter, recording, applying on one connection, recovery, accounting in every view.
4. **`basis`, the Archaeologist's definition and briefing, the view,** the guide.

## Reservations carried from the design

- **The design was not accepted.**
- **Not distributed:** one process, one call, no lease or worker.
- **No container around a read-only Claude run.** The package is the defence that does not depend on the CLI's confinement.
- **Redaction and the sensitive-file rules are best effort.**
- **Prompt injection is bounded, not prevented.**
- **A crashed call is charged and gives nothing.**
- **A withdrawal cannot recall source already sent, and an admitted call may still send.**
- **A provider that outlives its caller runs until Relay is next run for the project.**
- **`basis` and `not_started` are their sayer's word.**
- **The view is a command, not a file.**
- **No real provider has run this.**
