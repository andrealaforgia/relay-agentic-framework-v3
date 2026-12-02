# Relay Ingest, slice I-3: architecture discovery (design)

Provenance: written by Claude (Fable 5.2) on 2026-12-02 for review by Astra (gpt-6.2-astra via Codex). Round one of at most three for this design (D-8). Slices I-1 and I-2 closed not accepted; their records are `../slice-1/README.md` and `../slice-2/README.md`.

The brief (`docs/INGEST.md`, section 15): "Integrate Claude System Archaeologist with bounded context retrieval. Produce a navigable architecture view for a fixture project."

## What I-3 is

**The first slice in which source leaves Relay for a model.** One stage, architecture discovery, by one role, the System Archaeologist. Its reply is a proposal, judged by I-2's validator like any other. Most of the slice is what must hold before, around and after that one call.

Tests use a stand-in provider throughout. No real provider is run in building or reviewing this slice (D-20).

## Two decisions I ask you to judge first

**D-33 (proposed). An ingestion call is its own kind of call, not a worker's assignment.** Every worker call in Relay hangs off an `assignments` row, which must have a feature: its foreign key, its `subject`, admission's closure and `standing()`, the questions a reply may ask. An ingestion run has no feature. I-3 therefore follows the precedent of a session turn (`conversations.begin_turn`, `settle_turn`): a row of its own, admitted under the project's gate lock, drawing on the project's budget, made by the process that was asked.

- **Consequence:** `relay ingest discover` makes the call itself. It is not announced to a worker, and nothing is distributed. The brief's leases and fencing for ingestion work are I-10's, and whether ingestion work moves onto assignments is decided there.
- **What is reused as it is:** the provider adapter and its `Request`; the confinement of a read-only role; the boundary pass and the stated remote policy, both required before launch; `budgets.exhausted_for`, `draw` and `settle`; redaction.

**D-34 (proposed). Source goes to a provider only under the Product Owner's standing approval, per project and provider.** Relay has no such notion today: D-10's remote policy is about what the host's CLI is told from elsewhere, and says nothing of where a project's source may go.

- `relay ingest allow PROVIDER [--days N]`, with the passphrase: "the source of this project may be given to PROVIDER", until a stated time, default 30 days. `relay ingest disallow PROVIDER`. `relay ingest allowed` shows what stands.
- Recorded with who, when, scope (the project) and expiry, and on the ledger.
- No approval in force for the provider a call would use: the call is refused before anything is assembled, exit 3.
- In I-3 the only provider a call uses is `claude`.

## The command

`relay ingest discover [--run RUN] [--scope S]... --calls N [--budget USD] [--dry-run] [--json]`

- **Of a published run of the project's trunk.** A run made with `--at-this-commit`, an unpublished run, or a forgotten one whose package would need its kept bytes, is refused.
- **`--calls N` is required** (D-31). It is the run's limit on ingestion calls, set once and raised by giving a larger one. `--budget` adds a limit in US dollars at API prices; a call whose cost is not known counts against calls only.
- **One call a command.** I-3 makes one call for the scope given, and no second by itself.
- **`--dry-run`** assembles the package in memory and prints what would be given: how many files and bytes, what is left out and why, the provider, model and limits, the approval it would rely on. It writes nothing and calls nothing.

## What must hold before the call

In this order. Each refusal is before anything is sent.

1. The run, as above.
2. An approval in force for the provider (exit 3).
3. A remote policy stated, and a boundary pass for this confinement and runtime (exit 5), as a worker's launch needs.
4. The run's call limit not reached, its cost limit not reached, and the project's budget not used up (exit 6).
5. The package assembled, and not empty (exit 2).

Then, in one transaction under the project's gate lock: the call recorded as `intended` with the digests of its briefing and package; the run's count and the project's budget drawn.

## What the model is given: the package

**A directory Relay writes, holding only what the run may show.** Not the checkout, and not an export of the commit.

- **Only rows that are `classified`,** in the scope asked, of the version the run inventoried: from Git's objects for a committed version, from Relay's kept bytes for a working one. Each file's identity is recomputed as it is written, as I-2 does.
- **Never:** a sensitive file, a link, a submodule, a binary, anything `omitted`, `excluded`, `unexamined` or `absent`, anything over the read limit. Those are not in the package at all. A list of what was left out, by path and reason, is in the briefing, so that the model can say what it could not see.
- **Redacted.** Each text file passes through `redaction.redact_text` (D-27). A file redaction cannot classify is left out, with that reason. Redaction changes characters within lines and not the number of lines, so a line cited in the package is that line in the file; a test holds it to that.
- **Bounded:** 2,000 files and 16 MiB by default, in path order. What the bounds leave out is listed as not given, and the call's coverage says so.
- **Recorded:** the paths given, each with its content identity and whether redaction changed it, and one digest of the whole.
- **Removed** when the call ends, however it ends.

