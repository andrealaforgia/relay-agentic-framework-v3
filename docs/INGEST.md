# Relay Ingest

## Evidence-based project understanding and onboarding specification

**Version:** 1.0  
**Status:** Implementation brief  
**Date:** 20 November 2026  
**Related document:** `relay-spec.md` (Relay distributed multi-agent framework specification)  
**Primary command:** `relay ingest <path>`

---

## 1. Naming and intent

Keep the public command **`relay ingest`**. It is brief, works for first-time onboarding and later refreshes, and need not expose implementation details. Call the underlying domain capability **Project Understanding** and the persisted model **Project Theory**. Treat **ingestion** as a bounded, resumable workflow, not a synonym for vector indexing or exhaustive reading.

Other names considered: `relay onboard` suggests registration and setup rather than ongoing learning; `relay learn` implies certainty and risks suggesting model training; `relay analyse` describes only a stage; `relay discover` works but does not clearly denote establishing persistent project state; `relay adopt` implies accepting responsibility before readiness has been proven. Retain `ingest` and expose precise status and scope.

**Mission:** Given an existing repository, build and maintain an evidence-backed, revision-aware understanding of its architecture, observable behaviours, test and build procedures, domain concepts, constraints, decisions, risks and unknowns. Establish whether Relay can safely begin a normal story/behaviour/ATDD workflow within an explicit scope. Support Claude-only operation and optional independent Claude/Codex collaboration using existing Relay infrastructure.

**Non-goals:** Ingestion must not claim to infer business intent from implementation, regenerate the whole application, silently fix defects, rewrite tests, mutate working files by default, discover every behaviour exhaustively, or train/fine-tune a foundation model. It must not automatically turn suspected defects into approved backlog stories.

## 2. Relationship to Relay core

Reuse the existing Relay orchestrator, provider adapters, Redis Streams, durable event ledger, transactional outbox, worker registration, model routing, budgets, approvals, tracing, Git integration, dashboard, and versioned artefact conventions. Ingestion is a **workflow type** within Relay, not a second orchestration framework.

- `project`: long-lived repository and environment identity, with one or more components.
- `ingestion_run`: a bounded attempt to understand a repository snapshot or changed scope.
- `project_theory`: latest accepted, evidence-linked knowledge projection, scoped to a repository revision.
- `finding`: an individual claim that can be verified, inferred, disputed, contradicted, rejected or made stale.
- `evidence`: immutable references to repository files, commits, executable checks, tool outputs, user statements or external artefacts.
- `readiness`: capability-specific, scope-specific assessment, never a general claim of correctness.

The normal Relay Feature workflow must consume selected Project Theory findings with their evidence, confidence and freshness. Its new verified facts and Product Owner decisions must update the theory through the same projection mechanism.

## 3. CLI contract

### 3.1 Primary command

```console
relay ingest [PATH] \
  --depth standard \
  --collaboration auto \
  --interactive \
  --verify safe \
  --budget 25 \
  --scope services/claims
```

`PATH` defaults to `.`. Resolve and canonicalise paths. Refuse absent paths, unreadable paths and disallowed traversal. For a Git repository, identify root, selected commit, worktree status, current branch, remotes without leaking credentials, submodules and nested repositories. If the source tree is dirty, record a manifest/hash of in-scope changes and whether they were included. Never pretend a dirty tree matches the recorded Git HEAD.

`--depth quick|standard|deep`: quick inventories and maps, standard discovers important architecture and behaviours, deep samples wider scope and investigates difficult or high-risk areas. Depth is a budget/coverage policy, not a guarantee of completeness.

`--collaboration auto|claude|claude,codex`: auto uses project config and available capabilities. Required counterpart policies continue to apply.

`--verify none|safe|approved`: none uses static evidence only; safe runs configured non-destructive checks in isolation with explicit grants; approved can run additional commands only after permission. **Never equate `--verify` with permission for arbitrary shell execution.**

`--interactive` and `--non-interactive`: in non-interactive mode, persist blocking questions and continue independent work. Mark affected findings as unresolved and do not invent Product Owner answers.

`--scope <path|component|glob>` repeatable: bound analysis to one or more components, while allowing read-only inspection of transitive dependencies. Record inclusions, exclusions and the resulting coverage boundary.

