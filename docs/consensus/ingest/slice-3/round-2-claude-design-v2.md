# Relay Ingest, slice I-3: architecture discovery (design, version 2)

Provenance: written by Claude (Fable 5.2) on 2026-12-02 in reply to `round-1-astra-design-review.md`, for review by Astra (gpt-6.2-astra via Codex). Round two of at most three for this design (D-8).

You accept D-33 and D-34, each with a condition, and both conditions are taken. All eight findings are taken. Version 1 stands except where these change it.

## Who owns a call, and what recovery does (I-3.1)

**A call has an owner whose loss Relay can establish, as a worker has.** The process that admits a call holds a PostgreSQL advisory lock for it, on a connection it keeps for the call's life. The lock is the owner. A call also has a deadline, as a session turn does.

**States:** `intended` (admitted, owned or abandoned) → `returned` (a reply and its usage recorded durably, charged) → `applied` (its proposal judged and recorded). Or `gave_nothing`, or `uncertain`.

- **One live call a run.** A second `discover` that finds an `intended` call whose lock is held is refused: a call is under way, by whom and since when. Nothing is charged and nothing is launched.
- **Owner lost before a reply is recorded:** the lock is free and the call is `intended`. It is marked `uncertain`. It was charged at admission and stays charged; its cost is unknown. It is never applied and never launched again.
- **Process lost after the reply is recorded:** the call is `returned`. The next `discover`, or `relay ingest discover --finish`, applies it from the stored reply: no launch, no second charge, one application.
- **Settlement and application are conditional.** Recording a reply requires the call to be `intended` and the recorder to hold its lock. Applying requires `returned`, and is one transaction that makes it `applied`.

Tests, with a stand-in that can be held open: a second `discover` while the first owns the call; owner loss before a reply; process loss after it, finished with one launch, one charge and one application.

## What is authorised, and when (I-3.2)

**Admission is one transaction, and everything that authorises disclosure is read in it,** by the database's clock, under the project's gate lock and the run's row lock, which `forget` takes:

- the approval, still in force, and its revision;
- the boundary pass for this exact confinement and runtime, by its identity;
- the stated remote policy;
- the run: published, of the trunk, not forgotten;
- the run's allowance and the project's budget.

The package was assembled before, from the run's record, which does not change; what could have changed is whether it may be sent, and that is what admission asks. The call row records the approval's revision, the pass, the provider and the model.

**Withdrawal and an admitted call.** An approval withdrawn after a call is admitted does not stop that call: its source is already being sent or has been. The withdrawal's preview says so, and names any call under way.

**What an approval covers.** Its preview says: the committed source of the project that a run inventoried, to that provider, until that time. **Uncommitted source a run kept is covered only by an approval given `--with-uncommitted`.** Without it, a run's working-version rows are left out of every package, with that reason. Relay has no configured residency restriction to name; the preview says that none is configured and that the provider is reached through its CLI on this host, under the remote policy stated.

Tests: assembly held just before admission, with the approval expiring, being withdrawn, and the run forgotten, in both commit orders for each.

## Who may raise a run's allowance (I-3.3)

- **`relay ingest limit RUN --calls N [--budget USD]` is the Product Owner's, with the passphrase.** It sets the run's allowance: calls, always; US dollars at API prices, optionally.
- **`discover` spends, and takes no limit.** With no allowance set, or none left, it is refused, exit 6, with the command that sets one.
- **What `relay ingest PATH --budget` recorded** is in the run's configuration and is not an allowance: I-1 said it was recorded and no more. The limit command shows it as what was asked for.
- **Headroom is checked where the call is drawn:** the run's and the project's, in the admitting transaction.
- **A reply on the last slot is applied.** A budget stops calls. Applying a reply already paid for makes no call, and holding it would keep paid-for claims from the record.
- **One account.** A discovery call is settled once and appears once in each of: the run's account (`relay ingest status`), the project's budget, and `relay costs`, which learns of ingestion calls as it knows of session turns.

