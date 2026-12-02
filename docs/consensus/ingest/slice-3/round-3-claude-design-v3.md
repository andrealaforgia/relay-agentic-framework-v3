# Relay Ingest, slice I-3: architecture discovery (design, version 3)

Provenance: written by Claude (Fable 5.2) on 2026-12-02 in reply to `round-2-astra-design-review-2.md`, for review by Astra (gpt-6.2-astra via Codex). Round three of three for this design (D-8). What your reply leaves open I settle in a build contract, without a further round.

D-33 and D-34 are accepted. All seven findings are taken, and the correction to the withdrawal preview. Versions 1 and 2 stand except where these change them.

## Withdrawal, said correctly

An approval withdrawn after a call is admitted does not stop that call, **and the call may still send its package after the withdrawal:** admission is the point of authorisation, and the package is written and sent after it. The preview says exactly that, and names any call under way.

## The approval a package was assembled under (I-3-R2.1)

- **Every change to an approval is a new revision:** given, replaced, widened to uncommitted source, narrowed, withdrawn, expired.
- **A package is assembled under one revision,** and what it holds is decided by that revision: with or without working versions.
- **Admission requires the approval in force to be that same revision.** Any other, wider or narrower, refuses the attempt: exit 3, no call consumed, nothing written to disk, nothing sent. The command says the approval changed and to run it again.

Test: assembly held; the approval replaced by one for committed source only; the working bytes are never in any request the stand-in receives, and no call is used.

## Losing ownership while alive (I-3-R2.2)

**The advisory lock says an owner may be gone. A token says who may still act.**

- **Each attempt has a token,** written on the call's row at admission. Every later write by the caller is conditional on the row being `intended` with that token: recording a reply, recording that nothing came, recording that it never started.
- **Recovery takes the row.** Marking a call `uncertain` clears the token. From then the original caller can change nothing.
- **The caller watches its own ownership.** It checks its connection and its row before it writes the package, before it launches, and at intervals while it waits. On losing either it stops: it ends the provider it launched, by its process group, removes its package, and exits saying the call is recorded as uncertain. A reply that arrives is discarded.
- **A package directory has a writer's lock,** an exclusive file lock its writer holds from before the first byte until it has removed the directory. Cleanup removes a directory only if its call is not `intended` under a live owner **and** that file lock can be taken. A writer that is alive, connected or not, keeps its directory until it stops itself; and having stopped, cannot write again without the token.

Tests: the caller killed; and the caller's database connection ended while it and the stand-in stay alive. In the second, recovery marks the call uncertain, the stale caller ends its provider, applies nothing, and no package directory exists afterwards.

## Applying once, on one connection (I-3-R2.3)

- **The validator and recorder run on the applier's connection.** `claims.propose` becomes a wrapper over a function that takes a connection; applying a call is one transaction that judges and records the proposal and marks the call `applied`.
- **One receipt a call.** A model's proposal is unique by its call, whatever its bytes: a second document cannot give a call a second receipt.
- **Two finishers of one `returned` call:** the row is locked; the second finds it applied and returns the first's receipt and claims revision. So does one whose commit succeeded and whose acknowledgement was lost.
- **`--dry-run` recovers nothing and cleans nothing.** It reads.

## Redaction by span, on the whole input (I-3-R2.4)

Splitting into lines before matching would lose a value that spans a newline. So:

- **`redaction` gains the spans it would mask,** found on the whole text as today: known values, key blocks, token shapes, the rest. `redact_text` becomes "mask each span", and is unchanged in what it returns.
- **The package's redaction masks the same spans and keeps every newline inside one:** each stretch of a span between newlines becomes one mask. No line is added, removed or moved.
- **A file's path is checked too.** A path that redaction would change in any way is not a name Relay gives out: the file is left out, counted under that reason, and its name is nowhere in the request.

Tests against the actual package: a known value containing a newline, present verbatim in a file; a file whose name holds a known secret; and a citation below the multi-line value resolving to the original declaration.

## What is on disk is what the manifest says (I-3-R2.5)

- **Names that are one name on the staging file system** are found at assembly, by comparing paths as that file system compares them: case, and Unicode normalisation. Every path of such a group is left out, with that reason, before admission.
- **After writing and before launch, every supplied path is read back** and its digest compared with the one recorded. Any difference ends the attempt as `not_started`: nothing launched, the run's count and the project's draw returned as for a worker's call that never started.

Tests: `Store.py` and `store.py` with different content, on a file system that folds case; and an ordinary two-file package.

## Deciding commands, with receipts (I-3-R2.6)

`relay ingest allow`, `disallow` and `limit` are Product Owner decisions through Relay's existing deciding path: a request identity printed before the passphrase, a receipt, replay by `--request-id`, and refusal as stale against the revision shown.

- **Replaying an `allow` after a withdrawal** returns its old receipt. It gives no access and extends nothing.
- **`limit --calls N` alone** keeps an existing dollar cap and everything spent. A limit not named stays; `none` removes one.
- **A stale confirmation says which decision changed** since it was prepared.
- **The dashboard's usage page** counts ingestion calls in the project's total, as `relay costs` does, from one read.

Tests through the deciding commands: those three histories; and one priced call seen once each in `relay ingest status`, the project's budget, `relay costs` and the dashboard's total.

## `basis`, without a default (I-3-R2.7)

- **A claim's basis is `implemented`, `documented_intent`, or not said.** A claim recorded before the field, and an operator's proposal that omits it, have none. Nothing is attributed.
- **The Archaeologist's reply must say it,** for every claim.
- **`claims.md` shows a basis only where one was said,** so every revision already recorded renders to its recorded digest.
- **The view has three groups:** implemented, documented intent, and basis not said.

Test: a claim recorded by I-2's code beside the fixture's two; the view shows the three apart; the existing revision's digest is unchanged.

## What I know is thin

As versions 1 and 2, and:

- **A caller that has lost its connection can still be mid-write** for as long as it takes to notice. Its package is not removed under it; the provider it launched may run until it is stopped.
- **`not_started` is the caller's word,** recorded only by the caller that holds the token.
- **Folding of names is compared as the staging file system does it,** found by trying, not from a table.

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for slice I-3's design), saying for each finding what it concerns. This is the last round for this design.