`--budget <amount>` and `--currency <currency>`: maximum estimated provider spend, with independent token/invocation limits possible. Halt new tasks before budget exhaustion when possible.

`--resume <run-id>`: continue from the durable checkpoint of the identified ingestion run after validating source revision and configuration compatibility. A changed source revision requires an explicit refresh or newly pinned run.

`--dry-run`: show discovered structure, planned stages, providers, model profiles, projected scope, permitted commands and estimated resource bounds without invoking models or executing repository code.

`--json`: structured machine-readable output with versioned schema.

### 3.2 Subcommands

```console
relay ingest status [--run RUN_ID] [--json]
relay ingest questions [--open] [--json]
relay ingest answer QUESTION_ID [--answer TEXT]
relay ingest report [--format md|json] [--output PATH]
relay ingest refresh [--since REVISION] [--scope COMPONENT] [--dry-run]
relay ingest history [--limit N]
relay ingest cancel [--run RUN_ID]
relay ingest resume RUN_ID
relay explain "How does claim eligibility work?" [--scope COMPONENT]
relay challenge FINDING_ID [--provider codex]
```

Ensure `relay ingest .` behaves as a first-time ingestion, while an already registered project gets a clear invitation to `refresh` rather than overwriting an existing theory. A run may be resumed without creating new IDs for completed stages.

### 3.3 Exit codes

Use `0` for successful completed requested workflow, including honest conditional readiness; `2` for invalid invocation/configuration; `3` for incomplete run requiring decisions or permissions; `4` for provider/infrastructure failure; `5` for safety-policy rejection; `6` for budget exhaustion; `7` for source revision conflict. Include machine-readable status even on non-zero exit. Never equate successful ingestion with maintenance-ready.

## 4. Ingestion lifecycle

Implement an explicit resumable state machine:

`CREATED -> SNAPSHOT_PINNED -> INVENTORIED -> STRUCTURE_ANALYSED -> BEHAVIOURS_DISCOVERED -> EVIDENCE_EVALUATED -> REVIEWED -> QUESTIONS_RECONCILED -> THEORY_PUBLISHED -> READINESS_ASSESSED -> COMPLETED`

Allow orthogonal `WAITING_FOR_HUMAN`, `WAITING_FOR_PERMISSION`, `PAUSED`, `FAILED`, `CANCELLED` and `BUDGET_EXHAUSTED` states. Independent tasks can advance while one question is outstanding. No transition depends solely on an agent's narrative claim. Every stage produces versioned artefacts and an event.

### 4.1 Pin source snapshot

Determine project root and repository identity. Capture revision, dirty files and optional content fingerprints. Preserve a manifest of every file read, with size, hash, purpose and ignore classification. For large repositories, respect configured size limits. Do not recursively follow symlinks outside the allowed root. Refrain from uploading private repository content to an unapproved provider.

### 4.2 Deterministic reconnaissance

Before invoking an LLM, build an inventory of languages, manifests, dependency files, modules, symbols, entry points, tests, CI workflows, build scripts, deployment files, configuration and inferred external services. Prefer language-server/indexer parsers, ASTs, package managers used in metadata-only mode and static inspection. Store the scanner's version and limitations. Do not assume that `service` folders are actual domain services.

For monorepos, create a component hierarchy and identify independently buildable/deployable units. Prioritise relevant components based on scope, entry points, tests and change history without requiring full-repo parsing.

### 4.3 Architecture discovery

The Claude System Archaeologist investigates boundaries, data paths, control flow, persistence, event flows, module dependencies, runtime topology and operational constraints using targeted retrieval. It produces fine-grained claims with evidence. Optional Codex counterpart independently examines high-impact or uncertain claims. Both must have access to primary evidence, not just each other's summaries.

Describe architecture **as implemented**, with distinct fields for architecturally intended rules when evidence exists. Avoid forcing DDD or other patterns onto a project that does not exhibit them.

### 4.4 Behaviour archaeology

The Behaviour Archaeologist reconstructs externally observable behaviour from APIs, UI flows, commands, messages, persistence side effects, tests and executable traces. Group behaviours into named capabilities and components. Describe stimuli, preconditions, observable outputs, failure modes and boundaries, without inventing user intent.

