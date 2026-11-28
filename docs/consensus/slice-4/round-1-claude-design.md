# Slice 4: a counterpart of another provider, and disagreement that is not agreement (design)

Provenance: written by Claude (Fable 5.2) on 2026-11-28 for review by Astra (gpt-6.2-astra via Codex). Round one of at most three for this design (D-8). It is a design: no code of slice 4 exists.

Slice 3c is closed (`docs/consensus/slice-3/README.md`): five steps, none accepted, 139 findings fixed. Relay is now processes and commands, and has delivered one very small feature with the real provider through its command line alone. Every role in it is Claude.

The requirements this slice answers: specification scenario 2 (a second provider challenges, and Relay records the exchange and the resulting decision) and scenario 7 (a blocking challenge means no consensus until it is resolved or explicitly escalated); section 7 (the consensus protocol); section 9 (required, best effort, disabled); section 3.3 (a Codex adapter of its own); section 6.B.2 ("an optional Codex Analyst reviews decomposition and missing cases"); and the architecture's line on consensus: immutable proposals, responses bound to the exact revision, escalation a blocked state with a named owner and never agreement.

You are reviewing a design in which you are the provider being adapted. I have tried to take nothing about Codex from assumption: what I verified is in section 4, and what I did not is said there.

## 1. What is reviewed, and where it sits

**The Analyst's roadmap proposal, and nothing else in this slice.** Today `publish_roadmap` records a proposal and opens its gate to the Product Owner at once. With a counterpart enabled for the roadmap, the proposal is recorded, the gate is not opened, and a piece of work is owed to a new role, `counterpart`: review this exact revision. The gate opens when the exchange has ended, one of three ways (section 2), and what the Product Owner is shown at the gate includes the exchange.

Why the roadmap and not the Interpreter's analysis, which is what scenario 2's words name. The analysis is conversation: it is revised only when a person types a line, nothing in the workflow waits on it, and a consensus on it would gate nothing. The roadmap is the first artefact a model writes that the workflow depends on, the specification gives it a counterpart by name, and everything about it is already deterministic: a revision, a digest, a gate, an owner. The mechanism is written for "a proposal of some kind, by revision and digest"; this slice gives it one kind.

## 2. The exchange

**Records.** An exchange belongs to one feature's roadmap. It has rounds. A round is: the proposal's revision and digest; the counterpart's reply to exactly that; and, if the reply challenged, the Analyst's response.

**The counterpart's reply** is one of the four dispositions, with findings. A finding has a claim, evidence, a proposed resolution, and whether it is blocking; it is about the revision under review and no other, and the reply names the digest it reviewed. A reply naming another digest is refused: it is of something else. Read by plain meaning (D-13): `CHALLENGE` has at least one blocking finding; `ACCEPT` has none; `ACCEPT_WITH_RESERVATIONS` has findings, none blocking; `REQUEST_INFORMATION` has what is asked and no verdict. A reply that says two things is refused, at the cost of a call.

**The Analyst's response** to a challenge answers each blocking finding individually, by its identity: `accepted`, with the revision that changes for it, or `rebutted`, with why. It is one reply of the Analyst's: a revised roadmap (a new revision, a new digest) or the same revision restated, and a verdict on every blocking finding. A response that passes over a finding is refused, as a review that passes over an earlier finding is today. The Analyst may instead ask the Product Owner a question, by the existing route: a material product ambiguity is the Product Owner's, and the exchange waits on the answer.

**The next round** puts the revision now proposed to the counterpart, with its own earlier findings and the Analyst's response to each. The counterpart gives a verdict on each earlier blocking finding (`resolved` or `stands`) and may raise new ones. This is the shape the reviewers' "carried" findings already have.

**How it ends.**

- **Agreed**: the counterpart's disposition on revision R is `ACCEPT` or `ACCEPT_WITH_RESERVATIONS`, of R's digest, with every earlier blocking finding given `resolved`. The gate for R opens, and says: reviewed by a counterpart, agreed in N rounds, with these reservations.
- **Escalated**: the counterpart has replied in the last round the installation allows (four by default) and a blocking finding stands. Nothing is agreed and nothing says it is. The gate for the revision last proposed opens as an escalation: it shows each blocking finding that stands, with the counterpart's claim and the Analyst's rebuttal, and says in so many words that the two did not agree. The Product Owner decides, as at any roadmap gate: approve it as it is, which is recorded as their decision of a dispute, or send it back with a reason, which starts a new exchange on the Analyst's next proposal.
- **Not held**: the counterpart could not be had, and policy allows going on without (section 3).

An exchange that is open blocks the gate and nothing else: there is no other work in a feature before its roadmap is approved.

**What is never done.** No disposition is inferred from silence, a timeout, or a reply Relay refused. Reaching the cap is never agreement. A counterpart's `ACCEPT` is not evidence the roadmap is right, and the gate does not say it is: it says who reviewed it and what they said.

## 3. Policy

Per phase, one of `required`, `best_effort`, `disabled`, in the installation's settings. This slice has one phase, `roadmap`. **The default is `disabled`**, and disabled is exactly today's behaviour: no exchange, no call, the gate opens at once. Scenario 1 goes on holding.

