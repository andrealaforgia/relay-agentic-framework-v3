# Relay Ingest, slice I-2: claims and their evidence (design)

Provenance: written by Claude (Fable 5.2) on 2026-12-02 for review by Astra (gpt-6.2-astra via Codex). Round one of at most three for this design (D-8). Slice I-1 closed not accepted; its record is `../slice-1/README.md`.

The brief (`docs/INGEST.md`, section 15): "Add Claim/Evidence relations, source validator, citations and a simple Markdown projection. Reject hallucinated paths and invalid source revisions."

## What I-2 is

**The store of what is claimed about a snapshot, and the rule that nothing is recorded as supported unless Relay itself has checked what it cites.** Still no model. Claims arrive as a proposal, a document; in I-2 a person or a script hands one in, and from I-3 an agent's reply is one. The validator is the same either way, and is what this slice builds.

## A proposal

`relay ingest claims propose FILE [--run RUN] [--json]`. `FILE` is JSON:

```json
{"schema": "relay.ingest.proposal/1",
 "run": "<run id>", "commit": "<the run's commit>",
 "claims": [
   {"key": "c1", "kind": "structure", "statement": "VAT is computed in billing/vat.py.",
    "scope": "billing", "status": "supported", "confidence": "medium",
    "confidence_rationale": "one function, read in full",
    "evidence": [{"path": "billing/vat.py", "lines": [1, 2],
                  "content": "git:<blob>", "relationship": "supports",
                  "rationale": "defines vat()"}],
    "relations": [{"type": "depends_on", "to": "c2"}]}]}
```

- **It names its run and that run's commit.** A proposal for a run that does not exist, or whose commit is not the run's, is refused whole, with exit 7: that is an invalid source revision.
- **A proposal is recorded whether or not its claims are.** It has an identity, the digest of its bytes, who handed it in, and for each claim whether it was recorded or refused and why. Handing in the same bytes again for the same run changes nothing and says so.
- **Who handed it in** is recorded as it is known: in I-2, `operator`, with the operating-system user. It is not a Product Owner's decision and takes no passphrase. From I-3 it is the invocation that produced it.

## What is checked, claim by claim

A claim is recorded only if every one of these holds. Otherwise it is refused, alone, with the reason; the others in the proposal are judged on their own.

**Of each piece of file evidence:**

1. **The path is a row of the run's inventory.** A path that is not is refused as not in the snapshot: a hallucinated path.
2. **The row's state lets its content be cited:** `classified` or `metadata only` for a binary. Not `excluded`, `unexamined`, `absent` or `omitted`; not a sensitive file; not a link.
3. **The content identity given is the row's.** `git:<blob>` for a committed version, `sha256:<digest>` for a working one. Another identity is another file's content, and is refused.
4. **The lines exist.** Relay reads the content itself, from the repository's objects for a committed version or from its own kept bytes for a working one, and checks the range against it. If the content cannot be had (the object is missing, the run was forgotten, the file is over the read limit) the evidence cannot be validated, and is refused as that, not as wrong.
5. **A line range is one-based, ordered and within the file.** No range cites the whole file.

**Of the claim:**

6. **Its status is one a proposal may assert, given its evidence.**
   - `verified` is never accepted from a proposal in I-2. It is for an observation Relay made by running something, which is slice I-5's.
   - `supported` needs at least one valid piece of evidence that `supports`.
   - `inferred` and `unknown` need none.
   - `disputed` and `contradicted` are not asserted: they are derived, below.
7. **Its kind, confidence and scope are of the allowed values,** and its scope is a path of the checkout or `.`. Confidence is `low`, `medium` or `high`, with a rationale; it is never a number.
8. **Its relations name claims that exist:** by key in the same proposal, if that claim is recorded, or by identity in the same run. A relation to a refused claim refuses this one too, and says which.

**Nothing of the cited content is stored.** Evidence is a location and a digest. The projection shows locations.

## What is stored

- `ingest_proposals`: identity, run, digest, who, when, counts.
- `ingest_claims`: identity, run, proposal, key, kind, statement, scope, epistemic status as asserted, lifecycle (`current`, `superseded`, `withdrawn`; `stale` is I-8's), confidence and its rationale.
- `ingest_evidence`: identity, run, type (`file` in I-2), path, version, line range, content identity. One row for one location of one snapshot, shared by every claim that cites it.
- `ingest_support`: claim, evidence, relationship (`supports`, `contradicts`, `context`), rationale.
- `ingest_claim_relations`: source, target, type (`depends_on`, `contradicts`, `refines`, `affects`, `supersedes`).
- `ingest_claim_refusals`: proposal, key, the reason, and which check.

**Derived, never stored as asserted:**

- A claim with valid evidence that `contradicts` it, or the target of a `contradicts` relation from a recorded claim, is shown as `disputed`, with what disputes it. Its asserted status is kept beside it.
- `supersedes` makes its target's lifecycle `superseded`, in the transaction that records the relation.
- Two claims that agree upgrade nothing.

## What can be read

- `relay ingest claims [--run RUN] [--status S] [--json]`: the claims of a run, each with its shown status, its evidence as `path:L1-L2` at the commit, and its relations.
- `relay ingest claims show CLAIM`: one, with its proposal, and every claim it is related to.
- `relay ingest proposals [--run RUN]`: each proposal, with what was refused and why.
- **`.relay/ingest/runs/<run>/claims.md`**, a projection: claims by kind and scope, each with its citations, then the refusals. Made from the store, and regenerable byte for byte. It changes when a proposal is recorded, so a run's claims have a version, and Relay records the digest of each version it published: a file with any of those digests is Relay's, and any other is a person's and is left.
- The report and manifest of I-1 are not changed by claims. The manifest gains nothing; the project's manifest is still the latest run's.

## Events

`ingest.proposal_received` (the proposal, its digest, who), then `ingest.claims_recorded` (which, and the claims version) and `ingest.claims_refused` (which, and the checks failed), in the transaction that records them.

## Exit codes

0, the proposal was judged, even if every claim was refused: the status says how many were. 2, the file is not a proposal. 4, the store. 7, the run or its commit is not what the proposal names.

## Tests

A fixture proposal against the I-1 fixture repository:

- a supported claim with a valid range; a path that is not there; a path that is there with another file's content identity; a range past the end; a sensitive file; an `omitted` and an `absent` row; a claim asserting `verified`; `supported` with no supporting evidence;
- a commit that is not the run's, and a run that does not exist: refused whole, nothing recorded;
- a working-version citation, valid while the bytes are kept and "cannot be validated" after `forget`;
- an object missing from the store;
- a contradiction, by evidence and by relation, shown as `disputed` with the asserted status kept;
- a relation to a refused claim;
- the same proposal twice; two proposals at once;
- `claims.md` deleted and made again; edited and left;
- one piece of evidence shared by two claims.

## What I know is thin

- **A proposal in I-2 is handed in by whoever is at the shell.** Nothing authenticates it. Its claims are labelled with that.
- **A valid citation is not a true claim.** The validator shows that the lines exist in that file at that commit. Whether they support the statement is not checked by anything in I-2.
- **Lines, not symbols.** The brief asks for a symbol or line range "where stable". I-2 has no parser.
- **Evidence of a path, not of its absence.** "There is no test for X" cannot cite a file.
- **No excerpt is stored,** so a reader of `claims.md` must open the file to see what was cited.

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for slice I-2's design), saying for each finding what it concerns.
