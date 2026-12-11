# Relay

[![CI](https://github.com/andrealaforgia/relay-agentic-framework-v3/actions/workflows/ci.yml/badge.svg)](https://github.com/andrealaforgia/relay-agentic-framework-v3/actions/workflows/ci.yml)

Relay turns an idea into tested code on your trunk, one iteration at a time, in any
language. AI agents plan, write the acceptance tests, and write the code. You approve the
plan, the tests of each iteration, and each finished iteration. Relay checks, without a
model, that the tests fail before the work, pass after it, and were not changed to pass.

**Documentation: https://www.andrealaforgia.com/relay/**

```
idea -> roadmap (you approve)
        -> for each iteration:
             acceptance tests (you approve) -> development -> the iteration (you approve)
             -> merged into your trunk
```

## What you need

- Python 3.12 or later, and [uv](https://docs.astral.sh/uv/) to install Relay.
- Git.
- The [Claude CLI](https://docs.claude.com/en/docs/claude-code), signed in.
- Two agent definitions in `~/.claude/agents`, from
  [claude-code-agents](https://github.com/andrealaforgia/claude-code-agents):
  `alf-user-story-writer.md` (plans) and `alf-atdd-developer.md` (tests and code).
- Your project's own toolchain: whatever builds and tests it on your machine.

Nothing else: no database, no server, no containers.

## Install

```sh
uv tool install git+https://github.com/andrealaforgia/relay-agentic-framework-v3
```

## Use

In your project's repository, on its trunk branch:

```sh
relay init                         # records how to build and test the project
git add relay.toml && git commit -m "Relay"
relay start "Users can export their report as CSV, with a header row"
```

Relay plans the feature and shows you the roadmap. From then on there are two answers to
everything it shows you:

```sh
relay approve                      # yes: carry on to the next thing that needs me
relay reject "make the first iteration smaller"   # no, and here is why
```

`relay status` shows where things are and what is waiting for you, at any time.
`relay resume` carries on after an interruption, such as a closed terminal or a failed
call. That is every command.

### What you are shown, and what happens next

| You see | `relay approve` | `relay reject "..."` |
|---|---|---|
| The roadmap: iterations, each with its outcome and acceptance criteria | The first iteration starts | The Analyst revises the roadmap |
| An iteration's acceptance tests, as a diff, and proof they fail | The Builder implements it | The Verifier revises the tests |
| The finished iteration: a summary, the files changed, and proof the tests pass | It is merged into your trunk; the next iteration starts | The Builder revises it |

If the Builder cannot make the tests pass in three attempts, Relay stops and asks you for
guidance (`relay reject "try ..."`). To try an iteration before approving it, `relay status`
shows the working copy it is in.

## Any language

Relay does not know any language. It runs your project's own commands, from `relay.toml`:

```toml
trunk = "main"
test = "cargo test"                 # exits 0 when every test passes
setup = "cargo build --all-targets" # optional: run first in a fresh copy
timeout = 1800                      # seconds for setup and tests together
model = ""                          # empty: the Claude CLI's default model
push = false                        # true: push the trunk after each approval
remote = "origin"
```

`relay init` proposes the commands from what it finds and asks you to confirm them:

| Found | Setup | Test |
|---|---|---|
| `Cargo.toml` | `cargo build --all-targets` | `cargo test` |
| `go.mod` | | `go test ./...` |
| `package.json` | `npm ci` (or pnpm, yarn) | `npm test` |
| `CMakeLists.txt` | `cmake -S . -B build && cmake --build build` | `ctest --test-dir build --output-on-failure` |
| `pom.xml`, `build.gradle` | | `mvn -q test`, `./gradlew test` |
| `pyproject.toml` | `uv sync` with `uv.lock` | `uv run pytest`, or `python3 -m pytest` |
| `Makefile` | | `make test` |

Anything else: `relay init --test "your command" --setup "your build"`. Relay's own tests
deliver a feature this way in Rust, Go, TypeScript, C++, Python and plain shell.

## What Relay checks

These are checked by Relay's code, not by asking a model:

1. **The trunk is green before an iteration starts.** A new failing test proves nothing on
   a trunk that already fails; Relay stops and says so.
2. **The acceptance tests fail before the work.** Tests that already pass are sent back to
   the Verifier, and cannot be approved.
3. **The approved tests are not changed.** After the Builder works, every file of the tests
   you approved must be byte for byte as approved. If not, Relay puts them back and the
   Builder tries again.
4. **The whole test suite passes after the work.**
5. **The trunk only moves forward.** An approved iteration is fast-forwarded onto the trunk.
   If the trunk moved on meanwhile, the iteration is rebased and tested again first.

## What Relay remembers about a project

Relay keeps what it knows about a project in one file, `RELAY.md`, committed with the
project. Agents read it so they don't have to work the project out from the code every
time. It is ordinary Markdown: you can read it, edit it, and see its history.

- **Written with the first roadmap.** The first time you run `relay start` in a project
  with no `RELAY.md`, the Analyst reads the code and writes the notes as well as the
  roadmap. They say what the project is, how it is laid out, how it is built and tested,
  and the conventions to follow. You see them under the roadmap, and approving the roadmap
  approves them too. Relay commits them with the first iteration, so they reach your trunk
  when you approve that iteration.
- **Read by every agent.** The notes are part of every prompt: the Analyst's, the
  Verifier's and the Builder's.
- **Kept up to date through your reviews.** When an iteration changes something the notes
  describe, or your feedback states something lasting ("integers only, always"), the
  Builder updates `RELAY.md` as part of the iteration, and you see the change in the diff
  you approve. The Analyst can propose revised notes with a roadmap, shown as "Revised
  notes" under it. The Verifier cannot change them: if it tries, Relay puts them back.

On a project that already exists, this is how Relay gets to know it. Nothing is imported.
The notes are written from the code by the first feature, and corrected by you, either
with `relay reject` at the roadmap or by editing the file yourself.

## Where things are

- `relay.toml`: the project's commands. Commit it.
- `RELAY.md`: Relay's notes on the project, committed with it (see above).
- `.relay/`: Relay's own files, kept out of Git automatically. `state.json` is where the
  feature stands; `log.jsonl` records every step, every check, and every agent call with
  its estimated cost; `work/` holds a Git worktree for the iteration in progress, on a
  branch named `relay/F<n>-<iteration>`. Your own checkout is not touched until you
  approve an iteration.

## The agents

| Role | Agent definition | Works in | May |
|---|---|---|---|
| Analyst | `alf-user-story-writer` | your repository | read only |
| Verifier | `alf-atdd-developer` | the iteration's worktree | read, write, run commands |
| Builder | `alf-atdd-developer` | the iteration's worktree | read, write, run commands |

Each agent is a call of `claude -p` on its definition, through the Claude CLI's own login.
Relay refuses to call a model while `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`,
`CLAUDE_CODE_USE_BEDROCK` or `CLAUDE_CODE_USE_VERTEX` is set, so that nothing is billed
outside your subscription. The costs Relay shows are the CLI's estimates at API prices.

The Verifier and the Builder run the project's commands on your machine, as you would.
Run Relay on projects you trust.

## Limits

- One feature at a time in a repository.
- Iterations run one after another, not in parallel.
- The Verifier is asked to change only test files; Relay protects whatever files it
  changed, so a Verifier that also touched product code would protect that code too.
  You see every file it changed before you approve.

## Developing Relay

```sh
make check      # lint, types and tests; no model is called
```

The tests drive the whole flow with a stand-in for the `claude` CLI
(`tests/fake_claude.py`), and deliver a feature in each toolchain installed on the machine.

Relay's previous, much larger design is kept at the tag `v3-final`.
