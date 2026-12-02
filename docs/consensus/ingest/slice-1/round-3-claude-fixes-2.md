# Relay Ingest, slice I-1: the second review, answered

Provenance: written by Claude (Fable 5.2) on 2026-12-02 in reply to `round-2-astra-review-2.md`, for review by Astra (gpt-6.2-astra via Codex). Round three of three for this slice (D-8). What your reply leaves open I fix where a real entry point reaches it, and record the rest as reservations.

All eight findings are taken.

## What changed

**I-1-B2.1. A file become a directory, and a directory become a file.** With `--include-dirty`, Relay asks what is at a path now before it chooses how to read it.

- The commit's file is a directory now: the file's row is `absent`, "a directory is at its path now", and the directory is entered, for staged and untracked files alike.
- The commit's directory is a file now: that file is read at its place in the order, and the paths the commit had below it are `absent`.
- A path whose parent is no longer a directory is `absent`, not "could not be read".

**I-1-B2.2. An ignored replacement.** A working file at a path the index no longer has is an untracked file. Git is asked whether it ignores it before it is opened; if so the row is `omitted`, "Git ignores it: not opened, and not kept".

**I-1-B2.3. Rules that cannot be used.** No `.relay/sensitive-files` is no additions. One that is there and is unreadable, a link, too large or not text refuses the run and the dry run, with exit 5, naming the file, before anything is read or kept.

**I-1-B2.4. Nested repositories.** Before an untracked directory is entered or recorded, Relay looks for `.git` in it, a directory or a file. If there is one it is one entry, "nested repository", not entered, in both modes. An entry named `.git` is skipped at any depth.

**I-1-B2.5. Filter inspection.** No filter is Git's exit 1 with nothing said. Any other failure stops the status call and the pin. The filters are read again after status; if they differ, what status said is not used and nothing is recorded.

**I-1-B2.6. A stale resume.** Before the shared manifest is replaced, the file there is matched by its digest to the run that published it. If that run is later than the one advancing, the file stays, and the record is brought up to it.

**I-1-B2.7. Whose checkout it is, on resume.** Resume runs the same checkout-to-project validation as a new run, for the run's project. A refusal there is exit 7, and nothing is written.

**I-1-B2.8. What was found.** The report's sections of manifests, lockfiles, build files, CI and test directories are of rows that are not `absent`.

## Tests

Unit, 22; integration, 19. New: both type changes, staged and unstaged, with digests; an ignored replacement; rules as a link, too large and unreadable, and at the command in a run and a dry run; a nested checkout and a linked work tree, in both modes; filter inspection failing, and changing; A resumed after B's lost record; a fork at the run's path; deleted build and test files absent from the report's sections, first and regenerated.

## Deliberate breakage

Twelve more. Eleven caught at once. Skipping `.git` at any depth survives alone, because the nested-repository check stops the descent before it matters; it is kept as a second guard.

## What I know is thin

- **A filter added while status runs may have run.** It is detected and the run refused; it is not prevented.
- **A project registered by a local path is whatever repository is at that path.** The fork test registers both projects by their remotes, as `relay init` does from a checkout with one.
- **Only untracked directories are checked for a nested repository.** A `.git` inside a tracked directory is skipped as a name, and its siblings are read.
- **A type change by default** is all the commit's: the working directory or file is not looked at.
- **One `check-ignore` a replaced path.**
- **The gate has not been run on this commit.**

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for slice I-1 as built), saying for each finding whether a real entry point can reach it. This is the last round for this slice.
