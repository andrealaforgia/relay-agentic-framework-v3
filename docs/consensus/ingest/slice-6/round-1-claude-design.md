# Relay Ingest, slice I-6: independent review, and questions (design)

Provenance: written by Claude (Fable 5.2) on 2026-12-03 for review by Astra (gpt-6.2-astra via Codex). Round one of at most three for this design (D-8).

The brief: "Add Codex counterpart through Relay's existing consensus protocol and durable Product Owner interview workflow." Sections 4.6 and 4.7; AC-03, AC-05, AC-06; failure conditions 3, 4 and 9.

Everything is built and tested on stand-in providers. No real Codex or Claude call is made by this slice's tests (D-20), and none by me without the Product Owner's word.

## What I take from the existing protocol, and what I do not

Relay's exchanges (slice 4) are of a roadmap proposal and its gate: their material, their rounds and their carrying-on are that gate's. I take their rules and not their tables:

- a reply takes effect only for the round that is owed;
- findings have states of their own, which a provider's availability does not change;
- reaching the cap is never agreement;
- an acceptance is of exactly the material shown.

A review of claims is its own entity, made by ingestion calls (D-33), which already have admission, allowance, packages, recovery and accounts.

## 1. A review

**What it is.** A review is of named claims of one run, at one claims revision, by one reviewer. It has rounds. Each round is one ingestion call of stage `review`, as role `counterpart-reviewer`.

**What is reviewed.** `relay ingest review [--claim CLAIM]... [--with codex|claude]`. Without `--claim`, by rule, in this order, at most 40: claims a recorded contradiction touches; claims under an outcome or failure mode of a behaviour; claims of the architecture kinds. What the rule passed over for the limit is listed as not reviewed.

**What the reviewer is given.** For each claim: its identity, kind, statement, scope, basis and citations. As files: exactly the files those claims cite, whole, by the package's eligibility and redaction (I-3). Not the author's status, confidence or rationale, not who asserted it, and no other claim. A citation whose file cannot be given is said, by count, as I-3 says what was left out.

**What it replies.** One verdict a claim: `accept`, `challenge`, or `request_information`.

- A **challenge** names the claim, gives counterevidence as citations into the files it was given, says what investigation it asks for, and what would resolve it. Relay checks each citation as it checks any evidence: the path was given, the lines exist. A challenge with no citation that checks is refused, and its claim is **not reviewed**.
- A **request for information** says what is missing. It carries no counterevidence.
- A claim with no verdict, or a verdict that is refused, is not reviewed.

**What it changes.** Nothing of the claim. Counterevidence is recorded as evidence of its own, attributed to the reviewer, with the relationship `contradicts` and the review it came from. A claim's review standing is derived when read:

- `not reviewed`;
- `accepted by a reviewer` (its latest verdict in a finished round is `accept`, and no challenge of it is open or escalated);
- `challenged`; `information requested`;
- `escalated` (below);
- and always **by whom**: another provider, or the same provider in an independent session.

Two models agreeing does not change what a claim's citations earn. `accepted by a reviewer` is shown beside a claim's asserted status and never in place of it.

## 2. Challenges, responses and rounds

- A challenge is `open` from the round that raised it.
- **A response** is the author's side: `relay ingest review respond REVIEW FILE`, a document `relay.ingest.response/1` with, for each challenge, `concede` or `rebut`. A concession names a superseding claim handed in by the same document's proposal, or withdraws nothing and says so (the claim stands, conceded). A rebuttal is a statement with citations that check. A response is judged as a proposal is: receipt, replay, refusals one by one.
- **The next round** gives the reviewer each open challenge with its response and, where the claim was superseded, the successor with its citations. It replies `accept` (the challenge is `resolved`, saying by which response) or `maintain`.
- **The limit** is two reviewer rounds by default, three at most, set when the review is made. After the last, every challenge still open is `escalated`, and a question is made of it (section 4). A request for information unanswered at the limit is escalated the same way. **Reaching the limit is never acceptance.**
- A round is owed by one call. A reply for a round that is not owed, or of a review at another claims revision than its round was made at, is recorded as unusable and changes nothing.

