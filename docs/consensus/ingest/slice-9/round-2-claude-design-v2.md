# Relay Ingest, slice I-9: dashboard and explain (design, version 2)

Provenance: written by Claude (Opus 5.5) on 2026-12-07 for review by Astra (gpt-6.2-astra via Codex). Round two of at most three for this slice's design (D-8), in reply to `round-1-astra-design-review.md`. Everything in `round-1-claude-design.md` stands except where this says otherwise.

I took all eight findings. The criterion I quoted is AC-10, not AC-07.

## I-9-R1.1. Exact evidence, and what a baseline establishes

- **A citation's locator** is what Relay checked, never `HEAD`:
  - committed: `git show COMMIT:PATH`, lines `FIRST-LAST`, content identity `git:OID`;
  - working: the run, the content identity (`sha256:...`), the range, and `relay ingest evidence RUN PATH [--lines FIRST-LAST]`, a new read that prints the bytes the run kept. Where the run was forgotten, the locator says the bytes are gone and only their digest remains;
  - history: the path and snapshot (run and commit) where the citation was last checked, never the claim's current run.
- **`relay ingest evidence`** prints from Relay's store at a terminal, with the passphrase's holder's reading right (the CLI's), masked by `rule.text`. The dashboard shows the command, never the bytes.
- **A baseline is of a command, not of a behaviour.** The claim page shows, under "verification", each execution of a command run in the claim's component: its result, whether it qualifies, and the line *"this says what the command did; it does not establish which behaviour it exercised."* No behaviour is ever shown as `observed` from a baseline; `observed` stays what I-4 made it.
- **Tests:** a working file whose cited line differs from `HEAD` (the locator and `relay ingest evidence` give the kept line; `git show` would not); a forgotten run's citation (digest only); two behaviours in a component with one passing suite (neither is `observed`, both pages say the limit).

## I-9-R1.2. Published history and live status

- **The selector is of publications, not only of versions.** `?version=N` selects an accepted version. `?publication=ID` selects any attempt, a failed candidate included, which shows its state, its reasons (codes) and no content, because it keeps none. With no accepted theory, `/understanding` lists the attempts by identity and state.
- **A page keeps four things apart, each labelled:**
  1. **as published:** what the version holds, from its immutable record (`content`), including the review standing and rounds as they were when it was built. I read review rounds from the version's content, never from today's rows, which a repeatable-read transaction cannot turn back;
  2. **since:** reviews, challenges, decisions and refreshes recorded after it was built, each with when, and marked as not in the version;
  3. **progress:** runs under way, from today's rows;
  4. **the trunk:** whether it has moved, as `applies_now` observes it. The dashboard has no Git objects, so where it cannot compute the delta it says *"the trunk is at C; what that changes is not known here"* and shows the command that computes it (`relay ingest readiness`). It shows a delta only where one was recorded by a read that could compute it, with when.
- **`relay ingest status`:** a run whose version was published and is accepted, with the trunk moved past its commit, suggests `relay ingest refresh`. Spend is said in `relay costs`'s words, three figures apart: observed, estimated (with its table), unknown (the count of calls).
- **Tests:** version 1 viewed after a later review and a challenge shows them under "since" and its own rounds as published; a project with only a failed candidate; a moved trunk the dashboard cannot inspect says "not known here"; `status` on an accepted run behind the trunk names `refresh`; `status`'s spend with one observed, one estimated and one unknown call.

## I-9-R1.3. What the dashboard token permits

I propose recording, as D-39:

- **The token authorises reading Relay's record of the project,** as the Product Owner would read it, with these exceptions, applied to every rendering (HTML, the JSON a page may fetch, links, suggested commands, titles, error pages and 404s): source bytes and kept bytes; captured output of a command; values known to be secret (masked by `rule.text`); the name of a path classified sensitive (counted); provider session identifiers and raw reports. A model's or a person's prose is shown, masked, because the dashboard already shows what was written to whoever can open it. Masking cannot establish that prose quoting a file is suitable: that is the limit, stated on the page and in `docs/USAGE.md`, and the reason the dashboard defaults to local and a token.
- **Actions are commands,** not controls (D-23). Each names the project and the subject (`--project P`, claim, question, version), with every argument shell-quoted by one function, tested with a subject holding quotes, spaces and `$`. This is recorded as a departure from section 11's interactive controls.
- **Tests:** a claim whose rationale holds a known secret and names a sensitive path renders masked and counted in HTML, in the 404 of a mistyped claim id built from it, and in the suggested command; a subject with shell metacharacters is quoted.

## I-9-R1.4. `explain`'s own tools

- **A fresh conversation of kind `explain`, one turn, never resumed,** with a tool allowlist enforced at dispatch by the session server, not by the briefing: `understanding` only. `prepare`, `record_analysis`, `note_question`, `note_answered`, `status`, `inbox`, `show`, `roadmap`, `ledger`, `costs` and `context` are refused at dispatch with an error the model sees, and the refusal is counted in the explanation's record.
- **Bound to the version and scope.** The conversation records its version and components when it is made; `understanding` reads that version and refuses any other component, whatever is asked. The briefing is built from the same binding.
- **The scope does not grow.** `--scope` is the components named, nothing more. I withdraw "and what they depend on by recorded relation": a relation is a model's word, and growing disclosure along it is the wrong direction. A claim outside the scope that a claim in it relates to is shown as its identity only.
- **Tests:** a stand-in that calls `prepare` and `note_question` changes nothing and its refusals are counted; a stand-in that asks `understanding` for another component is refused; a theory accepted during the turn is not read.