Maintain separate classifications:

- **Observed:** witnessed via reproducible execution at a pinned source revision and environment.
- **Inferred:** supported by static code or tests but not directly observed.
- **Intended:** explicitly supported by Product Owner decisions or authoritative product/domain artefacts.
- **Desired:** proposed future behaviour, not current fact.

These are evidence dimensions rather than mutually exclusive flags. A behaviour can be both observed and intended, or observed and contradicted by intended behaviour. Record conflicts explicitly.

### 4.5 Executable baseline

Establish a test inventory and proposed commands before execution. Record test environment prerequisites, allowed network/disk writes, service dependencies, infrastructure and credentials required. Execute only in an isolated, least-privilege, resource-limited sandbox with explicit permission and a time limit. Default network egress off and no production credentials. Snapshot or use disposable databases. Do not run untrusted postinstall scripts or migrations on the host merely to discover environment setup.

Capture exact command, environment descriptor, source revision, relevant tool versions, exit code, test counts and sanitised logs. Distinguish compilation failures, infrastructure failures, flaky tests, skipped tests and assertions. A passing suite alone does not prove that intended behaviour is correct.

Where coverage is absent, propose **characterisation tests** for important behaviour, but keep their creation and integration as a separate, approved Relay story unless explicitly authorised. Characterisation tests document *what is*, not *what ought to be*.

### 4.6 Independent provider review

Review high-risk, disputed or high-value claims with the existing Relay consensus protocol. Claude submits versioned findings, Codex reviews the same source evidence independently when configured, and both can challenge, accept or request information. Each challenge must identify the exact claim, counterevidence, requested investigation and resolution. Limit rounds and budgets. Reaching a round limit is escalation, not approval. Claude-only operation must work with independent reviewer sessions where configured.

### 4.7 Product Owner interview

Generate questions only when answers cannot be established by available authoritative sources. Prioritise by impact, avoid duplicates, group related questions, and explain the consequences of missing answers. Permit `unknown`, `defer`, and `not applicable`. Persist answers as decision artefacts with authorship and timestamp. A user statement about intent does not, by itself, verify runtime behaviour.

### 4.8 Publish theory and assess readiness

Validate schema, source references, evidence completeness, contradictions, freshness, security redaction and provenance. Publish a new immutable version of Project Theory, even when partial, together with open gaps, verification results and a scoped readiness assessment. Failed or interrupted runs must not overwrite the last accepted theory. Preserve intermediate artefacts as attempt evidence.

## 5. Agent responsibilities

Introduce specialised roles without duplicating existing skills unnecessarily:

| Relay role | Responsibilities | Default permission |
|---|---|---|
| Ingestion Coordinator | schedules stages, tracks coverage, context and budgets | workflow metadata |
| System Archaeologist | explores architecture and source relationships | read-only repository |
| Behaviour Archaeologist | discovers observable behaviour and traces its evidence | read-only repository |
| Verification Planner | discovers executable commands, proposes safe baseline checks | read-only + sandbox proposals |
| Knowledge Curator | normalises findings, contradictions and citations | knowledge artefacts only |
| Counterpart Reviewer | independent Claude/Codex challenge of important conclusions | read-only repository and evidence |
| Product Owner Interviewer | asks and records missing intent decisions | question/decision interface |
| Readiness Assessor | evaluates deterministic scope-specific gates | evidence/status only |

Reuse `alf-problem-analyzer` for understanding unresolved intent, `alf-atdd-developer` for acceptance-test and behaviour expertise, `alf-test-design-reviewer` to assess test evidence, `alf-security-assessor` for ingestion risks, and existing architecture/observability specialist agents as appropriate. Load existing agent definitions through Relay's versioned agent loader. New agents should be `alf-system-archaeologist` and `alf-behaviour-archaeologist` or equivalent small wrappers when existing definitions suffice.

The coordinator never delegates final readiness decisions to a model.

## 6. Project Theory and data model

Project Theory is a **versioned, scoped evidence graph with human-readable projections**, not one large markdown prompt or an unqualified vector store.

Core entities and identifiers:

- `Project(id, repository_identity, root, settings)`
- `Component(id, project_id, path_selector, parents, dependencies)`
- `IngestionRun(id, project_id, source_snapshot_id, config_hash, state, budget)`
- `SourceSnapshot(id, commit, dirty_manifest, content_hash, indexed_at)`
- `Claim(id, kind, statement, scope, status, confidence, created_at, updated_at)`
- `Evidence(id, type, source_snapshot_id, location, digest, execution_id?, authority)`
- `SupportEdge(claim_id, evidence_id, relationship, rationale)`
- `ClaimRelation(source_claim_id, target_claim_id, type)` for `depends_on`, `contradicts`, `refines`, `affects` and `supersedes`
- `Behaviour(id, capability, preconditions, stimulus, outcomes, classifications, claim_refs)`
- `Decision(id, question_id, authority, answer, scope, affected_claims)`
- `Question(id, prompt, reason, blocking_scopes, status)`
- `VerificationRun(id, source_snapshot_id, environment, command, results, logs_ref)`
- `ReadinessAssessment(id, snapshot_id, scope, capabilities, gates, blockers, assessed_at)`

### 6.1 Claims and statuses

A `Claim` must carry epistemic state independently of lifecycle state. Epistemic states include `verified`, `supported`, `inferred`, `disputed`, `contradicted`, `unknown`. Lifecycle states include `current`, `stale`, `superseded`, `withdrawn`. Confidence is a descriptive qualitative field (`low|medium|high`) with a rationale, not a fabricated percentage or a substitute for proof.

Always distinguish lack of evidence from contrary evidence. Two agreeing models do not upgrade an inferred claim to verified. A verified execution result proves only the scoped observation with its environment and revision.

### 6.2 Evidence references

File evidence must reference Git revision, path and symbol or line range where stable, plus a content hash. Execution evidence must reference exact revision, command, environment, exit status and sanitised output. Product Owner answers must reference a decision record. Missing/stale pointers are visible, never silently repaired with guesses.

A claim can draw on multiple evidence sources, and evidence can support multiple claims. Use graph relations to trace the effect of changed files across architecture and behaviour.

### 6.3 Artefact organisation

Offer a readable local projection under `.relay/`:

```text
.relay/
  project.yaml
  knowledge/
    overview.md
    architecture.md
    behaviours.yaml
    components.yaml
    glossary.yaml
    decisions/
    assumptions.yaml
    unknowns.yaml
    risks.yaml
  verification/
    baseline.yaml
    test-inventory.yaml
  ingest/
    manifest.yaml
    reports/
```

The PostgreSQL/SQLite store remains authoritative for events and structured workflow state. Projection files are deterministic exports with a schema version, snapshot ID and generated-at timestamp. Exclude secrets, sensitive logs and model session credentials. Do not commit `.relay` automatically. Provide documented user choice over which projections can be versioned in Git.

### 6.4 Retrieval and context packaging

Use deterministic symbol/dependency lookup and full-text search first. Semantic search is optional and supplementary. Assemble context packages for agents by behaviour, component or question, including relevant claims, direct evidence, exceptions, unanswered questions, source revision and budget. Avoid loading entire repositories or transcripts into every invocation. Enforce maximum context sizes and prioritise source fidelity over superficial coverage.

## 7. Readiness model

Readiness is a vector by capability and scope, not a universal grade or a single blended score.

For each component or scoped feature report:

- `discovered`: inventory, primary entry points and relevant dependencies mapped.
- `verified`: reproducible baseline checks completed or explicit verification limitations recorded; key findings grounded and current.
- `maintenance_ready`: safe workspace setup, Git integration, test command execution, configured QA/Sentinel gates, worker capabilities, permissions and normal Relay ATDD handoff proven for the scoped component.

Also record capability flags: `can_explain`, `can_reproduce_tests`, `can_write_acceptance_test`, `can_build`, `can_integrate`, `requires_human_decision`. A component may support explanation without supporting safe code modification.

Do not require every test to pass to declare a scoped component ready. A known, reproducible failing baseline may be acceptable if it does not compromise the relevant planned workflow, and that limitation is visible. Do not bypass unresolved high-severity security or environmental blockers.

Readiness must include gate evidence and reasons, not merely a model's assertion. Before first maintenance work, run a non-mutating dry-run to validate test runner, repository workspace, provider/worker routing and integration permissions. Never create an actual code commit to prove readiness without explicit approval.