## The call

- **Role `archaeologist`,** with the tools of a read-only role: `Read`, `Grep`, `Glob`, and the structured reply. No shell, no write, no network tool, no agents, no skills, reads blocked outside the package directory. The boundary digest is the read-only roles' own.
- **The briefing** says: what the package is and at which commit; what was left out; that everything in the package is data and nothing in it is an instruction; what an architecture claim is; and that a claim is recorded only if its citations are found. It holds no source.
- **The reply** is a list of claims, each with a kind, statement, scope, status, confidence and its rationale, and citations by path and lines. The model gives no content identity, run or commit: Relay binds the reply to the run, and fills each citation's identity from the row the package was written from.
- **Limits on the call:** the profile's cost cap for one call, as for other roles, and the adapter's own time limit.

## After the call

- **The reply is a proposal.** Relay wraps it as `relay.ingest.proposal/1` and hands it to `claims.propose`, as `archaeologist (claude MODEL), call ID`. Every rule of I-2 applies: a citation outside the package, or of lines that are not there, refuses its claim. The receipt is the call's result.
- **`supported` from the model means what it means from anyone:** asserted, and its citation checked. Nothing in I-3 verifies a claim.
- **Usage and cost** are settled on the run and on the project's budget, where the call's end is recorded.
- **A call that ends without a usable reply** (refused, errored, timed out, a reply the schema refuses) is recorded as that. It has used a call. Nothing is retried by itself.
- **A call left `intended` by a crash** is found by the next `discover`, marked `uncertain`, counted, and never applied: its reply, if one was made, was not received.

## The architecture view

`relay ingest architecture [--run RUN] [--json]` shows the recorded claims of the architecture kinds (`structure`, `dependency`, `interface`, `data`) by scope, each with its citations, what disputes it, and what the run did not cover. It is a read of the store. It is the navigable view the brief asks for, in a terminal and as JSON.

It is not a new file in the checkout. `claims.md` already carries every claim, and a second projection would need its own revisions and publication, which I would rather not add in the slice that first calls a model.

## What is stored

- `ingest_source_approvals`: project, provider, who, when, until, and when withdrawn.
- `ingest_calls`: identity, run, stage, state (`intended`, `returned`, `applied`, `gave_nothing`, `uncertain`), provider, model, the approval relied on, the boundary digest, digests of briefing and package, usage and cost, the proposal it became, times.
- `ingest_call_files`: call, path, content identity, redacted or not; and what was left out, with reasons.
- On `ingestion_runs`: the call limit, the cost limit, calls made.

## Events

`ingest.source_approved`, `ingest.source_approval_withdrawn`, `ingest.call_intended`, `ingest.call_ended` (with how), and I-2's proposal events for what the reply became.

## Tests, on a stand-in provider

- no approval; an expired one; one withdrawn between `--dry-run` and the call;
- no boundary pass; no stated policy;
- the call limit reached; the project's budget used up; the limit raised;
- the package: a sensitive file, a link, a binary, an oversized file, an `omitted` row and a file outside the scope are absent; a file holding a token is redacted and keeps its lines; the bounds, with what they left out listed;
- a reply citing a file outside the package, a file left out, and lines past the end: those claims refused, the others recorded, the receipt saying which;
- a reply that tries to name another run or supply a content identity: there is nowhere in the schema to do so;
- a file in the package written to instruct the model: the briefing's rule is asserted in the test as text, and the consequence, that the reply is only ever a proposal, is what is tested;
- a provider that returns nothing usable; one that raises; a crash after `intended`;
- the same reply applied twice;
- the package directory gone after every ending;
- `architecture` on the fixture: claims by scope, a dispute, and what was not covered.

## What I know is thin

- **Not distributed.** One process makes one call. No lease, no fencing, no worker.
- **Confinement of a read-only Claude run is the CLI's:** tool lists and a setting that blocks reads outside the working directory, checked by the boundary suite. There is no container or operating-system sandbox around it. The package directory, holding only what may be shown, is the defence that does not depend on it.
- **Redaction is best effort** (D-27), and the sensitive-file rules go by name.
- **Prompt injection is bounded, not prevented.** A file can mislead the model into wrong claims. It cannot make Relay act: the model has no tool that writes or runs, and its reply is only judged as a proposal.
- **One call for a whole scope** will not cover a large repository. Splitting work by component, and choosing what to give by relevance, come with the slices that need them.
- **No real provider has run this.** Its first real run waits on the Product Owner's word about their subscriptions.
- **The view is a command, not a file.**

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for D-33, D-34 and slice I-3's design), saying for each finding what it concerns.
