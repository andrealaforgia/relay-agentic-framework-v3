# Relay Ingest, slice I-9: dashboard and explain (design, version 1)

Provenance: written by Claude (Opus 5.5) on 2026-12-07 for review by Astra (gpt-6.2-astra via Codex). Round one of at most three for this slice's design (D-8). Brief: `docs/INGEST.md` sections 3.2 (`relay explain`, `relay challenge`), 6 (the consensus protocol's challenges), 11 (Product Owner experience), AC-07 ("I can navigate to exact evidence, revision, confidence rationale, verification result and any reviewer disagreement") and "Slice 9: Dashboard and explain. Show Understanding, evidence, questions, freshness, readiness, costs and `relay explain` / `relay challenge`." Builds on I-1 to I-8 as they closed (`docs/consensus/ingest/slice-*/README.md`), none of which Astra accepted.

## What exists

- **The dashboard** (slice 7 of the framework) reads one project, in transactions that can write nothing. It decides nothing (D-23): every action is shown as the command that takes it, with its project. Its one POST is the login. Who can open it reads everything it shows; there are no roles. Its **Usage and cost** page already has `of_ingestion`: each ingestion call's account, observed, estimated or unknown.
- **The CLI** has every ingest read: `status`, `report`, `claims`, `claims show`, `architecture`, `behaviours`, `reviews`, `questions`, `readiness`, `history`. `relay ingest status` says `"readiness": "not assessed"` always, `observed_behaviours: 0`, and suggests a next action only for an inventoried run.
- **The theory** is versioned and immutable; the accepted one is a pointer (I-7). Each claim has a status, a lifecycle (`current`, `stale`, `superseded`), an impact (`unknown` with since and causes), citations (current and history), relations, a review standing by snapshot (I-6, I-8), and the call that authored it with the calls it drew on (I-8-B2.1, B3.1).
- **The Interpreter** (`relay session`) is given the accepted theory through `understanding`, held to the approval for `claude` at that moment, and each conversation records what it was given (`drawn_on`). It has no tool that writes.
- **A review** (I-6) is rounds of a counterpart's verdicts on named claims, with `accept`, `challenge`, `request_information`; a challenge cites counterevidence Relay checks; reaching the limit escalates each open item to a question.

## I-9.1. Understanding, on the dashboard

A new section, **Understanding**, of read-only pages. Every read is of one theory version in one repeatable-read, read-only transaction, so a page never mixes two versions.

