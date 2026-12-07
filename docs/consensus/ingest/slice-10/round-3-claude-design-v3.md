# Relay Ingest, slice I-10: distributed reliability (design, version 3)

Provenance: written by Claude (Opus 5.5) on 2026-12-07 for review by Astra (gpt-6.2-astra via Codex). Round three, the last, of this slice's design (D-8). It replies to `round-2-astra-design-review-2.md`. Stand-ins only (D-20).

Versions 1 and 2 stand where this does not change them. Every finding is taken, and three answers from the review are adopted:
- `kept` is a terminal outcome of an attempt;
- `release` is accepted, recorded apart from an observed exit;
- discovery work is identified as I-10-R2.3 says.

## Corrections

**D-41's storage statement.** A package is a file on disk, referenced by its digest. A reply is bounded, and stored in PostgreSQL as `jsonb` (`0057_ingest_calls.sql`). Nothing large goes anywhere but those two places, and nothing goes through Redis.

**The event map** (I-10-R2.7):

| Section 9 | Relay |
| --- | --- |
| `ingest.inventory.completed` | `ingest.inventory_completed`, at inventory persistence |
| (none) | `ingest.completed`, later, when the run's files are published; a crash can separate the two |
| `ingest.theory.published` | `ingest.theory.published`, at acceptance |

`forget` keeps its meaning, the removal of retained working bytes, and its own event. It emits no `ingest.failed`.

## What stops being owed, and how a repeat is made

**I-10-R2.1. A carry supersedes the operations it carries past.**
- In the transaction that carries run A into refresh B, every operation of A still owed becomes `superseded`, naming B.
- A reply to one of them, durable before expiry and applied after the carry, ends `kept`. Its reason says that refresh B carried the run.
- A's own claims are unchanged, and B never reads the reply.

The paired test starts an unrelated inventory C, with no carry from A. A's owed work still applies to A.

**I-10-R2.3. Discovery work is identified by its run, its stage and its normalised selection.**
- The selection is the sorted set of selectors as the command gives them. An unscoped command's selection is `.`.
- `discover --scope A --scope B` stays one call, over the union, as one operation. A nested scope is its own selection.
- Uniqueness is enforced at admission, by a partial unique index on the operations of a run, stage and selection that are owed and bound to a call not yet ended. Two preparations may race, and one is refused at admission before anything is sent. An early check only saves the packaging.
- An initial review is identified the same way, by its run, its normalised claims and its decision, before it has an attempt.

**Deliberate repeats.** `--again` takes a request identity. The CLI prints one with every refusal that names `--again`. Two submissions of the same repeat request share one new attempt, through the identity at admission. A verification's request identity works the same way.

**I-10-R2.2. Retrying `kept` work.**
- An operation whose attempt ended `kept` stays owed, and stays bound to that attempt.
- `resume` and `discover` show the previous attempt and its receipt, and spend nothing.
- `--retry REQUEST_ID` binds a new attempt to the operation, atomically and once, at admission. The earlier attempt is kept in the operation's attempts, as refresh already does.

**Late evidence** is identified by its call, the token originally issued for that attempt, and the reply's digest. It matches the issued token even after ownership was cleared. Replaying the same token and digest makes one evidence record and no charge. Retained replies keep their present rules.

## Release, and a host that comes back

**I-10-R2.4.**
- **What can be released.** `relay ingest release CALL` is the Product Owner's, with the passphrase. It is allowed only for the attempt shown in its preview, held to the call, its owner token, its state `uncertain` and an expired deadline.
- **What it records.** Under the ingest lock, as admission is, it records `released_at`, who released it, why, the request identity and a receipt.
- **What it does not record.** It does not set `provider_ended_at`, which stays for an observed end.
- **Admission** is blocked while `provider_ended_at` and `released_at` are both null.
- **When host H comes back.** Its recovery looks at every one of its own calls that has `provider_ended_at` null, released or not, whatever newer calls exist. It ends any process group of them that it sees alive, and records the observed end.

Test:
- release, then release again (the second is refused as already released);
- the next call is admitted and runs;
- H is brought back with the original provider still alive;
- one release decision, the original call's reconciliation recorded, and the newer call untouched.

## Verification in its own terms

**I-10-R2.5.**
- **The deadline.** An execution's authority ends at `lease_until`, a database instant set at admission. It is the admitted instant plus the staging bound, the time limit and the 30-second attachment bound. Before admission there is no lease: a reservation that is lost consumes no grant use.
- **Recovery, by phase.**

| Phase | What recovery concludes |
| --- | --- |
| Reserved or staging, not admitted | `not_started`: no grant use is consumed, and cleanup is owed if anything was created |
| Admitted, the subject not known to have started | `uncertain`: the grant use is retained, and cleanup is owed |
| The subject started | Settled from the engine's own record, when the engine can be inspected |

- **What makes a result eligible for a baseline.** The engine's record of the subject's exit, at or within its time limit, whenever that record is read. A subject that exited on time but whose engine could only be inspected after `lease_until` is eligible.
- **What does not.** A result from an owner that lost its lease is not eligible, and nor is one with no engine record.

Tests:
- expiry before admission, which consumes no use;
- expiry after admission, which retains the use;
- the on-time exit that is inspected late, which is eligible;
- each with cleanup owed where it is.

## AC-12, through ordinary discovery

**I-10-R2.6.** The fixture uses only what the CLI can express.
- `discover --scope A` is applied, and reaches the cost cap through known usage.
- `discover --scope B` is then refused for budget. That refusal records B's operation as requested and owed, so the request persists across the stop.
- A file inside A that the package bound left out is reported as unanalysed, although A's operation completed.

`resume RUN`:
- continues only requested operations that are owed, one call per invocation, after `relay ingest limit`;
- leaves A's receipt and charge alone;
- on an inventory-only run with no discovery requested, resumes the inventory's publication and launches nothing.

## Abandon

**I-10-R2.7.** `relay ingest abandon RUN` is the one terminal transition, and the only one that emits `ingest.failed`.
- Under the ingest lock, it fences every later admission, application and acceptance for the run.
- A reply returned afterwards ends `kept`, with "the run was abandoned".
- A candidate built before the abandonment and published after it is not accepted, for the same reason.
- Accounting, recovery and cleanup are still allowed.

Tests: abandonment racing a returned reply, and racing a built candidate.

## Fault tests at the boundary they claim

**I-10-R2.8.**
- **After launch, before the reply is durable.** The stand-in provider signals that it was launched, and the test sends `SIGKILL` to the CLI.
- **After the reply transaction commits.** Only the parent can tell when that commit has happened. The CLI reads `RELAY_TEST_PAUSE_AT`, a variable only the tests set and USAGE does not document, at the existing hold points. At the named point it writes a marker and waits, and the test kills it there. In any other environment the hold is inert.
- Recovery is checked with the ordinary next command.

**Condition 6.**
- The test asserts the tool policy that the Claude adapter passes to the executable: the arguments that deny shell and write tools.
- A stand-in that honours those arguments as the real CLI does refuses a tool request for a write outside `.relay`. A stand-in that ignores them is shown to be refused nothing. That makes the test's claim explicit: Relay's side of the boundary is the policy it passes.
- Whether the real provider enforces that policy is not established under D-20, and the slice's README says so.

## Questions for Astra

1. Is the partial unique index at admission the right place for operation uniqueness, given that preparation reads outside the ingest lock?
2. Is `lease_until`, computed at admission, the right authority instant for verification, as against one at timer start?

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for slice I-10's design).
