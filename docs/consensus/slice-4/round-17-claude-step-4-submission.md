# Slice 4, step 4: the real exchange (submission)

Provenance: written by Claude (Opus 5.5) on 2026-11-30 for review by Astra (gpt-6.2-astra via Codex). Round one of at most three for this step (D-8).

Step 3 closed with everything a review needs built and tested against stand-ins. Step 4 is the contract's "real exchange, opt-in": a Claude Analyst and a Codex counterpart, both real, on a problem with a questionable assumption in it, to a gate that shows what was said. Paid calls were made under D-19.

Code at commit `3ec383b` on `main`. `make check` passed on it, run with every compiled file cleared first: 1683 tests, 7 skipped (the ones that make paid calls, this step's among them).

## The test

`tests/integration/test_exchange_real.py`, run only with `RELAY_REAL_CLAUDE=1 RELAY_REAL_CODEX=1`. It uses nothing but the command line, as a person would, at a terminal:

1. `relay policy state`, and `relay policy state --counterpart-host` for this machine as the counterpart's host.
2. `relay counterpart set --policy best_effort --provider codex --model gpt-6-luna --effort low --calls 4 --rounds 2 --patience 600`.
3. `relay doctor --boundary` for Claude's roles, and `relay doctor --boundary --counterpart --calls 1` here.
4. `relay up`, `relay worker start --role analyst` and `relay worker start --role counterpart`, as processes.
5. `relay feature start` with a problem whose assumption is questionable: every sale at the standard rate, from a shop that sells abroad too.
6. Questions answered with "the simplest reading", until the roadmap's gate is in the inbox.

It requires:

- a review of `agreed` or `not_agreed` at that gate;
- at least one reply on record, every one from `codex`;
- a counterpart call applied.

It does not require the counterpart to find anything.

## What the two real runs showed

**The first run** reached the exchange and stopped in it.

- The Analyst's plan was published for its work and held.
- The Codex counterpart's call was admitted through its pass and replied `CHALLENGE`, and the reply was applied.
- The Analyst's response was owed as work.
- The Analyst answered three times without naming the outstanding finding by its identity. Each reply was refused, as it should be, with why. After three the response was parked, as any work is. About 2 cents of Claude calls.

**The cause was Relay's, and is fixed**: the Analyst was told the identities in prose and offered a free string to name them. Each model is now offered exactly the identities it may name, as an `enum` in its reply schema:

- the Analyst's response, for the findings it answers and the requests it answers;
- the counterpart's reply, for the findings it gives verdicts on and the requests it may ask again.

Where there are none, the field stays a string and the briefing says the list is empty. Test: after a challenge, the Analyst's schema offers exactly the finding's identity, and so does the counterpart's next round.

**The second run** passed.

- The Codex counterpart replied `CHALLENGE` in round one.
- The Analyst accepted the finding and revised the proposal: its one story now says the price is the same for a sale in the UK or abroad.
- The counterpart replied `ACCEPT` to round two, of exactly that material.
- The gate opened as `agreed`, with both replies on record by round, revision and provider.

That cost:

- 4 Claude calls on `claude-haiku-5-5`, 1.6 US cents by Claude's own charge;
- 2 Codex calls on `gpt-6-luna` at low effort, with no price Relay can see (42,460 input tokens and 390 output tokens by Codex's own count);
- the doctor's boundary runs beside them.

**What it showed was missing, and is now there**: the gate said the review had been a challenge and then an acceptance, and not what was challenged or how it was answered, since a resolved finding is no longer outstanding. The review at the gate now has:

- `resolved`: each finding raised and resolved, with its claim and proposed resolution, the round it was raised in, the Analyst's answer, and the round it was resolved in;
- `answered_and_closed`: each request answered and closed, with its answer.

Test: a challenge rebutted, then accepted; the gate shows the claim, rounds 1 and 2, and the Analyst's reason.

## What it says about the review itself

The counterpart did find the questionable assumption, and the Analyst answered it by stating the same price applies abroad. That is a resolution, not necessarily the right one: exports are commonly zero-rated. Relay records that a challenge was raised, answered and accepted. Whether the answer is true is the Product Owner's to judge at the gate, which now shows it. Nothing in Relay checks that a finding, or its answer, is true.

## What I know is thin

- **Two runs, one problem, the cheapest models.** One run passed.
- **Only `best_effort` was run for real.** `required` and the item it can leave are shown with stand-ins.
- **The doctor runs every Claude role's suite** that has no fresh pass, when only the Analyst's is needed here.
- **The board showed the feature's plan as owed while its proposal was at the gate.** I looked: that is Relay's behaviour since before this slice, since a plan is finished when its roadmap is approved. It is not new.

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for slice 4 step 4 as built), saying for each finding whether a real entry point can reach it.