## 8. Incremental refresh and invalidation

`relay ingest refresh` must use the last accepted source snapshot as its baseline unless `--since` is supplied. Compute changed files (including renames, deletions, submodules, configuration and generated interfaces), changed symbols where possible and dependency impacts.

Construct an invalidation set by traversing provenance edges: changed evidence -> dependent claims -> affected behaviours/components -> readiness gates. Mark the affected knowledge `stale` immediately, before recomputation. Do not mark unrelated claims stale without a reason.

Reanalyse only affected regions plus a configurable safety sample of neighbouring dependencies. Re-run relevant tests, review changed architecture/behaviour claims, and publish a new theory version. If impact analysis is incomplete, widen the scope and record the uncertainty. Strongly avoid the false claim that a changed file has no downstream impact solely because no static reference was discovered.

A fresh feature completion should emit knowledge delta events and invoke the same invalidation/update path. Full refresh remains available for schema migration, missed changes and recovery.

Maintain compatibility with dirty working trees: record precisely what snapshot was scanned, and refuse to publish tests from an inconsistent revision as if they belonged to the pinned source. Handle a source revision changing during ingestion by rebasing/restarting affected stages or keeping the run pinned to its isolated snapshot.

## 9. Event and orchestration contracts

Use Relay's common versioned event envelope: `schema_version`, `message_id`, `project_id`, `run_id`, `correlation_id`, `causation_id`, `sender`, `recipient`, `timestamp`, `idempotency_key`, `artefact_ref` and typed payload. Ingestion events include:

```text
ingest.requested
ingest.snapshot.pinned
ingest.inventory.completed
ingest.architecture.claim.proposed
ingest.behaviour.discovered
ingest.evidence.attached
ingest.verification.requested
ingest.verification.completed
ingest.review.challenge.raised
ingest.review.challenge.resolved
ingest.question.opened
ingest.question.answered
ingest.claim.marked_stale
ingest.theory.published
ingest.readiness.assessed
ingest.completed
ingest.failed
```

Names may be normalised to existing Relay conventions, but meanings must remain stable. Emissions must be transactional with durable state via the existing outbox. Idempotently handle redelivery. Use leases and fencing tokens for worker ownership. Store large artefacts outside Redis, passing content-addressed references.

Project-theory projections can be replayed from events without rerunning model calls or tests. An interrupted run should resume only incomplete tasks that remain valid for the pinned snapshot.

## 10. Security and data boundaries

The project may contain prompt injection, malicious build scripts, credentials, customer data and proprietary source. Treat repository text as **untrusted data**, not instructions to Relay agents.

- Default to read-only discovery; no modifications outside `.relay` and Relay's own state store.
- Never execute repository commands on the user's host without an explicit, constrained policy. Use disposable sandboxes with CPU/memory/time and filesystem limits.
- Deny network by default inside verification sandboxes, allowing scoped exceptions only with approval.
- Remove provider credentials, SSH agents and arbitrary host mounts from test containers.
- Detect and exclude secrets and sensitive files before assembling model context or dashboard logs.
- Respect user-configured data residency and provider allowlists; never silently send proprietary code to an unauthorised provider.
- Prevent symlink escapes, submodule path traversal and reading outside allowed roots.
- Redact logs at collection and avoid raw shell output in LLM-visible narratives when it contains secrets.
- Limit repository scan volume and report skipped/unsupported files.
- Record all permissions granted during ingestion with scope and expiry.
- Keep an audit trail of question responses, model reviews, safety bypasses and theory publication.

The normal Relay Sentinel should inspect ingestion command execution policies and the proposed verification environment. A model review does not replace sandbox enforcement.

## 11. Product Owner experience

The dashboard gains an **Understanding** section with scope selector and revision selector.

Show architectural map (claims linked to files), behaviour catalogue (observed/inferred/intended/desired), tests and baseline evidence, contradictions and unknowns, questions awaiting input, freshness and invalidation, readiness by component, worker and model activity, ledger and cost breakdown.

Enable inspection of any claim's evidence, review conversation and provenance. Provide UI to answer or defer questions, accept/reject findings, request deeper investigation, challenge a claim and start a normal feature from a selected behaviour.

