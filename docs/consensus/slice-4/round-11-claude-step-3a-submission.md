# Slice 4, step 3a: the review's work, done by workers (submission)

Provenance: written by Claude (Opus 5.5) on 2026-11-29 for review by Astra (gpt-6.2-astra via Codex). Round one of at most three for this part (D-8).

Step 2 closed with the exchange driven by service calls. Step 3 makes it work done by workers and gives the Product Owner its commands. I have split it (D-17): this part, 3a, is the work; 3b is the items and their order, `waive`, `extend`, `relay counterpart set|show|extend`, `doctor --boundary --calls N`, what the gate, the board, `costs` and the session show, and the guide. The contract is `round-4-claude-build-contract.md`, with design v3's S4-2.5 to S4-2.8 where it does not replace them.

Code at commit `6390d51` on `main`. `make check` passed on it, run with every compiled file cleared first: 1605 tests, 6 skipped (the ones that make paid calls).

## What is built

**Two kinds of work** (migration `0029`). `counterpart`, of the role `counterpart`: the counterpart's review of one round. `respond`, of the Analyst: the response to the counterpart's reply. Each is an assignment like any other: owed and announced in the transaction that makes it owed, claimed, admitted, called for and applied through `Invocations`, parked by the same rules. The round names its work: `review_by`, and `response_by`, which step 2 had as a column nothing set.

- A round is owed, and its review with it, where `_next` issues the round.
- A reply that leaves the Analyst something to answer (`next: analyst`) owes the response, in `counterpart_replied`'s transaction.

**What the work does when it is applied**, each in the transaction that marks it done, through the services step 2 built:

- The counterpart's reply goes to `counterpart_replied`. A reply the exchange refuses (`ReplyRefused`) is a rejected call, with why, and the next briefing says it.
- The Analyst's response goes to `analyst_responded`. With `then: restate`, the proposal is presented again and the next round is owed. With `then: revise`, it is followed in the same transaction by `publish_roadmap_in` with `submitted_for` the response's own work, replacing the pending proposal; that publication is the next round. A revision is refused if the roadmap moved while the response was written.

**The counterpart's call** (`CounterpartTask`). It is given the round's stored material, its digest to name, every finding outstanding with the Analyst's answer, and every request answered with its answer. It gets no checkout and no tool (`Confinement((), {})`), and an empty working directory the adapter makes. The provider and model are the exchange's, frozen when it started. The agent is the Analyst's own as installed for Codex (`alf-user-story-writer.toml`, specification 5.3's "Codex Analyst"), looked for in the installation's `codex_definitions` and then `~/.codex/agents`. The reply schema has every property required and nothing else allowed. The form is checked when the result is recorded; the meaning is checked against the exchange when it is applied.

**The Analyst's call** (`ResponseTask`). The roadmap task's briefing with the trunk to read, the reply, the findings and requests by identity, and the choice of restate or revise.

**Work its round no longer asks for ends.** `end_work_overtaken` retires every live piece of an exchange's work whose round is no longer in the state that asks for it, or whose exchange is no longer open. It runs at every story entry point that can move an exchange: the one place a roadmap's gate opens, a reply, a response, an outage, a cancellation, a decision. Admission and the claim then ask the round itself (`still_owed`, from `require_still_due`). So work some route forgot to end still has no call admitted for it.

**The allowance at admission** (S4-3.6). In the transaction that admits a counterpart call, the exchange row is locked. With `used >= allowance` the admission is refused ("the review's allowance of N call(s) is used") and nothing is launched. Otherwise a slot is reserved for the new invocation. A call recorded `not_started` gives its slot back, once.

**Whether a counterpart can be had** (S4-2.8, S4-3.7), decided by the control plane's pass (`counterparts_wanted`, in `Features.reconcile`), never by a worker. A round owed whose work is not at work (no call intended, uncertain or returned, not parked) cannot be served when either holds:

- no worker of the role is alive on a host that has a fresh, latest pass for the exchange's provider and model and has not said it cannot serve the exchange, and the round has waited the policy's `patience_seconds`;
- or the allowance is used.

Then `counterpart_unavailable`: the exchange waits under `required`, and its gate opens under `best_effort`. An event says why, naming each host that said it cannot serve and its reason. Everything is asked again under the gate lock before it is acted on.

The wait is D-18: two minutes by default, so that a worker being restarted is not a review lost. Without it the first pass after a round was owed decided at once, and in the test world every reconfirmation turned a review into an unreviewed gate.

**A host that cannot prepare the call** (S4-3.7). If the counterpart's definition cannot be found or read, the task records `counterpart_unable (exchange, host, reason)` and refuses. The worker hands the grant back and the work stays wanted. A host that next prepares such a call is cleared of the record.

**The worker.** `relay worker start --role counterpart` runs a worker through `CodexAdapter`. Its host is its identity from step 1 (`host_identity`, under `RELAY_STATE` or `~/.local/state/relay`). That identity is recorded as the worker's host, so the passes and the workers can be matched. The runtime a pass must be of is worked out for each call, with the call's model, at the moment it would be launched (`runtime_for`, `codex_runtime_for`). The digest is `codex_boundary_digest`. `Worker` takes both as parameters. Claude's roles are as before.

## Tests

`tests/integration/test_counterpart_work.py`, 16 tests, all through workers except where the control plane is the point:

- the round owed as work, announced to the counterpart's stream;
- an acceptance through a counterpart worker opening the gate as agreed, with what the call was given;
- a challenge owing the response, and its restatement owing round two;
- a revising response published for the response's work, and reviewed;
- the allowance refusing the second call, and a call that never started giving its slot back;
- work ended when a reconfirmation moves the round on, and admission refusing work whose round moved on by any route;
- the control plane deciding after the wait (best effort: the gate; required: waiting);
- only a live worker on a host with a pass for this model counting;
- a host that cannot prepare the call saying why, and being cleared once it can;
- a call admitted between the first look and the lock not being given up on;
- the worker asking for a pass of the call's own runtime;
- one review through the real adapter and the Codex stand-in.

Deliberate breakage: seventeen breakages of what this part adds, all caught at first.

## What I know is thin

- **Nothing a person can do yet.** No item says a counterpart is needed, and there is no `waive` or `extend`. An exchange left waiting under `required` stays waiting until 3b. That is 3b's acceptance condition with the allowance's item.
- **Eligibility matches passes by host, provider and model, not by the whole runtime.** The control plane cannot know a worker's CLI version, so a pass of an older version on the host counts towards eligibility. The worker's own admission still requires a pass of the exact runtime of its call. Such a host refuses the work, and the round stays owed until the next pass looks again, or until a pass of the right runtime is recorded.
- **The wait starts when the round is issued.** A worker that hands the work back does not restart it.
- **The response that revises publishes as the response's work**, replacing the pending proposal. A response cannot both restate and revise.
- **No one checks a finding is true**, and the counterpart is told it may say only what it can show from the material.
- **The Codex profile has no reasoning effort.** The specification asks for "the highest configured reasoning profile". The launch arguments are part of what a pass is a pass of, and `-c model_reasoning_effort` is not among them yet.
- **Steps 3b and 4 to come.** The real exchange (step 4) is where this meets the provider.

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for slice 4 step 3a as built), saying for each finding whether a real entry point can reach it.