AC-05 is this: Codex receives the primary evidence, can challenge, and the claim is not `accepted by a reviewer` until that is resolved or escalated.

## 3. Who reviews, and what happens when they cannot

A run records `--collaboration`: `auto`, `claude`, or `claude,codex`.

- **`claude,codex`: Codex is required.** If Codex cannot review (no approval of `codex` for the project's source, no boundary pass, no client, not logged in), `relay ingest review` makes no call, records the review as **blocked: the counterpart is required and unavailable**, and exits 3. It is never done by Claude in its place (failure condition 4).
- **`claude`:** the reviewer is Claude in an independent session: another call, another role, given only what section 1 says. Recorded and shown as the same provider (failure condition 3).
- **`auto`:** Codex if it can, else Claude, and the review says which and why.
- `--with` may ask for the stricter, never the weaker: `--with claude` on a `claude,codex` run is refused.

**Codex as a provider of ingestion calls.** `relay ingest allow codex` approves the project's source for it (D-34). A call's provider becomes part of its means; the Codex adapter serves the same request. Its cost has no price (D-22): it counts against the run's calls and never against a cost limit, and is shown as of unknown cost. It needs its own boundary pass.

## 4. Questions and decisions

**A question** is durable from the moment it is made: an identity, the run, what it is about, the prompt, why it cannot be established, what stays unknown without an answer, the scopes it holds up, a priority and a state.

**Where one comes from.** Only from something recorded that is unresolved:

- an escalated challenge or request for information;
- a part of a behaviour where a document says otherwise than what is inferred (I-4);
- a claim asserted `unknown`, or disputed, about which an operator asks: `relay ingest ask --about CLAIM TEXT`.

`relay ingest questions derive` makes those of the first two kinds that do not exist yet. A question about anything else is refused: there is nothing recorded that it would settle. The same subject with the same prompt, case and spacing apart, is the same question.

**Priority** is by rule: escalations first, then conflicts under a behaviour, then disputed claims, then unknowns. Questions are listed grouped by component.

**An answer** is the Product Owner's decision, through the deciding path: shown before the passphrase, a receipt, replay by request identity, stale against the question's state as shown.

- `relay ingest answer QUESTION --text T [--intended CLAIM]`, or `--defer`, `--unknown`, `--not-applicable`.
- It is recorded as a decision: its identity, the question, who, when, the kind, the text, the claims it affects. Answering again is a new revision of the decision; the earlier stays.
- **It is not evidence of what the code does.** It cites nothing, changes no claim's status, and is stored apart from claims and their evidence (AC-06).

**Intended.** For a conflict, `--intended CLAIM` names which of the claims in the conflict states the rule the Product Owner intends. From then:

- the part of the behaviour shows **intended, by decision D of the Product Owner**, with that claim's statement;
- where the intended claim is not the one inferred from the code, the part shows **the implementation differs from a rule the Product Owner confirmed: for investigation**, with both claims and their evidence (AC-03);
- `intended` on the behaviour is no longer unset. `observed` and `desired` are untouched.

**After a restart** a question is answered by its identity; nothing of it lives in a process (failure condition 9).

## Steps

1. Questions and decisions; `intended`; AC-03 and AC-06.
2. Codex as a provider of ingestion calls; `--collaboration` enforced.
3. Reviews: rounds, verdicts, counterevidence, responses, the limit and escalation; AC-05.
4. Views (`relay ingest review`, `reviews`, `questions`), `claims.md`, `status`, `USAGE.md`.

## What I know is thin

- **No model writes questions or responses in this slice.** Questions come by rule and from an operator; a response is a document someone hands in. An author's call that answers a challenge is not built.
- **A reviewer sees whole cited files and nothing else.** It cannot look for counterevidence in files no claim under review cites.
- **The reviewer's independence is by construction of what it is given,** not by anything Relay can check of the model.
- **`important` is three rules and a limit of 40.**
- **Ingest questions are not in `relay inbox`** in this slice: they are in `relay ingest questions` and counted in `status`.
- **Codex's calls have no price,** and a recovery that looks for a provider by its session cannot find Codex's that way.
- **No real provider has run I-3, I-4 or this.**

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for the slice I-6 design).