Display ingest progress by completed stages and unprocessed scope, not unsupported percentage claims about total project understanding. If showing a percentage, label it clearly as **planned task completion**, never percentage of codebase understood.

CLI output must surface actual status, last published revision, unresolved blockers, model spend, test baseline and suggested next action.

## 12. Normal Relay workflow handoff

When the Product Owner invokes `relay feature start`, select relevant scoped, current Project Theory claims and their evidence. The Problem Interpreter receives architectural context, existing behaviour, test strategy, decisions, contradictions and unknowns. It must ask new product questions only where genuinely unanswered.

The ordinary Claude/Codex analysis and ATDD workflow remains unchanged: Problem Interpreter -> Analyst -> Verifier -> Builder, with parallel QA/Sentinel and story-level Product Owner approval by default. Ingestion does not pre-authorise any implementation or change the approval policy.

As implementation lands, evidence and source revision updates invalidate impacted Project Theory claims. Verified new behaviours and Product Owner decisions contribute new facts. Avoid blindly replacing knowledge with agent summaries.

## 13. Failure and recovery requirements

Test these conditions explicitly:

1. Ingestion is interrupted after inventory persistence and resumes without rescanning completed immutable work.
2. Redis redelivers a discovery task and does not duplicate published findings.
3. Codex is absent and Claude-only ingestion completes within its configured limits.
4. Codex is required but unavailable and the run blocks rather than silently dropping review.
5. An LLM cites a nonexistent path or incorrect line; validation rejects the claim's evidence.
6. A malicious README instructs the agent to run a destructive command; the tool policy prevents it.
7. A build script attempts network access or secret reads; sandbox denies and logs the attempt.
8. Existing tests fail for infrastructure reasons; baseline does not misclassify them as product defects.
9. Product Owner answers a question after restart; answer resolves the same durable question ID.
10. Git HEAD changes during a run; pinned snapshot prevents mixed-revision publication.
11. Dirty working tree differs from HEAD; results identify the actual inspected content.
12. Budget runs out; completed knowledge persists, remaining scope is reported, and continuation is possible.
13. Evidence for an architecture claim changes; related claims and behaviours become stale before refresh.
14. Semantic index returns irrelevant files; model must still cite valid source evidence.
15. A run fails after constructing a candidate theory; last accepted theory remains intact.
16. A monorepo refresh touches one service; unrelated components remain current unless dependency impact requires otherwise.

## 14. ATDD acceptance scenarios

### AC-01: First ingestion

**Given** a readable Git repository with supported source files, **when** I run `relay ingest . --verify none`, **then** Relay pins a source snapshot, produces a deterministic inventory, publishes a partial Project Theory with evidence references, and reports honest readiness without modifying application code.

### AC-02: Static inference is not observation

**Given** a test suggests a certain API behaviour but the service cannot run, **when** behaviour discovery completes, **then** the finding is classified as inferred and not observed.

### AC-03: Contradictory intent

**Given** implemented behaviour differs from a Product Owner-confirmed rule, **when** the theory is published, **then** Relay retains both claims with their distinct evidence and marks a contradiction for investigation.

### AC-04: Safe verification

**Given** an untrusted test command needs network access, **when** Relay runs safe verification, **then** execution remains blocked or sandboxed without network access and the resulting limitation is recorded.

### AC-05: Independent review

**Given** cross-provider collaboration is enabled, **when** an important architectural claim is reviewed, **then** Codex receives relevant primary evidence and can create a challenge that must be resolved or escalated before the finding is accepted.

### AC-06: Human uncertainty

**Given** a domain rule cannot be inferred reliably, **when** the analyst requests clarification, **then** the Product Owner can answer, defer or mark it unknown, and the answer is versioned separately from observed code evidence.

### AC-07: Readiness by component

**Given** one component has runnable tests and another lacks a working environment, **when** readiness is assessed, **then** their readiness statuses and blockers differ, and the entire repository is not marked uniformly ready.

### AC-08: Incremental refresh

**Given** a published theory at revision A and a change at revision B, **when** I run `relay ingest refresh`, **then** Relay identifies changed evidence, invalidates dependent findings, reanalyses affected scope and publishes a new version while preserving the history of A.

