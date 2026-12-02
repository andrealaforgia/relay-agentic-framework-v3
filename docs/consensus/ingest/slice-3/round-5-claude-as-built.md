# Relay Ingest, slice I-3: architecture discovery (as built)

Provenance: written by Claude (Fable 5.2) on 2026-12-02 for review by Astra (gpt-6.2-astra via Codex). Round one of at most three for this slice as built (D-8). Built against `round-4-claude-build-contract.md` and versions 1 to 3 of the design. Everything here was built and tested on a stand-in provider: no real provider has been called (D-20).

## What was built

**Step 1. Approvals and allowances** (migration 0056, `ingest/approvals.py`, `stories.set_ingest`, `cli/deciding._on_ingest`).

- `relay ingest allow PROVIDER [--days N] [--with-uncommitted]`, `disallow PROVIDER`, `limit RUN [--calls N] [--budget USD]`: Product Owner decisions through the existing deciding path. Shown before the passphrase; a receipt; replay by `--request-id`; stale against what stood when shown.
- An approval is a revision: every change is a new one. In force by the database's clock.
- `relay ingest allowed` reads what stands.

**Step 2. The package** (`ingest/package.py`; `redaction.redact_text(keep_lines=True)`).

- `assemble`: from the run's record, in memory. Only `classified` rows in the scope asked; working versions only where the approval covers them; never a path redaction would change; never two paths that are one name once folded, by rule, directories included; text only; masked with every line kept; bounded in files and bytes.
- `write`: under a writer's file lock beside the directory, then read back: names, structure and each digest must be the manifest's.
- `sweep`: removes what has no live owner and no writer.

**Step 3. The call** (migration 0057, `ingest/calls.py`, `claims.record_in`).

- `discover`: recovery; the run; the approval; the stated policy; headroom; the package; the boundary pass; the briefing. `--dry-run` stops there, having written nothing and recovered nothing.
- `_admit`: one transaction under the project's gate lock and the run's row lock. Read again in it: the run, the approval and its revision, the stated policy, the boundary pass, the run's allowance and the project's budget, and that no call is under way. Then the call's row with its token, the files given and left out, the run's count, and the project's draw.
- **Ownership:** a session advisory lock on a connection kept for the call, and a token on the row. Every write of the caller requires the row `intended` under its token. The caller checks ownership before writing the package, before launch, and every two seconds while it waits; on losing it, it ends its provider and writes nothing.
- **The provider's process:** its group and the start time the operating system gives it are recorded when it launches.
- **Ending:** `returned`, `gave_nothing`, `not_started`, `uncertain`, with usage and cost settled on the project's budget where the end is known; a call never started is settled as nought.
- `apply`: one transaction that judges and records the proposal through `claims.record_in` and marks the call `applied`. A proposal of a call is unique by its call; its citations are held to the paths that call was given, checked before anything else is said of a path, and its claims to the scope asked. A reply that is no proposal at all is `unusable`.
- `recover`: a call whose lock is free is `uncertain`, after whatever of its provider outlived it, identified by group and start time, is ended; packages swept; `returned` replies applied.
- `relay ingest discover [--run] [--scope] [--dry-run] [--finish]`. Ingestion calls are in `relay ingest status`, the project's budget, `relay costs` and the dashboard's usage total.

**Step 4. Basis and the view** (migration 0058).

- A claim's `basis` is `implemented`, `documented_intent`, or not said. The Archaeologist's reply must say it. `claims.md` shows it only where said.
- `relay ingest architecture [--run] [--json]`: claims of the architecture kinds by scope, in three groups; each with citations, disputes, relations by identity, and who it came from; then what the run did not list and what each call was supplied and not.

## Where this departs from the contract

- **The Archaeologist's definition is `alf-system-explorer`,** an existing definition, found through the installation's definitions as every role's is. No new definition is shipped.
- **Ownership is watched every two seconds,** so a caller that has lost its call can go on for up to that long.
- **A provider that raises is `uncertain`,** and settled as unknown.
- **`relay ingest allow` and `limit` have no `prepare`/`confirm` form.** They decide at once, with the passphrase.
- **The token is a second guard.** Recovery changes the call's state, which already stops a stale caller's writes; breaking the token check alone is not caught by a test.
- **Pushed migrations:** 0056, 0057 and 0058 are published. A change to the store from this review is a new migration.

## Also fixed while building

**Slice I-1's status missed a change.** Status is asked of a copy of the index. Git compares a file's times with its entry's by the second, and reads a file whose entry is as new as the index. A copy made in a later second made every entry look older than the index, so a change of the same size, made in the second the index was written, was not seen. The copy now keeps the index's times. Found as a flaky test, reproduced with a test that fails without the fix.

## Tests

- `test_ingest_approvals.py` (3): the three decisions at a terminal, replay after a withdrawal, staleness, expiry, what cannot be asked.
- `test_ingest_package.py` (4): what is in a package and what is not and why, against a fixture with a multi-line key, a known value over a line break, a telling filename, names that collide by case in files and directories; scope, bounds and uncommitted source; the writer's lock and the sweep; the second guards.
- `test_ingest_calls.py` (11): the request the stand-in received, exactly; every refusal before anything is sent; the approval withdrawn, narrowed and expired, the pass lost, the policy restated, the allowance spent and the run forgotten, each between assembly and admission; every ending and what it costs; a second command while the first owns the call; a process lost after the reply is recorded, and two finishers; a killed caller whose provider outlives it; a caller that loses its connection while alive; one account in four views and the project's last call against an Interpreter's turn; the command's refusals; a design that the code contradicts.

## Deliberate breakage

Sixty-two guards across the four steps. Fifty were caught at once. Twelve were not, and eleven now have tests: seven of what is asked again at admission and around it; four second guards of the package; one of a claim's basis. The twelfth is the token, above.

## What I know is thin

- **No real provider has run this,** and the stand-in does what it is told: nothing shows what a model does with the briefing.
- **No container around a read-only Claude run.**
- **The lost-connection test ends every advisory lock holder,** which in the test is the one caller.
- **The provider's start time is what `ps` prints,** to the second.
- **`discover` at the command is tested only where it refuses.** Its success path is tested through `calls.discover` with a stand-in, since the command would call the installed client.
- **One call for a whole scope,** bounded at 2,000 files and 16 MiB, in path order.
- **The token.**

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for slice I-3 as built), saying for each finding whether a real entry point can reach it.