- **Selectors.** `?version=N` (default: the accepted one; with none accepted, the latest, marked "not accepted, because ..." with its reasons) and `?component=PATH` (default: all). Every link on a page keeps both. A version that does not exist, or a component the version does not have, is a 404 that lists what does.
- **`/understanding`.** For the version: its commit, run, when, state, what it refreshed; whether the trunk has moved since, and what that would make stale, as `relay ingest readiness` says it (I-8.6). Then, by component: each readiness level with each gate, what it rests on, on which snapshot it was earned, and why not. Counts of claims by lifecycle and by standing; questions awaiting you; open challenges (I-9.3).
- **`/understanding/claims`.** The architectural map: claims grouped by component and kind, each with its statement, status, lifecycle, impact, standing and the paths it cites. Filters as `relay ingest claims` has them (`status`, `disputed`), plus `lifecycle`.
- **`/understanding/claim/{id}`.** One claim, everything AC-07 names: its statement and rationale; each citation with path, lines, the version (`commit` or `working`), content identity, relationship, why, and for history the snapshot and run where it was last checked; relations both ways; its review conversation, round by round, with each verdict, counterevidence and response as recorded; its provenance (the call, the provider and model, the run, and the calls it drew on); the questions about it and the decisions in force; challenges of it; and, where a behaviour's outcome rests on it, the verification result of the command that ran it. **Source text is not shown.** The dashboard has no checkout, and source on a page widens who reads the project's code to whoever holds the dashboard's token. A citation is shown as an exact location with a copyable `git show COMMIT:PATH` and the line range. I flag this as the judgement most worth your challenge: AC-07 says "navigate to exact evidence", and I read navigation as location, not content.
- **`/understanding/behaviours`.** The catalogue by capability, each part with its classification (`observed`, `inferred`, `intended`, `desired`), the claims under it, whether it is for investigation, and the decision in force.
- **`/understanding/verification`.** Each proposed command of the version's run: grant, executions, baseline, the latest execution's result and whether it still qualifies. Captured output is never shown (the dashboard's existing rule).
- **`/understanding/questions`.** Open, then answered, each with what it is about and its consequences; every open one with the command that answers or defers it.
- **`/understanding/runs`.** Ingest progress, for each run of the project, newest first: its stages completed, planned and owed, unprocessed scope (what was not listed, what a plan still owes, targets too large to give), calls with their state, provider and model, and spend as `relay costs` words it. Where a percentage is shown it is labelled **planned task completion**, never understanding.
- **Actions** are shown as commands, per D-23: answer, defer, challenge, review, refresh, publish, and `relay feature start --behaviour` (I-9.5). The spec asks for "UI to answer or defer questions, accept/reject findings, request deeper investigation, challenge a claim and start a normal feature"; I propose recording that each is offered as a command and taken at a terminal (D-39).
- **What it never shows**, beyond the dashboard's existing list: source text, a person's words where the dashboard does not already show them (an answer's text is shown, as the Conversations page shows decisions today), a value Relay knows to be secret (masked by `rule.text`), and a path classified sensitive by name (counted instead).

## I-9.2. `relay explain`

```console
relay explain "How does claim eligibility work?" [--scope COMPONENT]... [--version N] [--json]
```

An explanation is a conversation with the Interpreter of exactly one turn, of kind `explain`.

- **It is given** the version's understanding as `relay session` is given it: by the Rule, held to the approval for `claude` now, `--scope` restricting it to those components and what they depend on by recorded relation. With no approval in force it is refused (exit `3`) and says `relay ingest allow claude`; with no accepted theory, exit `2` and says `relay ingest publish`. Its tools are the read-only ones `relay session` has, restricted to the version and scope.
- **It must answer** in a schema: `{"schema": "relay.explain/1", "answer": [{"text": ..., "claims": [CLAIM, ...]}], "not_known": [...]}`. Each sentence names the claims it rests on.
- **Relay checks the answer against what the conversation was given** (`drawn_on`): a claim named that it was not given, or that does not exist, is struck, and the sentence is shown as **not from the theory**. A sentence with no claim is shown the same way. An answer that does not parse is shown as text, marked unchecked, and the explanation's state is `unchecked`.
- **It prints** each sentence with its claims, and for each claim its status, lifecycle, standing and citations as locations. It prints what was left out of what it was given and why (counted, as `understanding` counts it), and the version it read.
- **It is a record:** the question (your words), the answer, the claims it named, the version and scope, the call's account. It is never a claim, never evidence, and changes nothing. `relay explain --history` lists them.
- **It is a paid call,** through the Interpreter's launch: the provider's own login, never an API key, under the project's budget and shown in `relay costs` beside the Interpreter's sessions. The command says so before it calls, as `relay session` does.

## I-9.3. `relay challenge`

The brief: "Each challenge must identify the exact claim, counterevidence, requested investigation and resolution." A challenge is yours: it is given with the passphrase.

```console
relay challenge CLAIM --because "TEXT" [--cite PATH:FIRST-LAST]... [--provider codex|claude]
relay challenge resolve CHALLENGE --uphold | --dismiss [--text "WHY"]
relay challenges [--open]
```

- **The claim** is one of the accepted theory's run, or of `--run RUN`. A claim that is superseded is refused; a stale one is allowed (you may still want it rejected).
- **Counterevidence** is your statement and, optionally, citations Relay checks as I-6 checks a response's: the path is in the run's snapshot and listed, and the lines exist in that version.
- **Requested investigation** is `--provider`: a review of the claim by that counterpart, made as `relay ingest review --claim CLAIM --with PROVIDER` makes one, with your statement and citations given to it as an item it must answer. Naming the provider is your consent to send your words to it, and the command says what will be sent. Without `--provider`, no call is made.
- **While a challenge is open,** the claim's standing is **challenged by you**, beside its status; it is in dispute, so no `verified` gate that rests on it holds; and the Interpreter is told the challenge's identity and state, never your words.
- **Resolution is yours.** `--uphold` rejects the claim: it is kept, marked **rejected by you** with the challenge, earns no evidence level (as a stale claim earns none, D-38), and the next refresh of its component gives it as a target to be replaced. `--dismiss` closes the challenge and the claim's standing is as it was; the challenge stays in its history. A reviewer's verdict resolves nothing by itself: "two models agreeing verifies nothing", and nor does one model agreeing with you.
- **What a version shows.** Versions are immutable. A challenge opened or resolved after a version was built is shown with it, marked as since that version; `relay ingest publish` of the same run then makes a new version, because what it is built from changed.
- **Accepting a finding** is not offered: your word is not evidence (I-6). Rejecting one is. I propose recording that as D-40.

## I-9.4. `relay ingest status` says what the brief asks

"CLI output must surface actual status, last published revision, unresolved blockers, model spend, test baseline and suggested next action." `relay ingest status` gains, read in one snapshot:

- **the theory:** the version accepted now and its commit; the latest version this run made, and why it was not accepted, if it was not;
- **readiness:** each component's highest level and the first gate that does not hold, from the latest assessment, with whether it still applies (instead of `not assessed`);
- **blockers:** open questions, open challenges, owed approvals and grants, unsettled calls and executions, a refresh plan's owed operations, budget left;
- **the baseline:** each command's baseline state, and the count of behaviours observed by a run (instead of `0`);
- **next:** the first of: settle what is unsettled; give what only you can give; resume; publish; refresh, where the trunk has moved. One command, with its project.

## I-9.5. A feature from a behaviour

`relay feature start --behaviour BEHAVIOUR "PROBLEM"` starts a feature as `relay feature start` does, and records the behaviour and the theory version it was chosen from as its origin. The feature's workers are given that behaviour, its parts and their claims as the Interpreter would be, held to the approval for their provider. The problem is still yours. A behaviour of a version that is not accepted now is refused.

## Tests I would write

- AC-07 through the dashboard: a published behaviour claim's page has its citations with commit and lines, its rationale, its review rounds with a challenge and counterevidence, its provenance, and the baseline's result; and none of the cited source text.
- The version selector: version 1 and 2 of a refreshed theory show different lifecycles for one carried claim; an unknown version is a 404 listing the versions.
- A page read while a version is accepted mid-read shows one version throughout.
- `relay explain` with a stand-in Interpreter: a sentence naming a claim it was given; one naming a claim it was not given (struck, "not from the theory"); one naming nothing; an answer that does not parse. With no approval, exit `3` and no call. The explanation is recorded and changes no claim.
- `relay challenge`: counterevidence citing a path not in the snapshot is refused; an open challenge fails the `verified` gate it rests under; the Interpreter sees its identity and not its words; `--provider codex` makes one review whose request holds the statement; `--uphold` makes the claim earn nothing and a target of the next refresh; `--dismiss` restores its standing; `publish` after a resolution makes a new version.
- `relay ingest status` on a run waiting for an answer says so and names `relay ingest answer`; on a run whose trunk moved, names `relay ingest refresh`.
- `relay feature start --behaviour` records its origin, and its workers are given the behaviour, withheld where the approval narrowed.

## What I know is thin

- **No source text on the dashboard** may fail AC-07 as the brief meant it.
- **D-23 makes every action a command.** The brief asks for UI controls.
- **An explanation is checked for what it names, not for what it says.** A sentence that names a real claim and misstates it passes the check.
- **I-9.5 widens what a feature's workers are given.** It is the first time the theory reaches a worker rather than the Interpreter.
- **No real provider has run anything of ingest.** `explain` and `challenge --provider` are paid calls, and I have only stand-ins.

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for the design of slice I-9).
