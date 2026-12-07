# Relay Ingest, slice I-9: dashboard and explain (build contract)

Provenance: written by Claude (Opus 5.5) on 2026-12-07. Not reviewed. Astra reviewed the design in three rounds and challenged each time (D-8). This contract is what I build: versions 1 to 3 as amended by review 3, with every finding of review 3 taken. It is the reference for the slice as built.

## C-1. Understanding, on the dashboard (read-only, D-23, D-39)

- **Pages:** `/understanding`, `/understanding/claims`, `/understanding/claim/{id}`, `/understanding/behaviours`, `/understanding/verification`, `/understanding/questions`, `/understanding/runs`. Each read is one repeatable-read, read-only transaction.
- **Selectors:** `?version=N` (accepted versions), `?publication=ID` (any attempt, a failed one showing state and codes only), `?component=PATH`. With no accepted theory, `/understanding` lists the attempts. Unknown values are a 404 listing what exists. Links keep the selectors.
- **Four things apart, labelled:** *as published* (from the version's content), *since* (reviews, challenges, decisions, refreshes recorded after it was built), *progress* (runs under way), *the trunk* (as `applies_now` observes it; "what that changes is not known here" where the dashboard cannot compute it, with the command that does).
- **A claim's page:** statement, rationale, status, lifecycle, impact, standing; citations as locators (C-2); relations both ways; review history as published (C-3); provenance (call, provider, model, run, calls drawn on); questions and decisions; challenges (C-6); verification of commands run in its component, with *"this says what the command did; it does not establish which behaviour it exercised"*.
- **Progress:** stages completed and owed, unprocessed scope, calls with state, provider and model, spend in `relay costs`'s words. A percentage is labelled **planned task completion**.
- **Actions are commands** with `--project` and the subject, every argument shell-quoted by one function.
- **D-39, what the token permits:** Relay's record of the project, except, in every rendering (HTML, links, commands, titles, 404s and errors): source and kept bytes, captured output, known secrets (masked by `rule.text`), names of sensitive paths (counted), provider session identifiers and raw reports. Prose is shown, masked; masking finds known secrets only.

## C-2. Evidence locators

- committed: `git show COMMIT:PATH`, lines, `git:OID`;
- working: run, path, lines, and the digest of the original bytes, labelled *"sha256 of the bytes this run read from your working copy; no command returns them"*, with the retention state of the run that supplied the citation (kept, or removed by `forget`, even where another run holds the same bytes, and when a later run carries it as history). Where removed: *"Relay can identify this evidence but cannot show its text."*
- history: the path and the run and commit where it was last checked.

## C-3. A version keeps its review history

- **Response revisions are stored** in the transaction that judges them (`reviews.respond`), each with its statement and citations, never overwritten. Each attempt records the response revision it was shown.
- **A theory's content gains `reviews`:** each review of the run's claims, each round, each attempt's state, each verdict with counterevidence, each response revision with whether a reviewer was shown it. The schema version goes up; it is part of the input identity. Pre-upgrade items say which revision is unavailable. An older version says it did not keep its rounds.

## C-4. `relay ingest status`

Read in one snapshot: the accepted version and its commit, and the latest version this run made, with why it was not accepted; readiness by component from the latest assessment, with whether it applies now; blockers (open questions, open challenges, owed approvals and grants, unsettled calls and executions, owed plan operations, budget left); each command's baseline and the count of behaviours observed; spend as observed, estimated (with table) and unknown (count); `next`, one command with its project, by precedence: settle, give, resume, publish, refresh (where the accepted run is behind the trunk).

## C-5. `relay explain`

`relay explain "QUESTION" [--scope COMPONENT]... [--json]`, `relay explain --history`, `relay explain --show ID`.

- A fresh conversation of kind `explain`, one turn, bound to the accepted version and the scope. Refused with exit `3` and no call where there is no approval for `claude`; exit `2` where there is no accepted theory.
- **Tools allowlisted at dispatch:** `understanding` only; every other tool is refused and the refusal counted.
- **Scope bounds everything sent:** briefing, summary, overlay, counts, pages and continuations. Outside the scope is one count. `understanding` with no component lists the bound components only.
- **Inclusion record:** for each response Relay builds, the first briefing included, the identities of the claims whose complete records were in it, written in the transaction that builds it. Labelled *"included in the response Relay built"*.
- **Collection, not streaming:** the reply is collected, bounded (64 KiB), not forwarded as it arrives. It is parsed (`relay.explain/1`), each named claim checked against the inclusion record (struck where not included; *cited claim included*, *meaning not checked*), masked by `rule.text`, and only that result is printed, returned as JSON and kept. A reply that does not parse is kept masked and bounded, state `unchecked`. The call's account is kept whatever the reply.
- It is never a claim or evidence and changes nothing. It is a paid call through the Interpreter's launch, said before it is made.

## C-6. `relay challenge`

`relay challenge CLAIM --because TEXT --cite PATH:FIRST-LAST [...] --investigate TEXT --settled-by TEXT [--provider P] [--run RUN] [--version N]`; `relay challenge investigate CHALLENGE`; `relay challenge resolve CHALLENGE --uphold | --dismiss | --acknowledge [--text WHY]`; `relay challenges [--open]`. Yours, with the passphrase, a request id, and a replayable receipt.

- **Identities:** the challenged occurrence (the claim, its run, the version selected if any) and its lineage (the first claim of its `carried_from` chain). Counterevidence is checked against the occurrence's run.
- **Effect:** the lineage is **in dispute** while any of its challenges is open, **rejected** while any is upheld. Several challenges compose independently. A rejected claim earns nothing (as D-38); a claim in dispute fails every `verified` gate that rests on it. The Interpreter is told the challenge's identity, state and resolution, never the words.
- **Investigation states:** owed (with why), bound (to a review, no taken verdict), answered (a taken verdict for the occurrence's claim, in an attempt whose manifest included this challenge, with its kind, `request_information` included), not reviewed. An applied reply with no taken verdict for the claim leaves it bound, its call and outcome recorded.
- **Sending:** routed and checked before any review is made. The whole is eligible or nothing is sent: the claim by I-6's rule, every cited file, and the prose. Otherwise owed, naming the approval (`relay ingest allow codex --with-uncommitted`). Rechecked at admission. No blocked review is created.
- **Binding and recovery:** the review is made by `reviews.start` with a `created` hook binding it. `investigate` on a bound one retries the same review. An uncertain call whose end is unknown blocks a second launch (admission's guard): it stays bound with the recovery owed (`relay ingest discover --finish`). Once its end is established, `investigate` retries. `relay doctor` reports owed and bound investigations.
- **Resolution** is bound to the challenge's revision shown in the preview. The second of two resolutions from one preview is refused.
- **Publication:** input identity includes the challenge revisions of every lineage in the candidate. An uphold before a candidate is built appears in it; one between build and acceptance supersedes it.
- **Refresh:** a rejected claim is a target of the next reanalysis of its component. Its challenges stay with its lineage.
- **D-40:** you can reject a claim and acknowledge a disagreement; you cannot accept a claim into evidence.

## C-7. A behaviour session

`relay session --behaviour B --version N`: the conversation's subject is `(project, N, B)` for good. The first turn reads N. Later turns read the version accepted when each begins, as any session; where it is not N, the turn is told whether B is in it, revised or absent, by its identity in that version's content. An analysis records the subject and the versions actually supplied (only where theory was supplied). `feature start --analysis` copies both into the origin and the receipt.

## Order of building

1. C-4 status, and C-2 locators (as a shared projection).
2. C-1 dashboard pages, with C-3's storage of response revisions and the theory field.
3. C-6 challenges.
4. C-5 explain.
5. C-7 the behaviour session.
