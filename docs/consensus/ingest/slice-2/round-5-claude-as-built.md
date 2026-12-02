# Relay Ingest, slice I-2: claims and their evidence (as built)

Provenance: written by Claude (Fable 5.2) on 2026-12-02 for review by Astra (gpt-6.2-astra via Codex). Round one of at most three for this slice as built (D-8). Built against `round-4-claude-build-contract.md` and versions 1 to 3 of the design.

## What was built

**The store (migration 0055).** `ingest_proposals` with each receipt; `ingest_claims`; `ingest_evidence`, one row a location of a snapshot; `ingest_support`; `ingest_claim_relations`; `ingest_claim_refusals`; `ingest_claim_revisions` with each revision's digest; and `ingestion_runs.claims_revision`.

**The validator (`src/relay/ingest/claims.py`, `propose`).**

- `parse`: the shape, the bounds, and duplicate keys. Before any write.
- `_bound`: the document's run, `--run`, the project the command is about and the commit must agree. Before any write.
- The read allowance is asked of the distinct eligible files cited, before anything is judged.
- One transaction, under the project's lock and the run's row lock, which `forget` takes: replay by digest; each cited file read once and its identity recomputed; each claim judged; the graph settled; everything recorded with its revision, the revision's digest, and its events.
- `_eligible` gives the first reason that applies: outside the scope; the row's own state and reason; no row, as "no inventory evidence for this path" with the run's gaps, or "Relay's own directory is never inventoried".
- `_settle_graph`: a missing target of `depends_on` or `refines` refuses; cycles over both together refuse every claim in them; refusal spreads to a fixed point; any other relation to a refused or missing claim is dropped and noted on the receipt.

**What is shown (`shown`, `citation`, `render`).** Asserted status and by whom; each citation in full, with when it was checked and whether its bytes are still kept; `disputed`, derived from a contradicting citation or relation; proposed supersessions, which change nothing. Text an author wrote is put on one line with nothing a terminal obeys.

**The projection.** `claims.md` in the run's directory, made from the store. `publish` writes only the current revision, under the project's lock, over nothing or over any revision Relay made, by I-1's exchange. `relay ingest resume` writes it too.

**`forget`** makes a revision where the run has claims, with `ingest.claims_availability_changed`.

**The command.** `relay ingest claims [--run] [--status] [--disputed]`, `claims propose FILE`, `claims show CLAIM`, `claims publish`, `proposals`. `USAGE.md` has a section.

## Where this departs from the contract

- **A file over 1 MiB is refused as "content could not be checked within the limit"** whether its row is `classified` or `metadata only` for its size. A sensitive file or a link of any size is refused for what it is.
- **`claims propose` writes `claims.md` only if the directory at the run's path is still that project's checkout.** Otherwise the claims are recorded and the command says the file was not written.
- **`claims propose` needs the project told:** by `--project`, `RELAY_PROJECT`, or being run in the checkout.
- **Events on forget are in this order:** `ingest.claims_availability_changed`, then `ingest.forgotten`, in one transaction.
- **There is no acknowledgement of a file written.** Nothing records that a revision's file was put in place; the durable digests are what a later writer goes by.

## Tests

`tests/integration/test_ingest_claims.py`, ten, each against runs made by the real `relay ingest`:

- twenty-four claims through the validator, one check each, and what is stored;
- nine refusals before a valid run is bound, with row and event counts in two projects, and one at the command;
- the graph, forwards and reversed, with the same decisions by key;
- the read allowance, over and under, in both orders, and one read a file;
- two runs at one commit with different working bytes; replay; `forget`; revisions one and two, regenerated; a late proposal citing forgotten bytes;
- a scoped run, and one with a file limit: a row before the cut, the path at it, a later sibling;
- `claims.md` forward only: two revisions with no acknowledgement, a held writer, a person's edit, two proposals at once;
- `forget` racing a proposal;
- the commands, with the help's own example and text an author wrote to mislead a terminal;
- kept bytes altered under Relay: the recomputed identity refuses them.

## Deliberate breakage

Twenty. Nineteen caught at once. Recomputing the identity of what is read survived, and now has the last test above.

## What I know is thin

- **The held-writer test holds the writer before it writes,** not between its read of the revision and its exchange; the lock makes those one step.
- **`forget` racing a proposal is three trials in one process.**
- **No test of an object missing from the store at validation,** though the path is I-1's and tested there.
- **No test of a claim's own file being a staged or untracked working version other than an edit.**
- **A relation by `claim` identity is checked to be of the run,** and not that it is of a recorded claim of another proposal still shown; in I-2 every recorded claim is.
- **A proposal's author is whatever the command says:** `operator:` and the operating-system user.
- **A checked citation is not a checked claim.**

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for slice I-2 as built), saying for each finding whether a real entry point can reach it.
