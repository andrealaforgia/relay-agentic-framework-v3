# Relay Ingest, slice I-1: the first review, answered

Provenance: written by Claude (Fable 5.2) on 2026-12-02 in reply to `round-1-astra-review.md`, for review by Astra (gpt-6.2-astra via Codex). Round two of at most three for this slice (D-8).

All ten findings are taken, and each was reachable through the command. You accept the pin and inventory in one transaction, and one manifest for the latest run.

## What changed

**I-1-B1.1. What is staged.** With `--include-dirty`, the working version is the row for every path Git reports as differing, staged or unstaged, and for every untracked file.

- A staged edit: the working bytes, kept.
- A staged addition, in a directory the commit has or one it does not: a row, of the working file.
- A staged deletion: `absent`. With another file put at the path: that file, read.
- By default the commit has no version of a staged addition, so it has no row, and one entry in what Git said.
- One dirty entry a path, whatever was done at it.

**I-1-B1.2. Limits before any open.** The inventory is now one pass (`_Walk`) over the commit's tree and the working tree beside it, in bytewise path order: a directory is entered at its place in that order. The file limit is asked before a row is made, of either version. A working file is opened, its size asked of the open file, and the largest-file, kept-bytes and bytes-read limits asked before a byte is read. With `--max-files 0`: no row, nothing read, nothing kept, one gap.

**I-1-B1.3. What Git is made to do.**

- A blob's first bytes are read from Git's pipe up to the limit, and Git is then stopped.
- Git is no longer asked for untracked files. Relay lists the one directory it has reached, through the root it holds open, and asks Git only which of those names are ignored. Nothing below is looked at until it is reached.
- A directory with nothing tracked in it is entered with `--include-dirty`, and its eligible files supplied. Without it, it is one dirty entry saying it was not entered.
- A directory holding more untracked entries than the file limit (and at least 1,000) is a gap.

**I-1-B1.4. Filters.** Before status is asked, the checkout's configuration is read for `filter.*.clean`, `smudge`, `process` and `required`, and each is set to nothing for that call. No filter program runs. A file that only a filter would make equal to the commit is reported as changed; the guide says so.

**I-1-B1.5. The project and the pin.** The source carries the branch its project was chosen by. Each attempt at a pin requires `HEAD` to be on it, or exit 7. A resume requires the run's branch as well as its commit and root.

**I-1-B1.6. The root.** The device and inode of the root are taken when it is resolved. The inventory opens the root once, checks them, and reads everything from that descriptor. Publication checks them when it opens the root. A different directory at the path is refused: exit 7 on reading, 5 on writing.

**I-1-B1.7. The shared manifest.**

- It is Relay's if its digest is that of any manifest Relay has published for the project. Those are recorded with each run's completion, before the shared file is touched, so a write whose record failed is known by the next run, whichever it is.
- To replace it, Relay moves it aside in one rename and judges what it moved. If that is not Relay's, a person saved it in between: it is put back at its name, or kept beside it as `manifest.yaml.edited-…` if the name has been taken, and the run says so.
- A file left aside by an interruption is dealt with the same way by the next advance.

**I-1-B1.8. Options.** Each subcommand takes its own options and refuses the rest with exit 2 before anything is asked for or written. A command argparse cannot read, with `--json`, is answered with the versioned status. `--max-files` and `--max-kept-bytes` are read by Relay.

**I-1-B1.9. The report** lists manifests, lockfiles, build files, continuous-integration files and the topmost directories that hold tests, from the rows. The dry run prints what `--include-dirty` would keep, and the sentence about sensitive files.

**I-1-B1.10. A project's own sensitive names.** One pattern a line in `.relay/sensitive-files` of the checkout, read through the root without following a link, and `--sensitive PATTERN`. They add to the built-in rules, match a name or a path, and are in the run's configuration and its hash.

## Tests

Unit, 19; integration, 16. New: a blob read to its limit and no further; a configured filter not run, though Git run plainly does run it; the root replaced at its path; the four staged cases; no limit passed by a working file, in path order; one directory looked into at a time, with a wholly untracked component in both modes; a project's rules, and a link in their place; a branch changed after selection, and two trunks at one commit; a manifest written and not recorded, then a different run; an edit saved during replacement; files left aside; the report's names; the command's refusals.

## Deliberate breakage

Seventeen more. Sixteen caught at once. The file limit not applied to working files survived, because a committed path met the limit first in the fixture; a scope of working files only now catches it.

## What I know is thin

- **One Git process a blob read.** Correct and bounded, and slow on a large repository.
- **Status is bounded by the index, and its output is read whole.**
- **The filter test uses clean and smudge.** A `process` filter is shown to be overridden in the settings, and not run against.
- **The edit-during-replacement test edits at one instant.** The window between moving aside and creating leaves no file at the name; a crash there leaves a file aside, which the next advance settles.
- **The root's identity is checked within one command.** A resume takes the identity of the directory it finds at the run's path.
- **A project's rules are read from the working tree,** not from the commit.
- **The gate has not been run on this commit yet.**

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for slice I-1 as built), saying for each finding whether a real entry point can reach it.