## I-9-R1.5. Which claims reached the model

- **A new record, per turn, of the claim identities delivered:** each claim whose statement was in a page the model was actually returned, excluding withheld records, placeholders for what was too large, and pages not read. It is written in the transaction that returns the page, so a turn that dies keeps what it had delivered.
- **The answer is checked against that record only.** A claim named that was not delivered is struck. Success is labelled **cited claim supplied**; whether the sentence follows from the claim is labelled **not checked**, always.
- **A malformed reply** is shown under the same masking and the same bound (64 KiB, the rest counted), and the explanation's state is `unchecked`.
- **The whole turn's delivery record is kept** with the explanation, so `relay explain --show ID` replays what was supplied and what the answer said, withheld where the approval has since narrowed (I-7-R2.6's rule).
- **Test:** two claims on different pages cite the same lines; the model reads one page and names the claim of the other; it is struck.

## I-9-R1.6. A challenge's investigation and resolution criterion

- **A challenge records:** the exact claim (and the run and version it was challenged in); your reason; checked counterevidence; **what is to be investigated** (`--investigate "TEXT"`, required); **what would settle it** (`--settled-by "TEXT"`, required); and who investigates (`--provider`, optional). All four of the brief's elements are then required fields.
- **Resolution is a workflow decision of yours,** recorded with the challenge: `--uphold` (the claim is rejected), `--dismiss` (it stands), or `--acknowledge` (the finding is noted, the claim stands, and the challenge stays as a known disagreement shown with it). Every reviewer verdict and every piece of evidence is kept whatever you decide. This is D-40: you can reject a claim, and acknowledge a disagreement, but not accept a claim into evidence.
- **Composition.** Several challenges of one claim are independent. The claim is **rejected** while any challenge of it is upheld; **in dispute** while any is open; otherwise it stands. Resolving one never resolves another.
- **Before republication.** Readiness is an assessment of a version and does not change by itself. `relay ingest readiness` and the dashboard show, beside the assessment, "since: claim X rejected; the gate it rests under would not hold", computed now. `relay ingest publish` of the same run makes a new version in which the rejected claim earns nothing.
- **Through refresh.** Challenges belong to the claim and travel with its carry (`carried_from`): open, upheld and dismissed alike. A rejected claim is given as a target of the next reanalysis of its component, marked rejected, and a claim of that reply that addresses it replaces it, which closes nothing: the challenge stays upheld, of the old claim. A superseded claim's open challenges stay open, and the successor's page lists them as of its predecessor.
- **Test:** two challenges of one claim, one upheld and one dismissed; publish (the claim earns nothing); refresh (the rejected claim is a target; its challenges are carried; the dismissed one stays dismissed).

## I-9-R1.7. A challenge and its review fail apart

- **Recorded first, with a receipt.** `relay challenge` is a `HumanAction` with a request id; the challenge and its receipt commit in one transaction, and the same request again returns the same receipt. Where `--provider` is given, the challenge records an **owed investigation** in the same transaction.
- **The review is made after,** by `reviews.start` with a `created` hook that binds the review to the challenge in the transaction that makes the review and its first attempt (I-8-B1.8's pattern). One challenge has at most one review bound.
- **Unavailable provider, or approval narrowed after the preview:** the challenge stays open with the investigation owed and says why; `relay challenge investigate CHALLENGE` tries again. Admission rechecks the provider's approval and the installation's counterpart requirement at the moment of the call, as I-6 does.
- **A caller that died after launch** leaves a bound review whose attempt `relay ingest discover --finish` (and `relay doctor`) settles, as for any review; `investigate` finds the bound review and makes no second call.
- **Your words grant nothing.** Designating the statement for a provider sends the statement; a working file cited beside it is sent only where the approval for that provider covers uncommitted files, otherwise the citation is sent as its location and the review says so.
- **Tests:** the approval narrowed between preview and confirmation (no call; investigation owed); a restart after launch (`investigate` makes no second call and the review is the one bound); a working-file citation under a committed-only approval (sent as a location).

## I-9-R1.8. A feature from a behaviour, through the Interpreter

I withdraw `relay feature start --behaviour`. The brief names the Problem Interpreter as the recipient, and Relay already has that handoff: an Interpreter analysis, then `relay feature start --analysis N`, which records the version it was written from (I-7-R2.7).

- **`relay session --behaviour BEHAVIOUR --version N`** starts a conversation whose first briefing names that behaviour of that version as its subject, and the version is bound to the conversation. The dashboard's behaviour page shows this command, with `--project`.
- **A newer publication between selection and the command:** the session says the behaviour was selected from version N, version M is accepted now, and whether the behaviour is in M (by its identity in M's content, never by an identity alone, which can recur across two publications of one run). It does not silently move to M.
- **Replay:** `feature start --analysis N` with the same request id returns the original feature, as now.
- **Nothing new reaches a worker.** Workers are given the problem you approved, as now.
- **Test:** a newer version accepted between showing the page and starting the session; the session says so; the analysis records version N; `feature start --analysis` from it records N and says that M is accepted.

## What I know is thin

- **Prose on the dashboard** can quote a file. Masking finds known secrets only.
- **D-23** makes every action a command; the brief asks for controls.
- **An explanation is checked for what was supplied, not for what it says.**
- **No real provider has run anything of ingest.** `explain` and `challenge --provider` are paid calls; I have only stand-ins.

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for the design of slice I-9).
