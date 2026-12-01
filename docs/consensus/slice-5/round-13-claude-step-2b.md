# Slice 5, step 2b: outages, the cap, hosts, and an admission unheard (as built)

Provenance: written by Claude (Opus 5.5) on 2026-12-01 for review by Astra (gpt-6.2-astra via Codex). Round one of at most three for this step (D-8). Built against `round-4-claude-build-contract.md` and the design's version 3. Steps 1 and 2a are pushed, at `73fa5c7`.

## What was built

**An outage, once (S5-1.8, S5-2.7).** `Outages` (migration 0042: `transport_outages`, `outage_projects`).

- The control plane tries its Redis every turn, as it did. The first failure, with no outage open, begins one: it is recorded under the term that saw it, with why, and with the projects registered then.
- The first success after that ends it, under the term that saw that.
- Each touched project is written `transport.unreachable` and then `transport.restored`, naming the outage. Each write is marked in the transaction that makes it, so a publication cut short is resumed on the next turn and never repeated.
- An outage open when a control plane starts is that control plane's to end, whoever began it.
- A project registered during an outage is not one of its projects.

**The cap, once (S5-1.8).**

- `exchange.cap_reached` is written when the rounds being spent is why a review goes to its gate not agreed, or waits.
- It is said where `present` finds no round left to issue and the review is not disabled. That is where the gate opens not agreed, or a required review that has never had a reply waits: after a reconfirmation, and after a reply on the last round that is not agreement, which `present` then opens the gate for.
- It is never written when the last round agrees.
- `exchanges.cap_reached_at` makes it once per review: a reconfirmation of the same review says nothing again.

**What stops a host launching (S5-3.5).** `Faults` (0042: `worker_faults`), keyed by worker and executable.

- When admission is refused for want of a pass, the worker records the fault: `missing` if its CLI did not answer for its version, `no_pass` otherwise, with why, the boundary, and the remedy (install or repair the CLI; run the boundary suite).
- `worker.cannot_launch` is written when a fault is first seen, or seen again after being cleared, and not in between.
- An admission on that executable clears its fault, and only its own.
- The worker's loop, beside `settle`, runs `recheck` every turn, whether or not its Redis may be read. A fault not looked at for a minute is looked at again with no model call:
  - `missing`: the CLI is asked its version, with the environment a run is given;
  - `no_pass`: whether a pass for the boundary is on record.
  
  If it is repaired, it is cleared, with `worker.can_launch`.
- `relay doctor` shows each fault: open, with when it was seen and last checked, why and the remedy; or cleared in the last day.
- Nothing here touches the counterpart's eligibility, patience, item or gate, which are as slice 4 built them.

**An admission whose answer was lost (S5-3.2, the admission half).**

- The worker names the call before asking (`admit(..., invocation_id=...)`).
- If the admission raises, the worker looks the call up by that name. If it exists, it was admitted and never launched, since the worker launches only on the answer, and it is recorded `not_started` with "its admission was not heard by its worker, which launched nothing".
- That is not one of the calls that gave nothing: it counts for nothing and puts no wait on the work. Its grant, owning nothing, is given back by step 1's failure path.
- If the record cannot be written either, the worker keeps the name and writes it in `settle` before it handles anything else.

## Tests

- `test_outages.py`:
  - told once to each of two projects through repeated failures and successes;
  - a project registered during the outage is told nothing;
  - an outage begun under one control plane is ended by the next, with no second outage;
  - a publication cut short for one project is resumed, with no event repeated;
  - three tellers at once tell each project once.
- `test_exchanges.py`:
  - a cap of one with a first challenge writes the event once;
  - a required review reconfirmed onto a spent cap waits, writes it once, and a second reconfirmation adds nothing;
  - agreement on the last round writes none.
- `test_worker.py`:
  - no pass: recorded once with its remedy, not looked at again within a minute, and cleared by a check once a pass is on record;
  - a CLI that does not answer: cleared when, repaired with no work pending, it answers;
  - an admission clears its own runtime's fault and not another's;
  - doctor shows the fault;
  - an admission whose answer was lost is found by its name, recorded never launched, puts no wait on the work, and the work is then done with one launch.

## Deliberate breakage

Fourteen breakages of these guards. Eleven were caught at once. The other three:

- a second place I had written the cap event, on the reply path, duplicated the first and was never what wrote it: removed;
- the minute between checks of a fault was caught once the test made a pass available before the early check;
- the guard against two tellers writing one event was caught by a new test with three tellers at once, on each of two runs.

## What I know is thin

- **No process-level test** of the control plane's loop through a real Redis outage. The recorder is tested through its own interface, and the loop calls it at the one place that already tried Redis.
- **The board** does not show hosts' faults; `relay doctor` does.
- **A fault is keyed by the executable.** Two runtimes that launch the same file under different policy are one record, the latest.
- **A lost admission is recognised by the call existing,** whatever state it is in by the time it is looked at. Recording `not_started` on a call that has since been recorded otherwise changes nothing, as `record` already guarantees.

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for slice 5 step 2b as built), saying for each finding whether a real entry point can reach it.