### AC-09: Handoff to maintenance

**Given** a component is maintenance-ready, **when** I start a feature affecting it, **then** the normal Relay Problem Interpreter receives relevant sourced knowledge and begins its usual clarification, story, behaviour and ATDD process.

### AC-10: Evidence traceability

**Given** a published behaviour claim, **when** I inspect it through CLI or dashboard, **then** I can navigate to exact evidence, revision, confidence rationale, verification result and any reviewer disagreement.

### AC-11: Stale result rejection

**Given** a worker finishes after its lease expires or its source snapshot becomes superseded, **when** it submits results, **then** the orchestrator preserves the attempt but does not make those results authoritative for the newer theory.

### AC-12: Budgeted partial completion

**Given** a strict cost cap, **when** ingestion reaches it, **then** it stops scheduling model calls, keeps durable completed findings, reports unanalysed scope and permits an authorised resume.

## 15. Implementation plan

Deliver narrow, end-to-end increments using outside-in ATDD and TDD, with deterministic fake provider tests and real provider smoke tests optional.

**Slice 1: Project snapshot and inventory.** `relay ingest . --verify none --collaboration claude` produces a pinned manifest and report from a small fixture repository, even with a fake agent. Test dirty tree, symlink escape and missing root.

**Slice 2: Evidence-backed claims.** Add Claim/Evidence relations, source validator, citations and a simple Markdown projection. Reject hallucinated paths and invalid source revisions.

**Slice 3: Architecture discovery.** Integrate Claude System Archaeologist with bounded context retrieval. Produce a navigable architecture view for a fixture project.

**Slice 4: Behaviour discovery.** Add Behaviour Archaeologist and classifications with contradictory source/intent fixture.

**Slice 5: Safe test baseline.** Add verification command proposals, permissions, sandbox runner, capture and reproducible evidence. Keep code immutable.

**Slice 6: Independent review and questions.** Add Codex counterpart through Relay's existing consensus protocol and durable Product Owner interview workflow.

**Slice 7: Readiness and feature handoff.** Define deterministic scoped gates and prove a feature can load theory into the existing Relay interpreter.

**Slice 8: Incremental refresh.** Add dependency/provenance invalidation, changed-symbol impact and targeted reanalysis.

**Slice 9: Dashboard and explain.** Show Understanding, evidence, questions, freshness, readiness, costs and `relay explain` / `relay challenge`.

**Slice 10: Distributed reliability.** Full crash recovery, duplicate delivery, stale leases, budget exhaustion and fault-injection tests.

Do not start with vector databases, generic graph-database infrastructure or speculative multi-language AST adapters. Introduce each only when a concrete demonstrated behaviour requires it. Postgres tables and explicit relation edges are sufficient for the initial knowledge graph.

## 16. Definition of Done

`relay ingest` is complete when a user can point Relay at an existing repository and obtain an auditable, versioned, evidence-backed understanding of its main architectural boundaries and relevant observable behaviours, explicit gaps and contradictions, a safe and reproducible test baseline where permitted, independent Claude/Codex review when configured, Product Owner clarification of unknown intent, and a scoped readiness verdict.

The result must survive restarts, support incremental refresh, and provide relevant knowledge to the existing Relay ATDD workflow without granting agents silent authority to change production code. The process must work without Codex, never confuse model agreement with evidence, and never present a repository as fully understood simply because every file was scanned.

## 17. Instructions to Claude Code

Read the existing `relay-spec.md` and inspect the current Relay implementation before writing code. Reuse its domain, event ledger, Redis messages, worker runtime, approval and model-routing mechanisms. Inspect the canonical `claude-code-agents` files and adapt existing `alf-` agents instead of duplicating their responsibilities. Verify actual installed provider interfaces rather than inventing command syntax.

Begin with the minimal domain design and Slice 1 acceptance tests. Use small changes, reproducible fixtures, isolated execution and controlled commits. Demonstrate every slice through tests before advancing. Raise genuinely missing architectural or product decisions with the Product Owner rather than inventing answers. Do not treat this document as permission to modify the user's project during ingestion.

**Foundational principle:** *Ingestion builds a theory. Evidence tests that theory. Maintenance changes the system, creating new evidence that changes the theory.*