- **`required`**. If no counterpart worker is alive, or its bounds have no pass on record, or its calls end without a usable reply the number of times that parks any call, the exchange stops as `unavailable` with a named owner: an item in the Product Owner's inbox, which says what could not be had and offers two things. `retry`, as for any parked call. Or go on without the counterpart this once, which is a decision of the Product Owner's, confirmed by the passphrase, recorded on the exchange and shown at the gate. A required review is never dropped silently.
- **`best_effort`**. The same failures end the exchange as `unavailable`, the gate opens, and it says the counterpart was wanted and could not be had.
- **`disabled`** is recorded on the gate as disabled: intended, and not the same thing as offline.

The specification's `substituted` (a separate Claude session standing in) is not built in this slice. The outcome an exchange records is one of `agreed`, `escalated`, `unavailable`, `waived`.

## 4. The Codex adapter

Verified on 2026-11-28 against `codex-cli 0.167.1`, one call on `gpt-6-luna`:

- `codex exec --json --output-schema <file> -s read-only --skip-git-repo-check --ephemeral --ignore-user-config --ignore-rules -m <model> -o <file> -` takes the prompt on standard input and runs headless.
- The stream is JSON lines: `thread.started` with a thread identity, `turn.started`, `item.completed` for each message, `turn.completed` with `usage` (`input_tokens`, `cached_input_tokens`, `cache_write_input_tokens`, `output_tokens`, `reasoning_output_tokens`).
- The last message is the reply in the form the schema asked for, and `-o` has it.
- Asked to create a file in its working directory under `-s read-only`, it reported the attempt denied, and no file was there afterwards.
- A line on standard error said the list of models could not be refreshed; the call succeeded.

Not in the stream, and so not known to Relay from a run: **which model answered, and what it cost.** The adapter records the model it asked for, said to be the one asked for and not one observed. The provider's charge is unknown for every Codex call. I do not have prices for Codex models from a source I can cite, and I will not put numbers in the price table from memory: Relay's estimate for a Codex call is "no estimate" until a dated table of them is added from a published list. The account already keeps all of that apart.

**The adapter** is its own module, sharing nothing with Claude's but the result type: a process in a group of its own, the prompt on standard input, the stream read as it comes, ended on a timeout, the outcome one of the same five. It starts in an empty directory made for the call.

**Its bounds.** The counterpart reads a proposal and writes a reply. It is given no repository, no mirror and no workspace: an empty directory and `-s read-only`. Before the role is allowed a call, a suite against the real CLI shows, by canaries that were attempted and denied, that it cannot write in its directory, cannot write outside it, and cannot read a file of the supervisor's it is pointed at by name. What the read-only sandbox does about the network I have not established and will before step 1 is submitted. A pass is recorded for the CLI version, as Claude's is, and D-10's statement of remote policy is required as for any call.

**The agent.** The canonical agents are installed for Codex as TOML with `developer_instructions`. The counterpart of the Analyst runs on `alf-user-story-writer`: the adapter reads that file, hands its instructions over at the head of the prompt, and records its hash with the call. Whether `codex exec` has a supported way to name an installed agent I have not established; if it has, the adapter uses it and says so.

## 5. Across machines

The counterpart is a worker: `relay worker start --role counterpart`. It needs PostgreSQL and Redis and nothing else of the installation: everything it reads of a proposal is in its briefing, and it never opens a mirror or a workspace. A profile says which provider a role's calls are made with (`claude` for the five there are; `codex` for the counterpart by default), with the model.

What this slice proves of "across machines" is that no file is shared: the acceptance test runs the counterpart's worker as a separate process while the installation's workspaces and mirrors are unreachable to it. It is not run on a second host.

## 6. What the Product Owner sees

- `relay status` and the board: the roadmap's work as owed to the counterpart, then to the Analyst, by round.
- `relay show <gate>`: the proposal, and the exchange: each round's disposition and findings, each response, how it ended.
- `relay costs`: counterpart calls under their role and model, with their charge unknown and no estimate.
- The session's `context`: an exchange in progress, and a gate that is an escalation.
- `docs/USAGE.md`: how to enable a counterpart, what it costs in calls, and what an escalation asks of you.

## 7. Steps

1. **The Codex adapter and its bounds.** The stream reader, the adapter, the suite. A stand-in CLI for `make check`; the suite and one call against the real CLI, opt-in.
2. **The exchange.** Records and rules: rounds bound to a digest, findings and responses by identity, agreed, escalated at the cap, the policy and `unavailable`; the gate deferred and what it then shows; the inbox item for a required counterpart that cannot be had.
3. **The work.** The counterpart's task and the Analyst's response as owed work, through workers and the control plane; the commands and the guide.
4. **The real exchange.** Opt-in: a Claude Analyst and a Codex counterpart on a problem with a questionable assumption in it, to a gate that shows what was said.

Each step is built test-first and reviewed in at most three rounds.

## What I know is thin

- **You are reviewing your own adapter**, and the quota these reviews run on is the one the counterpart's real calls will use. Real Codex calls in tests will be few, opt-in, and on the cheapest model.
- **One kind of proposal.** Story analysis, behaviour discovery and the reviews have no counterpart here.
- **Scenario 2 says "analysis" and this reviews the roadmap** (section 1).
- **No cost for a Codex call, charged or estimated**, until there is a table from a published source.
- **The model that answered is the one asked for**, unobserved.
- **No substitution, no specialist review, no escalation of reasoning** on a persistent disagreement: the cap goes to the Product Owner.
- **The cap counts the counterpart's replies.** A reply Relay refused is a call and not a round.
- **A counterpart's finding is not checked for truth by anything.** Its evidence is text.
- **"Across machines" is one host with nothing shared on disk.**

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for the slice 4 design), saying for each finding which step it belongs to.