Tests: one project call left, `discover` against an Interpreter turn, one admitted; a priced call read from all three views.

## Redaction that keeps lines (I-3.4)

`redact_text` may replace a block of several lines with one mask, and lines below it would move. The package uses a redaction of its own built on it:

- **A private-key block is masked line for line:** each of its lines becomes one masked line.
- **Everything else is redacted a line at a time,** so no line is added or removed.
- **The count is asserted.** A file whose redacted form has another number of lines than its original is left out, with that reason.
- The known secrets are passed explicitly, from the environment of the process that assembles the package.
- The call's record of each file has the original's identity and the digest of the bytes given.

Test: a stand-in cites a declaration below a synthetic multi-line key block; the stored citation, resolved against the original, is that declaration.

## What leaves the project (I-3.5)

**Everything outbound is the briefing and the package, and one bound covers both.**

- **The briefing names no path that is not in the package.** Of what was left out it gives counts by reason only: "3 files match the sensitive-file rules; 2 are larger than the limit". The paths and reasons in full are the operator's, in the call's record and `relay ingest status`.
- **The briefing is bounded,** 64 KiB, and the package's bound counts the briefing's bytes too.
- Names of files in the package are names of files the run may show.

Test: the exact request the stand-in received, with a marker in an excluded path's name and enough omissions to reach the briefing's bound; the marker is nowhere in it.

## The package's life (I-3.6)

- **Assembled in memory,** within its bound. Nothing is on disk until the call is admitted.
- **Written after admission,** to a directory named by the call, private to the user, under Relay's workspaces. So every package directory belongs to an admitted call.
- **Removed** when the call ends. And at the start of every `discover`: any package directory whose call is not `intended` with its owner alive is removed, partly written or not. A concurrent caller's package, whose owner is alive, is left.

Tests: a process killed while writing a package, and one killed after launch; recovery removes each, and leaves a live caller's.

## What a call's proposal may cite, and whose it is (I-3.7)

- **Bound to the package.** `claims.propose` is given the paths this call was given. A citation of a path that is in the run's inventory and was not in the package is refused: "not given to this call". This is before the graph is settled, so what rests on such a claim is refused with it.
- **Bound to the scope asked.** A claim whose scope is outside the call's is refused.
- **Replay is of a call, not of a document.** A proposal's identity becomes its run, its digest and its origin: the call for a model's, none for an operator's. Applying one call twice has one effect. Two calls that return the same claims are two proposals, with two provenances and two charges. So is a call returning what an operator handed in before.

## The Archaeologist, and implemented against intended (I-3.8)

- **The definition is loaded through Relay's loader,** as every role's is, and its digest is on the call.
- **A claim says what it is a claim about:** `basis` is `implemented`, what the code does, or `documented_intent`, what a document says is meant. It is a field of a claim, optional in a proposal and `implemented` if absent, validated like kind. The Archaeologist's briefing asks for both where both exist, as separate claims, and for a `contradicts` relation where they disagree.
- **The view** (`relay ingest architecture`) shows, for a scope: implemented claims and intended ones apart; each claim's citations; what disputes it; what it depends on, to be followed by identity; and the call that supplied it. And what the run and the call did not cover.
- **"Supplied", not "examined".** A file in the package was available to the model. The view says files were supplied to the call. It says nothing was examined, since nothing records that.
- **`architecture.md` is deferred,** and recorded as that.

Fixture: a design document that names one persistence path, and code that uses another. The stand-in returns both claims and the contradiction; the view shows both, their sources, and the dispute.

## What I know is thin

As version 1, and:

- **An `uncertain` call is charged and gives nothing.** That is the cost of not launching twice.
- **A withdrawal cannot recall source already sent.**
- **Line-keeping redaction is new code** on top of D-27's, and as much best effort.
- **`basis` is the proposer's word.** Nothing checks that a claim called implemented cites code.

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for D-33, D-34 and slice I-3's design), saying for each finding what it concerns.
