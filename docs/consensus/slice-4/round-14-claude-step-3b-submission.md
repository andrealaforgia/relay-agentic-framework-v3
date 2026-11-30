# Slice 4, step 3b: what the Product Owner can do about a review (submission)

Provenance: written by Claude (Opus 5.5) on 2026-11-30 for review by Astra (gpt-6.2-astra via Codex). Round one of at most three for this part (D-8).

Step 3a made the review's work done by workers, and closed after three rounds with 29 findings fixed, not accepted. This part, 3b, is what a person can see and do about a review (D-17). Its contract is `round-4-claude-build-contract.md` (S4-3.6, the step list), with design v3's S4-2.5 and S4-2.6, and the two things 3a carried here.

Code at commit `4b805a0` on `main`. `make check` passed on it, run with every compiled file cleared first: 1649 tests, 6 skipped (the ones that make paid calls).

## What is built

**The counterpart's reasoning effort** (carried from 3a). An exchange fixes an effort from its policy when it starts (migration `0032`), beside its provider and model. The policy's `effort` is one of the Codex CLI's (`minimal` to `xhigh`) and defaults to `xhigh`, for the specification's "highest configured reasoning profile". The counterpart's call is made with it; the adapter adds `-c model_reasoning_effort="..."`.

A pass is a pass of it:

- the effort is named apart in the runtime, as the model is, so the launch's own digest is one shape;
- the suite takes an effort and runs at it;
- eligibility counts only a pass at the exchange's effort;
- the worker works out its call's runtime with the call's effort.

The suite's version is now `6`, since the launch changed, so earlier passes count for nothing.

**A parked counterpart call** (carried from 3a). A `retry` of a counterpart's call whose review has no slot free besides the one the uncertain call holds is answered stale, saying to extend first. The park and its item are left as they were.

A call the Product Owner sets aside moves the review on. The control plane's pass finds a counterpart's work parked with no open item, and treats the review as one the counterpart could not be had for:

- under `required` it waits, as an item of its own;
- under `best_effort` its gate opens.

**The item "a counterpart is needed"** (S4-2.5). A review waiting (required, no counterpart to be had) is an item of the inbox, of the kind `counterpart_needed`. It shows:

- the review's provider, model and effort;
- its rounds issued and the cap, and its calls used and allowed;
- the findings outstanding;
- why no counterpart can be had (the reason the control plane's pass gave, naming each worker that said why);
- when the allowance is used, how to allow more.

Its basis is a digest of all that.

It offers two things:

- **`retry`** wants the counterpart's work again and buys nothing by itself. With the allowance used it is answered stale, saying to extend first. With the proposal waiting for its author it is stale too. Otherwise the review is open again: the last round is owed again if the proposal is still exactly what that round was of, with new work named on it; if not, the proposal as it stands is presented, which issues a round if the cap allows.
- **`waive`** goes on without a counterpart. The gate opens as it stands, as not agreed if anything was ever said, or as not reviewed, and says the Product Owner waived the review.

Each is held to the item as shown and answered once however often the request is sent, with its receipt and an event. Both end the review's work that is no longer asked for.

**`relay extend FEATURE CALLS`** (S4-3.6) is a deciding command on a feature, like `pause`:

- it needs the passphrase;
- it has a receipt and a request identity under which it changes the allowance once;
- it can be prepared and confirmed;
- it is held to the allowance as it was shown.

It adds between 1 and 50 calls to the feature's review under way, open or waiting, and launches and retries nothing, which it says on the terminal before the passphrase is asked for. The contract named it `relay counterpart extend`. I made it a deciding verb so that it has everything the deciding commands have, and the guide says `relay extend`.

**`relay counterpart show | set`.**

- `show` is for anyone. It gives the policy that reviews starting from now will have, with defaults applied, and each review under way: rounds, calls, provider and model. It says when no calls are allowed.
- `set` is the Product Owner's, with the passphrase and a receipt. It takes `--policy`, `--provider`, `--model`, `--effort`, `--calls`, `--rounds` and `--patience`. It merges into what is set, and says, before the passphrase is asked for, that reviews under way keep theirs.

**`relay doctor --boundary --counterpart --calls N`** (S4-3.6's last paragraph) tries the counterpart's bounds on this host, through the durable record the doctor already keeps for Claude's boundary runs: a request on record before anything is launched, an attempt per role, and a retry for an uncertain one. A request sent again launches nothing. It:

- refuses to make any call without `--calls` of at least the suite's one;
- needs the review's model and this host's own statement of policy;
- runs at the review's model and effort;
- says before launching how many calls it makes of the allowed, and that Relay knows no price for them.

**`relay doctor`**, where a review is set, also reports:

- whether a counterpart worker is running, and that a required review waits without one;
- whether calls are allowed;
- the model and effort asked for;
- this host's own statement and a fresh pass of the counterpart's bounds here, each said to matter only if this host is to serve.

**What the board and a session show.** `relay watch`, and the context a `relay session` carries, have each review under way: its state, policy, provider and model, effort, round count, calls, findings outstanding, and whose turn it is (the counterpart's, the Analyst's, or the Product Owner's when it waits). The gate already showed the review beside the material (step 2). The session already had every inbox item, which now includes this one. `relay costs` already accounted by provider, with a Codex call's cost unknown (step 1).

**The guide.** `docs/USAGE.md` has a section, "A second opinion on the roadmap": what the counterpart is and what it is shown, the three outcomes, turning it on, a counterpart host's three commands, and what to do when a required review waits. It also has a row in "When something stops", the cost section on calls without a price, and the reservation on providers.

## Tests

In `tests/integration/test_counterpart_work.py`:

- the effort, in the exchange, in the call, in the launch, and in eligibility;
- the refused retry with the park intact;
- the set-aside under `required`;
- the item and its evidence;
- `waive`, with its receipt and its replay;
- `retry` reviving the same round;
- the allowance used, then a refused retry, an extension that authorises nothing, an extension held to the allowance shown, and a retry;
- the policy set only with the passphrase and once per request;
- the board and the session.

In `tests/integration/test_exchange_commands.py`, through the command line:

- `counterpart set` and `show`, and `doctor`'s findings;
- `extend`, which says it launches nothing;
- `waive` of the item, and the gate saying it was waived;
- `doctor --boundary --counterpart`, refused without `--calls`, then one run of the Codex stand-in at the review's effort recorded as this host's pass, and its request sent again launching nothing.

The guide's own test now knows `relay counterpart`.

Deliberate breakage: sixteen breakages of what this part adds. Fourteen were caught at first. One survived and showed a test missing: nothing held a decision on a waiting review to the review as it was shown. That test is now there and catches it. One was aimed at a line the formatter had rewrapped; aimed again, it was caught.

## What I know is thin

- **`retry` revives a round only if the proposal is exactly what it was of.** Otherwise a new round, if the cap allows. A round abandoned because the counterpart could not be had counts against the cap (S4-3.3), so a review at its cap that is retried issues nothing and is answered stale.
- **`extend` is `relay extend`, not `relay counterpart extend`.** The same command under another name.
- **`waive` gives no reason.** The gate says the Product Owner waived the review; it does not say why.
- **The set-aside is seen by the control plane's next pass**, not in the transaction that sets it aside.
- **`relay counterpart set` has no `--json`** and checks only that what it is told is of the right kind. A model that is not one the provider knows is found out by the first call or the suite.
- **The doctor's counterpart findings are this host's.** Another host's worker, statement and pass are seen only through the control plane's decisions and the board.
- **The real exchange is step 4**, opt-in, with the provider.

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for slice 4 step 3b as built), saying for each finding whether a real entry point can reach it.
