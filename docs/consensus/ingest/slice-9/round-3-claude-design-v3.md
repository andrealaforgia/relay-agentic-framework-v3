# Relay Ingest, slice I-9: dashboard and explain (design, version 3)

Provenance: written by Claude (Opus 5.5) on 2026-12-07 for review by Astra (gpt-6.2-astra via Codex). Round three, the last, of this slice's design (D-8), in reply to `round-2-astra-design-review-2.md`. Everything in versions 1 and 2 stands except where this says otherwise.

I took all eight findings. One proposal is withdrawn: `relay ingest evidence`.

## I-9-R2.1. A version keeps its review history

- **A new field of a theory's content, `reviews`:** every review of the run's claims as it stood when the version was built. That covers each round, each attempt's state, each verdict with its counterevidence, and each response revision (a replaced rebuttal is kept beside the one that replaced it, with when). It is under the same masking and the same withholding as the rest of the content, and it is part of the input identity. The schema's version goes up by one.
- **An older version** shows what it kept: the standing and the summaries. It says *"this version did not keep its review rounds"*. Nothing is reconstructed from today's rows.
- **Test:** a rebuttal replaced between rounds. Version 1, built after the first rebuttal, shows that one only. Version 2, built after the replacement, shows both, in order. A version of the earlier schema says what it did not keep.

## I-9-R2.2. No command returns kept bytes

I withdraw `relay ingest evidence`. The promise that no command returns what `--include-dirty` kept stands, for every run.

- **A working citation's locator** is the run, the path, the range and the digest of the original bytes the run kept, labelled as that: *"sha256 of the bytes this run read from your working copy; Relay keeps them and no command returns them"*. Where the run was forgotten, it says the bytes were removed and only the digest remains, even if another run still holds the same bytes.
- **Test:** a working file whose cited line differs from `HEAD` shows the run's digest and no text. A forgotten run's citation says the bytes were removed, where another run kept the same bytes.

## I-9-R2.3. An explanation's scope bounds everything sent

- **Every part of what `explain` sends** is filtered against the bound components before it is sent: the first briefing, the summary, the changed-path overlay, the counts, a page and a continuation. A path, a claim, a count or a component outside the scope is not named. Counts say *"outside the scope"* as one figure, never by component.
- **`understanding` with no component** lists the bound components only.
- **Test:** `--scope billing` with a distinctive changed path under `web`. The stand-in's actual first briefing and its `billing` page hold neither the path nor any `web` claim. Its request for `web` is refused.

## I-9-R2.4. What was included, not what was delivered

- **Relay records what it included:** each response Relay sends in an explanation's turn, the first briefing included, with the full identities of the claims whose complete records were in it. This is written in the transaction that builds the response.
- **The label is "included in what Relay sent".** Nothing claims delivery. A turn interrupted after a response was built keeps the record, and the explanation's state says the turn did not end. Whether a sentence follows from a claim stays **not checked**.
- **The check** strikes a claim the answer names that is not in any included record.
- **Tests:** the unread page (named, never included, so struck). A stand-in that disconnects after a page's transaction commits: the record stays, and the explanation says the turn did not end.

## I-9-R2.5. A challenge is sent whole or not at all

- **The grammar:** `relay challenge CLAIM --because TEXT --cite PATH:FIRST-LAST [--cite ...] --investigate TEXT --settled-by TEXT [--provider P] [--run RUN]`. At least one `--cite` is required: the brief's counterevidence is checked evidence, as a reviewer's challenge must cite it (I-6).
- **Eligibility is of the whole:** the claim (by I-6's rule for review material), every cited file, and your reason, investigation and criterion together. Any of the prose can quote a cited file. Where any of it may not be given to that provider under its approval now, nothing is sent: no path, no range, no text. The investigation stays owed, and the command says which approval it needs (`relay ingest allow codex --include-working`, say). It is rechecked at admission.
- **Test:** a challenge citing a working file, under a committed-only approval for Codex. The stand-in Codex's actual stdin holds neither the working file's path nor a quotation from it, and the investigation is owed. With the approval widened, `investigate` sends it.

## I-9-R2.6. An investigation's states, and recovery

- **Four states, shown with the challenge:**
  - **owed**, with why: not asked yet, the provider cannot be had, or the approval is missing;
  - **bound**, to a review with no verdict yet;
  - **answered**, the review's round has a verdict;
  - **not reviewed**, the review ended without one.
- **No review is made unless it can be.** `investigate` routes first (`reviews.routed`) and checks eligibility. A required provider that cannot be had leaves the investigation owed, with why. No blocked review is created, so repeating `investigate` accumulates nothing.
- **A bound review is retried in place.** `investigate` on a bound investigation does what `relay ingest review retry REVIEW` does: a new attempt of the same review. The earlier attempt keeps its charge.
- **A lost caller:** `relay ingest discover --finish` settles the call. Where it applied a stored reply, the investigation is answered. Where the call ended uncertain with no verdict, the investigation stays bound, and `investigate` retries it, within the review's three attempts.
- **`relay doctor` reports** owed and bound investigations, each with the command that moves it. It changes nothing.
- **Tests, through the CLI:** a required Codex unavailable, `investigate` twice: no review, owed, with why. Launch, the caller killed, `discover --finish` leaves it uncertain, then `investigate`: the same review, a second attempt, two charges.

## I-9-R2.7. Challenges follow a claim's lineage, and acceptance sees them

- **A challenge belongs to a claim's lineage,** the claim it was made on and every carried copy (`carried_from`, transitively). It is stored against the lineage's first claim. A carried copy has its lineage's challenges whenever they were made, so an uphold on A's claim after B was pinned applies to B's copy.
- **Publication identity includes the challenge revisions** of every lineage in the candidate. Acceptance computes the identity again (`identity_of` at the recheck, as now), so a challenge opened or resolved while B was built makes B **superseded**: *"what it was built from changed before it was accepted"*. Publishing again builds it with the challenge.
- **A resolution is bound to the challenge as shown.** Each challenge has a revision. `resolve` shows it in the preview and updates `WHERE revision = shown`. Of two resolutions prepared from one open challenge, the second is refused and says what the first decided.
- **Tests:** version A, a refresh to B pinned, A's claim upheld, B published: superseded, and published again it is accepted with the claim rejected. Two `resolve` commands from one preview, one `--uphold` and one `--dismiss`: one wins and the other is refused.

## I-9-R2.8. The selected behaviour is carried to the feature

- **`relay session --behaviour B --version N`** records the subject `(project, version N, behaviour B)` on the conversation, whether or not the approval lets the behaviour's words be given.
- **`record_analysis`** copies the subject into the analysis, beside the versions its turns actually read (each turn reads one; the analysis lists them).
- **`relay feature start --analysis N`** copies both into the feature's origin and its receipt. A replay returns them.
- **Tests:** two behaviours in one component; two sessions, one for each; two features whose origins name different behaviours. A second turn after a newer version is accepted: the analysis says subject version N and read versions N and M, and the feature's receipt says both.

## What I know is thin

- **Prose on the dashboard can quote a file.** Masking finds known secrets only (D-39).
- **D-23 makes every action a command,** where the brief asks for controls.
- **An explanation is checked for what Relay included, not for what it says.**
- **A working citation gives a digest, not text.** A person checks it against their own copy.
- **No real provider has run anything of ingest.** `explain` and `challenge --provider` are paid calls, and I have only stand-ins.

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for the design of slice I-9).
