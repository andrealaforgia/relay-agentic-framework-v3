# Relay: design

Relay turns an idea into working, tested changes on your trunk, one iteration at a time.
AI agents plan, write the acceptance tests and write the code. You approve the plan, the
tests of each iteration, and each finished iteration. Relay's own code, which involves no
model, checks that the tests really fail before the work and really pass after it, and
that the tests you approved were not changed to make them pass.

The previous design (tag `v3-final`) is kept for reference only.

## The flow

```
idea
  -> roadmap of iterations            (Analyst)      -> you approve, or send it back
  for each iteration:
    -> acceptance tests                (Verifier)     -> Relay checks they fail
                                                      -> you approve, or send them back
    -> development                     (Builder)      -> Relay checks the tests pass,
                                                         unchanged, with the whole suite
                                                      -> you approve, or send it back
    -> merged into the trunk
```

Every "send it back" takes your feedback in words and goes to the same agent again.

## Commands

| Command | What it does |
|---|---|
| `relay init` | Sets Relay up in the current repository, and records how to build and test it. |
| `relay start "IDEA"` | Starts a feature from an idea, and stops at the roadmap for you to approve. |
| `relay status` | Says where the feature is and shows what is waiting for you. |
| `relay approve` | Approves what is waiting, and runs on to the next thing that needs you. |
| `relay reject "FEEDBACK"` | Sends what is waiting back, with your feedback, and runs on. |
| `relay resume` | Carries on after an interruption (a closed terminal, a failed call). |

There is nothing else to start, run or keep running.

## Any toolchain

Relay never builds or tests anything itself. It runs the project's own commands, recorded
in `relay.toml` at the repository's root:

```toml
test = "cargo test"           # required: exits 0 when every test passes
setup = "cargo build"         # optional: run before the tests in a fresh working copy
```

`relay init` proposes them from what it finds (`Cargo.toml`, `go.mod`, `package.json`,
`CMakeLists.txt`, `pyproject.toml`, `Makefile`, and so on) and you confirm or change them.
The commands run on your machine with your toolchains, so C++, Rust, Go, Python, TypeScript
or anything else work the same way. The agents use the same commands.

## What Relay checks, without a model

1. Before an iteration starts, the trunk's tests pass. If they do not, Relay stops.
2. After the Verifier writes the acceptance tests, the test command fails. Tests that
   already pass prove nothing; the Verifier is asked again.
3. After the Builder works, the files of the approved tests are byte for byte as you
   approved them, and the test command passes. If not, the Builder is told what failed and
   tries again, up to three times; then it stops and waits for you.
4. An iteration reaches the trunk only after you approve it, as a fast-forward of the
   trunk, so nothing on the trunk is lost.

## What Relay remembers

What Relay knows of a project between features is in `RELAY.md`, committed with the
project. The Analyst writes it with the first roadmap where there is none, from the code,
and you approve it with that roadmap; it is committed with the first iteration. Every
agent's prompt includes it. The Builder updates it when an iteration changes what it says
or your feedback states something lasting, in the diff you approve; the Analyst may
propose a revision with a roadmap. Changes the Verifier makes to it are undone. This
replaces v3's `relay ingest` (D-48).

## Where things are

- `relay.toml`: the project's commands (committed with the project).
- `RELAY.md`: Relay's notes on the project (committed with the project).
- `.relay/`: Relay's state and working copies (kept out of Git automatically):
  `state.json` (the feature, its roadmap and where it stands), `log.jsonl` (every step
  and every agent call, with its cost), and `work/` (a Git worktree per iteration).

Each iteration is built on its own branch, `relay/<feature>-<n>`, in its own worktree,
so your own checkout is untouched until you approve.

## Agents

Each role is a call of the `claude` CLI on a published agent definition from
`~/.claude/agents`: the Analyst on `alf-user-story-writer`, the Verifier and the Builder on
`alf-atdd-developer`. The Analyst can only read. The Verifier and the Builder work inside
the iteration's worktree. Relay refuses to call a model when an API key is set in the
environment, so calls go through the CLI's own (subscription) login.

## Technology

Python 3.12 or later with its standard library only, Git, and the `claude` CLI.
