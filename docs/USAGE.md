# Using Relay

Relay delivers software for you with AI agents, and keeps control of the work itself. You state a problem. An Analyst plans it as user stories, a Verifier turns each behaviour into an acceptance test, a Builder makes the test pass, QA and a Sentinel review the result, and Relay runs every test and integrates every change itself. No agent's word that something works is ever taken: Relay launches the code in a container and looks.

You are the Product Owner. Relay asks you to decide a small number of things, and nothing moves past them without you.

This guide takes you from nothing to a first feature on your trunk. What is shown as printed by Relay was copied from real runs and shortened, except the board under [Watch](#8-watch), which is put together to show every part of it at once.

## What Relay costs

Every piece of work an agent does is a paid call to the model provider, made through the Claude CLI under the account that CLI is signed in to. A feature of one story and one behaviour took between eight and eleven calls on the cheapest model in our runs, for about three cents. A larger model costs more, and a feature with more stories makes more calls.

Each call has a cap on what it may spend: two US dollars unless the installation's settings say otherwise. Relay shows what has been spent at any time (see [What it has cost](#what-it-has-cost)).

Two things in this guide make paid calls before any feature is started: `relay doctor --boundary`, at most 25 cents for each run it makes, and `relay session`. A counterpart's review of a roadmap, if you turn it on, makes Codex calls whose price Relay cannot see: it is limited by a number of calls instead (see [A second opinion on the roadmap](#a-second-opinion-on-the-roadmap)).

## What you need

- **Python 3.14 and `uv`.**
- **Docker**, running. Relay runs your project's tests in containers, and the PostgreSQL and Redis it needs can come from Docker too.
- **Git**, and a repository with a remote Relay can push to. Relay works on its own copies and pushes to your trunk.
- **The Claude CLI**, installed and signed in: `claude --version` should answer.
- **The agent definitions.** Each role runs on an agent definition file, looked for in `~/.claude/agents` unless you say otherwise:

  | Role | Definition |
  |---|---|
  | Analyst | `alf-user-story-writer.md` |
  | Verifier and Builder | `alf-atdd-developer.md` |
  | QA | `alf-test-design-reviewer.md` |
  | Sentinel | `alf-security-assessor.md` |

## Install

From a checkout of this repository:

```sh
uv tool install .
relay --help
```

Or, without installing, run every command in this guide as `uv run relay ...` from the checkout.

Relay needs PostgreSQL and Redis. The checkout has a Compose file that starts both, bound to this machine only:

```sh
docker compose up -d --wait
```

Tell Relay where they are. Either set two environment variables in every shell you use Relay from:

```sh
export RELAY_DATABASE_URL=postgresql://relay:relay-dev-only@127.0.0.1:55432/relay
export RELAY_REDIS_URL=redis://127.0.0.1:56379/0
```

or write them once in `~/.config/relay/relay.toml`:

```toml
[relay]
database = "postgresql://relay:relay-dev-only@127.0.0.1:55432/relay"
redis = "redis://127.0.0.1:56379/0"
```

The password above is the Compose file's and is for a database that listens on this machine only. Use your own for anything else. Nothing secret of the model provider's is kept by Relay: the credentials are the Claude CLI's.

## Your first project

### 1. Set it up

In your project's checkout, on its trunk branch:

```sh
cd ~/code/vat-calculator
relay init
```

Relay asks you to set a passphrase, twice. This is the Product Owner's passphrase: every decision you make is confirmed with it. Then it prints what it set up:

```
workspaces: /Users/Shared/relay/01544b3b-.../workspaces
mirrors: /Users/Shared/relay/01544b3b-.../mirrors
image: python@sha256:5862d971...
definitions: /Users/you/.claude/agents
the passphrase: set
project vat-calculator: registered, branch main of git@example.com:you/vat-calculator.git
```

The image is the container your project's tests run in. The default is `python:3.14-alpine`; choose another with `relay init --image`. `relay init --help` lists the rest.

### 2. See what is missing

```sh
relay doctor
```

`doctor` checks everything Relay needs here and says what to do about each thing that is not right. It only reads. Straight after `init` it will say that no control plane and no workers are running, and:

```
NOT  the operator's statement of remote policy: not made
       workers launch nothing without it: `relay policy state "<what applies to this host>"`
```

### 3. State the remote policy

Relay confines each agent: a Builder can write only in its own working copy, a reviewer can write nowhere. Part of what an agent may do is set by policy your organisation may push to this machine from elsewhere, which Relay cannot see. So you state it, once, as the operator:

```sh
relay policy state "This host has no managed remote policy."
```

Say what is true of your machine. Relay records the statement with who made it and when, and launches no call until one is made.

### 4. Show the bounds hold

```sh
relay doctor --boundary
```

This runs each role's confinement against the real CLI on this machine and records whether it held: an agent is asked to do things it must not be able to do, and Relay checks that it could not. **It makes paid calls**, at most 25 cents each, and says so before it starts. A worker is allowed a call only while its role has a pass on record for the CLI version installed. After the CLI is upgraded, run it again.

### 5. Start the processes

Relay is one control plane and a worker for each role. Start each in a terminal of its own, or under whatever keeps processes running for you:

```sh
relay up
relay worker start --role analyst
relay worker start --role verifier
relay worker start --role builder
relay worker start --role qa
relay worker start --role sentinel
```

Any of them can be stopped and started again at any time. Work that was in hand is picked up from the record. Only one control plane runs at a time: a second `relay up` refuses to start while the first holds the installation. You can run more than one worker of a role.

`relay doctor` should now have nothing to put right.

### 6. Start a feature

```sh
relay feature start "vat.py prints the amount it is given. It must print the gross amount at 20% VAT."
```

Relay shows you the problem as it will be recorded, asks for your passphrase, and answers:

```
request 01a2228f-ca69-72de-bc08-f7424a860581
effective: started F1
```

State the problem as an outcome someone needs, not as a solution. The Analyst plans from these words.

### 7. Decide what you are asked

Work now happens by itself until Relay needs you. Everything waiting for you is in one list:

```sh
relay inbox
```

Each item has a short handle. Look at one in full, exactly as you will be asked to decide it:

```sh
relay show 01a2228e
```

For a small feature you are asked twice:

- **The roadmap**: the stories the Analyst proposes. `relay approve <handle>`, or send it back with `relay request-changes <handle> --reason "..."`.
- **Each story, once it is built**: Relay shows what was demonstrated, with the tests it observed passing. `relay approve <handle>`, or `relay reject <handle> --reason "..."`.

Every deciding command shows what you are deciding on your terminal and asks for your passphrase. When the last story is approved, Relay runs a final check of the whole feature on the trunk and completes it.

A role may also ask you a question when your problem leaves something open:

```sh
relay answer <handle> "Exports are zero-rated."
```

Your answer becomes a decision in force for that feature. Replace one later with `relay replace-decision`.

### 8. Watch

```sh
relay watch
```

The board is redrawn every two seconds and never changes anything. It looks like this:

```
relay watch: vat-calculator
control plane: running
workers:       analyst 1  verifier 1  builder 1  qa 1  sentinel 1
  builder   01a21fb1  lock held
  ...

F1  delivering  vat.py prints the amount it is given...
  S1  released           Standard rate
    B1  awaiting_builder   100 net is shown as 120 gross

in flight:
  builder   build of B1  on claude-sonnet-5-5  for 42s  by worker 01a21fb1
owed:
  build of B1, to the builder: taken up, owed for 1m 03s; granted to worker 01a21fb1 (that worker's lock is held) for 42s

waiting for the Product Owner: nothing
```

`relay watch --events` follows Relay's record of everything that happened, one line an event. `relay watch --tokens` follows what has been spent. Add `--once` to print a view once, and `--json` for the same facts as data.

`relay status` is a shorter answer to "where are we?", and `relay roadmap` shows a feature's stories.

## What it has cost

```sh
relay costs            # the project
relay costs F1         # one feature
relay costs F1 --summary   # and what was recorded when F1 completed
relay costs --story S1     # one story, with its feature's own work apart
```

A story's gate keeps the story's costs as they stood when the gate opened: that is what you, or an autonomy policy, decided on. `relay costs --story S1` shows them as they stand now, which a late result may have added to. The roadmap's proposal and its review belong to the feature and to no story, so they are listed apart.

Relay keeps four things apart, because adding them together would say something untrue:

- **Calls**, counted once each, by role. Calls still running and calls whose end is not known are counted beside them and add nothing to the spend.
- **Tokens**, by role and by model. If a call did not report a counter, the total says `unknown`. It is never shown as zero.
- **What the provider charged**, as the provider reported it. If no call reported a charge it says `unknown`; if only some did, it says the figure is for those.
- **What Relay estimates**, from a dated table of list prices. Every such figure is labelled an estimate with the table that made it. It is not your bill.

## The dashboard

The dashboard shows a project in a browser. It reads, and decides nothing: every decision is still made with `relay` at a terminal, and the dashboard shows the command.

It is an extra. Install Relay with it:

```sh
uv tool install ".[dashboard]"         # from the checkout; or: pip install ".[dashboard]"
relay dashboard                         # http://127.0.0.1:8787
```

It has seven pages, and a page for each gate, review and session:

- **Roadmap.** Every feature, with its stories, their acceptance criteria and their behaviours. For each feature it says, apart: which story holds the project's place in delivery, what stops it, and who approves its stories, you or an autonomy policy. Each story's gate says whose it is.
- **Ledger.** Events in order, the latest 200 with older ones a page back, and new ones as they are recorded. Filter by event, feature delivery, story, behaviour, role, worker, provider, agent definition, or one invocation. Each event says who acted. What somebody wrote is not shown in the ledger.

- **Conversations.** Reviews of roadmaps, the Interpreter's analyses by version, questions and how each was answered, decisions, and sessions. A review's page keeps three things apart: its outcome, what you decided about it, and replies that arrived too late to count. What was written is shown as written, to whoever can open the dashboard.
- **Understanding.** What Relay holds of the project's codebase, from a theory version: readiness by component with every gate, claims, behaviours, the project's commands in the sandbox, questions, and each ingestion run's progress. Choose a version with `?version=N`, any publication (a failed one shows only why, on every page) with `?publication=ID`, and a component with `?component=PATH`, which the questions are held to as well. Links keep the publication the page shows, whatever is accepted by the time you follow them. Each claim, command and behaviour is of the most specific component that holds it: the root holds only what no other does. A question a refresh reopened keeps its earlier decision on view and is yours to answer again. Each page keeps four things apart: what the version holds as published; what was recorded since, which it does not hold; runs under way; and the trunk, which the dashboard cannot inspect, so it shows the command that does. A claim's page has its statement, rationale and confidence, each citation as the place Relay checked (`git show COMMIT:PATH` and lines, or for an uncommitted file the digest of the bytes the run read and whether they are still kept), its relations, every review round with each response as it was written and whether a reviewer was shown it, every challenge of yours, open or resolved, with its counterevidence as checked, which call made it, its questions, and what the commands of its component did. **No source text is shown**, nor any command's output; and the name of a file the sensitive-file rules withhold is masked wherever it would be written. A baseline says what a command did, never which behaviour it exercised. Progress is by stages done and owed; a percentage is of planned tasks, never of the codebase understood. What you can do (answer, defer, challenge, review) is shown as the command, quoted for your shell.
- **Usage and cost.** The whole project, each feature, each story with its feature's own work apart, the Interpreter's sessions, and each model asked for. Every figure is said to be observed, estimated or unknown, in the words `relay costs` uses. None of it is a bill.

- **Operations.** What waits for you, each with the command that deals with it, written with its project so that it is right wherever you paste it. Workers and whether each is alive; work owed and who holds it; calls in flight; budgets; autonomy policies. Then the queues: what Redis holds for each role, shown as transport and not as record. If Redis cannot be reached, or is not the one Relay uses, that part says its health is unknown and the rest of the page is unaffected.

- **Logs.** The project's log tail, live, while you have it turned on with `relay logs on`: the same lines `relay logs` prints, with the same filters. It says whether the tail is on, at which level and until when, and tells you when that changes under you.

**Who can read it.**

- **Local, the default.** It listens on your machine only. Anyone who can reach that address from your machine, any local process and anything it forwards for, can read the project. On a shared machine, add `--require-token`.
- **Published.** `relay dashboard --public-origin https://relay.example` is for a dashboard behind a proxy that provides TLS. A token is required, and Relay takes requests only from that proxy (one on the same machine, or an address given with `--trusted-proxy`). Relay's own listener is plain HTTP: make sure only the proxy can reach it.
- **The token** is `RELAY_DASHBOARD_TOKEN`, at least 32 characters. You type it into the dashboard's form once. It is one shared secret: there are no users and no roles.

**What it never shows:** the passphrase, environment variables, provider session identifiers, a provider's raw report, the captured output of a test run, the project's source, or the uncommitted bytes an ingestion run kept. A value Relay knows to be secret is masked wherever it would appear, an error page included. Prose a model or a person wrote is shown, masked: masking finds only values it knows, so a statement that quotes a file is shown as it was written (D-39).

## The log tail

By default Relay keeps no log of what a call is doing while it runs. You can turn a tail on for a project, for a stated time.

```sh
relay logs on                          # what happens, for 30 minutes
relay logs on --level text --minutes 15
relay logs --follow                    # read it
relay logs --role builder --search "vat.py"
relay logs --export tail.jsonl
relay logs status
relay logs off
```

- **Nothing is captured until you turn it on,** with your passphrase, and it ends by itself: 30 minutes by default, a day at most.
- **Two levels.**
  - `activity`, the default, shows what happens and nothing anyone wrote: a call launched and ended, a tool was called and whether it succeeded, how many characters the model said.
  - `text` also shows what the model said and each tool's input and output. That can include source code, file contents and command output.
- **Secrets are masked in the worker, before a line leaves it.** Relay masks values it knows are secret and text shaped like a secret. This is best effort: a secret of no known shape, written out by a model or a tool, will be shown. That is why `text` is not the default.
- **Who can read it while it is on:** anyone who can run `relay logs` against this installation, and anyone who can open the project's dashboard.
- **Turning it off:** a read that begins after `off` is given none of its lines, and workers stop capturing within ten seconds. Lines already shown or exported stay with whoever has them.
- **If the control plane has moved to another Redis:** the Redis it left keeps a tail's lines until the tail's original end, and for up to ten seconds a worker may still write a line there. Relay does not read from it.
- **Never in it:** a provider's error output, and a worker's own diagnostics. Those stay on the worker's terminal.
- **It is not a record.** Lines live in Redis, and are deleted from the Redis Relay uses when the tail ends. The ledger records only that a tail was turned on or off, by whom and until when.
- `--export` writes to a new file that only you can read, and refuses to overwrite one.

## Talking to Relay

```sh
relay session
```

This starts a conversation with an Interpreter that can read everything Relay has on record for the project: what is waiting for you, where each feature stands, what was decided, what things cost. Type a line and it answers. End with Ctrl-D or `/quit`. **Each line you type is a paid call.**

The Interpreter decides nothing, and cannot. When it thinks you should approve or answer something it prepares the action and gives you a code:

```sh
relay confirm 3f9a1c07
```

You run that yourself. Relay shows what was prepared and why, and asks for your passphrase.

It can also help you shape a problem before any feature exists. It keeps its analysis in Relay, in versions, and you can start a feature from one:

```sh
relay feature start --analysis 2
```

What matters of a conversation outlasts it. Its analysis, the questions it meant to ask you, your own words in answer and what it prepared are in Relay's record, and the next session starts from them. The rest of what was said is kept too, but a new session is not told an earlier conversation's every word.

### Your passphrase

The passphrase is what makes a decision yours. It is read from your terminal and from nowhere else: never from an argument, a file or standard input.

**Never tell it to the Interpreter, or to any AI agent, and do not type it where one can read your terminal.** An agent that knows your passphrase can decide for you, and Relay cannot tell the difference. Change it with `relay passphrase`.

## Pausing and cancelling

```sh
relay pause F1 --reason "waiting for the design"
relay resume F1
relay cancel F1 --reason "no longer wanted"
```

- **Pause stops new work on the feature.** No call is admitted, no gate opens and nothing is released. Work claimed and not started is handed back.
- **A call already running finishes.** Its result is kept with what it used, and applied when you resume. A push already authorised still lands.
- **Resume takes up where it stopped.** Held results are applied, gates that became due open, and waiting work is announced again.
- **Cancel ends the feature for good.** It cannot be undone or resumed. Its open gates and questions close, and its inbox items go.
- **A cancelled feature's running calls still finish and are still counted.** What they used appears in `relay costs` once, and counts against the project's budget. Their results are recorded and never applied: no gate, no approval, no further work.
- **A story cannot be cancelled alone.** Cancel its feature, or send the story back with `relay request-changes`.
- **A pause, a question, a used-up budget are separate stops.** Lifting one leaves the others.

## Budgets

A budget bounds what a project, a feature or a story may use. Set one before you leave Relay working unattended.

```sh
relay budget set --whole-project --calls 200 --cost 20
relay budget set --feature F1 --calls 60
relay budget set --story S1 --calls 20 --tokens 2000000
relay budget show
```

- **It bounds use, not money.** Cost is in US dollars at API prices. On a subscription it counts against your plan's limits and is not a bill.
- **Every budget has a limit on calls,** because calls are the one thing Relay can always count. Cost and tokens are counted where they are known. A Codex call has no price Relay knows, so `relay budget show` says how many calls its cost figure leaves out. It also says how many calls have not yet ended, and shows Codex's own counters beside the token figure, not in it.
- **`relay session` turns count** against the project's budget, one call a turn. `relay doctor`'s boundary runs do not: they are no project's work.
- **When a budget reaches a limit, its work stops,** as it does when you pause. Calls already running finish, and their results are kept and not applied. `relay inbox` has an item for it, `relay status` says which work is stopped, and the ledger has `budget.exhausted`.
- **A budget is not a hard ceiling.** It is checked when a call is admitted, so calls running when it is reached can take it over, each by at most its own cap.
- **To go on, raise it** from its inbox item: `relay budget raise <item> --calls 11`. What was used stays used: with 9 of 10 calls used, raising to 11 leaves 2. Or `relay cancel F1`, or leave it stopped.
- **A limit you do not name stays as it is,** in `raise` and in `set` alike. `--cost none` or `--tokens none` takes that limit away.
- **A raise can be prepared for you to confirm:** `relay prepare raise <item> "11|keep|keep" --why "..."`, the three being calls, cost and tokens.
- **A raise is of the stop you were shown.** If that stop has ended meanwhile, because the feature was cancelled say, the raise is stale and changes nothing.
- **When a budget stops, work claimed and not yet started is handed back,** as on a pause. Any worker may take it up once the budget is raised.
- **Each stop is separate.** Raising a story's budget does not lift the project's, a pause, or an open question.
- A budget can be lowered. One set at or below what is used stops its work at once. A budget cannot be removed.

## Autonomy

By default every story waits for your approval. You can let Relay approve a feature's stories for you, within limits you set.

```sh
relay autonomy on F1 --stories 2 --hours 8 --retries 5
relay autonomy show
relay autonomy off F1
```

- **What it approves:** a story's gate, as it opens, and only if the Analyst's assessment ends in the verdict `met`. On `not_met`, `inconclusive`, or an older assessment with no verdict, the gate waits for you and says why.
- **What it never decides:** roadmaps, questions, parked calls, refused pushes, failed final checks, reviews that need a counterpart, and budgets. A gate already waiting for you stays yours.
- **`--stories N` is required.** After the Nth approval the next story is still started, and its approval waits for you.
- **The other limits are optional:** `--hours` by the clock from when you set it, `--retries` for calls that gave nothing, `--findings` for findings raised in review, and `--cost` in US dollars at API prices.
- **`--cost` is strict.** A gate is approved only if the cost of every call under the policy is known. One Codex call, which has no price, and every later gate waits for you.
- **Reaching a limit ends the policy.** Work goes on to the next gate and waits there. The ledger has `autonomy.limit_reached` with which limit, and `relay autonomy show` says so.
- **Setting it again replaces it** with a new revision. What the old one had left is not carried over. Repeating a command with the same `--request-id` renews nothing.
- **To read what it approved:** each approval is `autonomy.approved` in `relay ledger`, with the gate's identity. `relay show <that identity>` prints what the gate showed, the verdict, and the policy revision that decided it.
- **A budget is separate.** A feature under autonomy that uses up a budget stops like any other.

## A second opinion on the roadmap

You can have each roadmap reviewed, before it reaches you, by a counterpart on another provider: the Analyst's own agent, run through the Codex CLI. The counterpart is shown exactly what you would be shown at the gate, says whether it holds and why not, and the Analyst answers. They go back and forth for a few rounds at most, and then the roadmap comes to you with the review beside it:

- **agreed**: the counterpart accepted exactly what you are shown;
- **not agreed**: something it raised is still standing, or it accepted an earlier version, and the gate shows what differs;
- **not reviewed**: no counterpart could be had.

You decide either way. Nothing the counterpart says decides anything.

It is off unless you turn it on. You need the Codex CLI, signed in, on whichever machine will run the counterpart, and the Analyst's agent installed for Codex as `~/.codex/agents/alf-user-story-writer.toml`. Then:

```sh
relay counterpart set --policy best_effort --model gpt-6-luna --calls 6
```

`--policy required` holds the roadmap until a review has been had; `best_effort` lets it through without one, saying so. `--calls` is the most calls one review may make. A Codex call has no price Relay can see or cap, so this count is the only limit, and with none set no review is made. `--effort` (default `xhigh`, the spec's "highest configured profile"), `--rounds` (default 4) and `--patience` (seconds a round waits for a counterpart worker to be running, default 120) are optional. A change applies to reviews that start afterwards. `relay counterpart show` says what is set and how far each review under way has got.

On the machine that will run the counterpart, which can be another computer pointed at the same database and Redis:

```sh
relay policy state "<what policy applies to this machine>" --counterpart-host
relay doctor --boundary --counterpart --calls 1
relay worker start --role counterpart
```

The first states that machine's own remote policy: no other statement serves it. The second makes one paid Codex call to show the counterpart's bounds hold there. The counterpart gets no tool and no copy of your code, only the material. The third serves reviews.

When a required review cannot get a counterpart, because no worker is running, its calls are used up, or you set its call aside, it waits in your inbox:

- `relay retry <handle>` wants the counterpart's work again.
- `relay waive <handle>` goes on without it: the roadmap's gate opens as it stands, saying you waived the review.
- When the calls are used up, `relay extend F1 3` allows three more. That launches nothing; retry afterwards.

The board and `relay session` show each review under way, its rounds and calls, and whose turn it is. At the gate, the review shows what the counterpart raised, how the Analyst answered, and in which round each was settled, beside how the review ended.

## An inventory of an existing repository

`relay ingest` is the start of Relay learning a codebase it did not write. So far it does one thing: it takes an **inventory** of the files of a commit. No model is called and nothing of the repository is run, so it costs nothing.

**Readiness is not assessed.** An inventory is not an understanding: it says what files there are and what kind each seems to be, not what the system does.

```console
cd ~/code/shop
relay init            # once: ingest needs a registered project
relay ingest . --dry-run
relay ingest .
```

- **A run is of the checkout at the path you give**, and of the project that checkout is registered as. `--project` or `RELAY_PROJECT` naming another project makes it refuse.
- **It must be on the project's trunk.** For any other branch, or a detached `HEAD`, say `--project P --at-this-commit`; the run is then marked as not of the trunk.
- **`--scope billing --scope 'web/*.ts'`** narrows it. A scope is a directory, written from the checkout's root, or a glob. A subdirectory given as the path is a scope too.
- **`--dry-run`** prints what a run would cover and writes nothing: no run, no event, no file.
- **`--json`** prints a status with a `schema` on every exit.

**What it reads.** Relay uses Git's status for what has changed, and takes its inventory content from committed blobs. Your uncommitted work is listed, by path, as Git reports it, and is not read.

**`--include-dirty`** reads what is in your working tree instead, for every file that is staged, changed or untracked, and **copies the bytes it read into Relay's store**, at most 64 MiB a run. No command returns them. `relay ingest forget <run>` removes them, with your passphrase. Relay does not open, and does not keep, the working copy of a file that Git ignores or that matches the project's sensitive-file rules (`.env` and its variants, private keys, credential stores). Git itself may read a tracked file to tell whether it has changed. The rules go by name: a secret in a file of an ordinary name is kept if that file is included. Add your own names, one pattern a line, in `.relay/sensitive-files` of the checkout, or with `--sensitive PATTERN`.

Relay runs no program your repository names. A Git filter configured in the checkout, as Git LFS configures one, is not run, so a file that only the filter would make equal to what is committed is listed as changed.

**What it writes**, under `.relay/ingest/` of the checkout and nowhere else:

| File | What it is |
| --- | --- |
| `runs/<run>/report.md` | The run's report: coverage, kinds of file, what was not read and why |
| `runs/<run>/manifest.yaml` | The same in a form a program can read |
| `manifest.yaml` | The manifest of the project's latest run |

Relay replaces one of these only while it is exactly as Relay wrote it. A file you have edited is left alone, and the command says so. Relay does not commit `.relay`; whether to version it or ignore it is yours to decide.

**Limits.** 50,000 files; 64 KiB read of each to classify it; files over 1 MiB are listed and not read. What a limit left out is reported as not listed, and Relay does not count what it did not list.

**Claims.** Once a run exists, claims about it can be recorded: statements such as "VAT is computed in `billing/vat.py`", each citing the lines it rests on. So far a claim is handed in as a JSON file; later, agents will hand them in the same way. `relay ingest --help` shows the format.

```console
relay ingest claims propose proposal.json
relay ingest claims
```

- **Relay reads every citation itself.** A claim is recorded only if each file it cites is in the run's inventory, with the content identity given, and has the lines cited. Anything else is refused, with the reason, and the other claims in the file are judged on their own.
- **That is all Relay checks.** A checked citation shows the lines exist. It does not show they support the claim. Every view says who asserted a claim and, separately, what Relay checked.
- **No claim can be handed in as verified.** That is kept for what Relay observes by running something, which it does not do yet.
- **A claim that recorded evidence or another claim contradicts is shown as disputed.**
- **Nothing handed in can retire a claim.** A supersession is recorded as proposed, and its target stays current.
- A file over 1 MiB cannot be cited. A proposal is at most 1 MiB and 500 claims.
- The claims are written to `.relay/ingest/runs/<run>/claims.md`, with what was refused and why.
- Whoever is at the shell may hand in a proposal. It takes no passphrase, and its claims are labelled as an operator's.

**Before a model is given any source,** two things are yours to decide, each with your passphrase.

- `relay ingest allow claude [--days N] [--with-uncommitted]` approves this project's source being given to that provider, for 30 days unless you say otherwise. Uncommitted source that a run kept is covered only if you say `--with-uncommitted`. `relay ingest disallow claude` withdraws it, for calls not yet admitted: what has been given stays given. `relay ingest allowed` shows what stands.
- `relay ingest limit RUN --calls N [--budget USD]` sets how many calls to a model a run may make, and optionally at most what cost at API prices. A limit you do not name stays; `--budget none` removes the limit on cost. A run with no allowance can make no call.

With `relay ingest`, options go after the words: `relay ingest allow claude --days 7`.

**Asking a model about the architecture.** `relay ingest discover` makes one call to Claude about a run, through the `claude` command on this machine, and records what it replies as claims. It is the only ingest command that sends your source anywhere, and it makes one call each time you run it: never a second by itself.

```console
relay ingest discover --dry-run
relay ingest discover --scope billing
```

- **It needs four things**, and refuses before anything is sent if one is missing: your approval for the provider; an allowance for the run; a stated remote policy (`relay policy state`); and a pass of the bounds a read-only run is held to (`relay doctor`). All four are asked again in the instant the call is admitted, so an approval withdrawn or narrowed while it was preparing stops it.
- **The model is not given your checkout.** It is given a package Relay writes: only files the run inventoried and classified, in the scope asked, at most 2,000 files and 16 MiB. A sensitive file, a link, a binary, an oversized file and anything Relay's redaction cannot classify are not in it. Neither are two files whose names differ only by case, nor a file whose name itself holds a known secret. Uncommitted source goes only if your approval says `--with-uncommitted`.
- **What looks like a secret is masked first**, with the lines kept where they were. That is best effort.
- **`--dry-run`** says what would be given and what would be left out and why, and sends, writes and charges nothing.
- **Its reply is only ever a proposal.** Each claim is recorded only if Relay finds the lines it cites, in a file that call was given. The model can read and search the package and can do nothing else: it has no tool that writes or runs anything. A file can still mislead it into a wrong claim.
- **There is no container around the model's run.** It is held by the `claude` command's own tool list and settings, which `relay doctor` tests. The package, which holds only what may be shown, is what does not depend on that.
- **If the command is interrupted:** a call cut off before its reply was recorded is counted against the allowance, marked as one nobody knows the end of, and never made again by itself. A reply that was recorded is applied by the next `relay ingest discover`, or by `relay ingest discover --finish`, which makes no call.
- Its cost is in `relay ingest status`, `relay costs`, the dashboard and the project's budget, once in each.

- **Each claim says what it is a claim about:** what the code does, or what a document says is intended. Where a design says one thing and the code does another, both are recorded, and the one contradicts the other.

`relay ingest architecture` shows what has been recorded of the architecture, by directory: what the code does, what documents intend, and claims that did not say which, each with its citations, what disputes it, what it depends on, and where it came from. It ends with what was not covered: what the run did not list, and for each call what it was supplied and what was left out. A file supplied to a call was available to the model; nothing records that it was read.

### Behaviour

`relay ingest discover --stage behaviour` asks a model what the software does that can be seen from outside it. It is a call like the architecture call: the same approval, the same allowance, the same package of what may be shown, the same accounting. It runs as the Behaviour Archaeologist, whose agent definition is `alf-atdd-developer`.

```console
relay ingest discover --stage behaviour --dry-run
relay ingest discover --stage behaviour --scope billing
relay ingest behaviours
relay ingest behaviours --conflicts
```

A behaviour is written in parts: a stimulus, preconditions, outcomes and failure modes. Each part rests on claims, and how the part is known comes from those claims, never from what anyone said of it:

- **inferred**: a claim under it cites lines that exist in source or in a test, whatever status its author gave it. It means only that. Relay does not check that the part follows from the lines.
- **a document says**: the only claims under it cite documentation.
- **recorded, with no qualifying source or test citation**: there are claims under it, and none cites source, a test or a document in support.
- **nothing recorded under it**: no claim stands under it, perhaps because the one it named was refused.

**Nothing is run by this.** Nothing is observed, and every view says so. A test in the checkout says what its author expected; nobody ran it. What is intended is not said either: a document saying something is shown as a document saying it, and waits for your word.

Where the code is inferred to do one thing and a document says another, and the proposer related the two, the part shows **a document says otherwise**, with both statements and their citations. `--conflicts` lists only those behaviours. `--disputed` lists every behaviour touched by any recorded contradiction. `--capability Pricing` lists those of one capability. Under each part the list prints every claim it rests on, what its author asserted, and the citations that earned the part its state. A contradiction is what a proposer reported: Relay checked that the cited lines exist, and not that they disagree.

`relay ingest behaviours` ends with what was looked at, by component. A component is a path as a behaviour declared it, and the list starts from the top-level directories of the run. For each it says which behaviour calls were admitted with files of it, how many, and whether they were supplied: yes, no, or not known. A call admitted with no file of a component supplied none of it, whatever else it was given. A behaviour declared for `.` is of the whole checkout, which is listed apart from the files at the top of the checkout. The list ends with what the run itself covers and what it did not list. A call still under way, and one whose reply is recorded and not yet applied, are shown as that. What a call received and what it proposed are counted apart: a call given only documents may propose a behaviour for `billing`, and is then listed under both.

You can hand behaviours in yourself with `relay ingest claims propose FILE`, in a file whose `schema` is `relay.ingest.proposal/2`, with `behaviours` beside `claims`. A part's `rests_on` names claims of the same file by `{"key": ...}` or recorded claims of the run by `{"claim": ...}`. A behaviour that says how it is known (`observed`, `inferred`, and so on) is refused: that is derived. A `relay.ingest.proposal/1` file is read as before, and its receipt says so if it carried behaviours.

The stage is said with `--stage`: `relay ingest discover behaviour`, with the word alone, is refused and does nothing. If a new version of Relay renders a run's claims otherwise than the version that recorded them, the next command that publishes `claims.md` records a new claims revision for the new rendering and writes that; nothing of the claims changes, and a file you edited is still kept.

If an earlier command left a reply paid for and not applied, the next `discover` applies it and makes no call, whichever stage either was. `--dry-run` never does this.

### Running the project's own tests

`relay ingest verify` runs a command of the project's, such as its test suite, and records what happened. It is the first thing in ingest that executes anything of the repository, and it calls no model.

```console
relay ingest verify propose                 # by rule, from the commit's manifests
relay ingest verify propose --in billing -- python -m unittest discover -s tests
relay ingest verify                         # what is proposed, granted and run
relay ingest verify export                  # what a command would be given to read
relay ingest verify allow COMMAND --timeout 120
relay ingest verify run COMMAND
relay ingest verify show EXECUTION
```

- **A command is a program and its arguments, never a shell line,** run in a directory of the checkout. What follows `--` is taken word for word.
- **Relay proposes by rule** from manifests as the run's commit has them: `python -m unittest`, `python -m pytest`, `npm test`, `go test ./...`, `cargo test`, `make test`. An uncommitted manifest proposes nothing. Anything else, propose yourself.
- **Nothing runs without your grant.** `verify allow` shows what the command could read and how it would be held, then asks for the passphrase. A grant is of one command, one export, one image and one time limit, for a number of executions (`--runs`, default 3), for some days (`--days`, default 7). `verify disallow` withdraws it; an execution already admitted runs to its end.
- **It runs against the run's commit, exported,** never your working tree. The export holds the files the run listed, as committed, without anything matching the sensitive-file rules, submodules, or links that lead outside it. A granted command can read and print every exported file. `verify export` lists what is left out, and what the run did not list, whose number is not known.
- **How it is held:** a container on this machine from the installation's pinned image, with no network, a read-only root, the export mounted read-only, no capabilities, a user of its own, and limits on memory, processes and CPU. None of this machine's environment or credentials is given to it. Docker keeps no log of its output.
- **The time limit cannot be defeated by the command.** It runs inside the process namespace of a second container that only sleeps; when that ends, the kernel ends the command, whether or not Relay is still running. The limit is at most 300 seconds.
- **Before it starts, Relay asks the engine what it created** and compares that with the grant, value for value. Any difference, and nothing is started.
- **What this does not protect against:** the container shares this machine's kernel. A fault in the kernel or in Docker is outside what Relay defends.

What is recorded of an execution keeps facts apart from what is made of them:

- **Facts:** whether it was launched, how the engine says it ended (exited, killed for memory, its time ran out), the exit code, how long it had, and the policy the engine reported.
- **Output:** each stream's size and digest, and its text only if the stream ended, masked first wherever Relay knows a value to be secret. A command stopped at its deadline shows no output.
- **The runner's report:** counts, where exactly one summary of `unittest`'s or `pytest`'s was recognised in output that is complete and kept whole. Otherwise "not established", which is not zero. Long output, whose middle is not kept, gives no report.
- **Signs of the sandbox:** lines that suggest it failed for want of a network, a writable file system or an installed package.

The outcome shown is derived from those: `passed`; `passed, and ran no tests`; `passed, output incomplete`; `tests failed, by the runner's report`; `failed`; `failed, with signs of the sandbox`; `killed for memory`; `stopped at its deadline`; `did not start`; `not known`. Running a command again makes a second execution; where two comparable ones differ in exit or counts, the command is shown as inconsistent.

**No dependencies are installed.** A suite that needs packages the image lacks will fail with signs of the sandbox. That is the common case, and it is recorded as that and not as a defect of the project.

**No behaviour becomes observed by this.** An execution is a record that a command exited as it did, in that image, at that commit, with no network.

`relay ingest verify run` exits `0` where the command ran to an exit, whatever it showed, `3` where there is no grant in force, and `4` where it did not start, was stopped, or its end is not known. The end of an execution is recorded before its containers and its export are removed. If a command's caller died, or something could not be removed, `relay ingest verify recover` records what the engine holds, removes what was left, and says cleanup is owed until it is gone; `relay doctor` reports such executions, with the command that recovers each run, and repairs nothing. If Docker cannot be asked how a started command ended, or the command is still running when its output stops being read, the execution is left unsettled: only the size and digest of what was read are shown, and `verify recover` settles it, once, when Docker can say how it ended.

### Review by a counterpart

`relay ingest review` has claims reviewed by another model, in rounds. It is a call to a model, held to the same approval, allowance and accounting as `discover`.

```console
relay ingest allow codex                  # yours: the project's source may go to Codex
relay ingest review                       # by rule: disputed claims, behaviour outcomes, architecture
relay ingest review --claim CLAIM --with codex
relay ingest reviews
relay ingest review respond REVIEW response.json --send-to codex
relay ingest review round REVIEW
relay ingest review retry REVIEW
relay ingest review escalate REVIEW
```

- **What the reviewer is given:** each claim's statement, and the lines it cites, numbered, inside the request. No files, not what its author asserted of it, not who that was, and no other claim. A file over 64 KiB is given as windows around the cited lines. A request is at most 512 KiB.
- **What it replies:** `accept`, `challenge` or `request_information` for each claim. A challenge must cite counterevidence, which Relay checks against the lines that round supplied; one that cites nothing found there is not taken.
- **What a claim is sent on:** only if everything that went into it may be given to that reviewer under your approval. A claim from a call that was given uncommitted files is not sent to a reviewer whose approval leaves them out, even if it cites only committed ones. A claim with no citation is never reviewed.
- **A person's words go nowhere unless you say so.** A claim you handed in is sent only with `--send-authored`; a response only with `--send-to PROVIDER`. A designation is for one provider: if a round is retried by the other, say `--send-authored` again or the claim is not sent. A reviewer's own words about designated text do not go to the other provider either.
- **Who reviews** follows how the run was made:

  | `--collaboration` | Reviewer |
  | --- | --- |
  | `claude` | Claude, in a separate session that sees only the above |
  | `auto` | Codex if it can be had; otherwise Claude, and the review says so |
  | `claude,codex` | Codex. If it cannot be had, the review is blocked (exit `3`) and nothing is done in its place |

  `counterpart.ingest: required` in the installation's settings requires Codex for every run. `--with codex` gets Codex or says why not; `--with claude` is refused where Codex is required.
- **If a Codex review was launched and failed,** nothing falls back by itself. The round stays owed; `review retry REVIEW` tries it again, and `--with claude` hands it to Claude where Codex is not required. After three attempts with no usable reply the round is not reviewed, and the review ends as that. If your approval narrows between rounds, a later round sends nothing that was said of evidence the reviewer may no longer be given.
- **A response** is a JSON file with `"schema": "relay.ingest.response/1"`, the `review`, and `responses`: for each open item, `{"item": ..., "kind": "rebut" | "inform" | "concede", "statement": ..., "evidence": [...]}`. A rebuttal, and information, must cite lines (`{"path": ..., "lines": [first, last]}`), and Relay checks they exist. A concession may name a `successor`: a recorded claim that proposes to supersede the conceded one. `review round` then puts the response to the reviewer.
- **Conceding accepts nothing.** The challenged claim keeps the evidence cited against it. A better claim is another claim, with a verdict of its own.
- **The limit is two rounds** (`--rounds`, at most three). **Reaching it is never acceptance:** what is still open is escalated, each item to one question for you. `review escalate` does the same earlier.

A claim's standing is shown beside its own status, never in place of it: `accepted by a reviewer`, `challenged`, `information requested`, `escalated`, `not reviewed` (with why), and by whom: another provider, or the same provider in an independent session. Two models agreeing verifies nothing.

Codex is used only through its own login, and never where `OPENAI_API_KEY` or `CODEX_API_KEY` is set. Its calls have no price Relay can cite: they count against the run's calls and are shown as of unknown cost.

### Questions for you

```console
relay ingest questions derive      # make the questions that follow from what is recorded
relay ingest questions
relay ingest ask "Which rate is charged?" --about CLAIM
relay ingest answer QUESTION --text "The document is right." --intended CLAIM
relay ingest answer QUESTION --defer
```

- **A question is asked only of something recorded and unresolved:** a part of a behaviour where a document says otherwise than what the code is inferred to do; a claim that is disputed or was asserted unknown; a reviewer's challenge that was escalated. One question a subject.
- **An answer is yours,** given with the passphrase: `--text`, `--defer`, `--unknown` or `--not-applicable`. Answering again makes a new revision of the decision; the earlier ones are kept, and the latest is the one in force.
- **An answer is not evidence of what the code does.** It changes no claim and is kept apart from claims and their evidence.
- **`--intended CLAIM`** says which of the claims in a conflict states the rule you mean. The part of the behaviour then shows what is intended, by your decision. Where that is not what the code is inferred to do, it shows **for investigation**, with both claims and their evidence. Intent is decided once for a part, so two answers cannot give it two rules.
- **Answering an escalated challenge** closes the question. It does not make the claim accepted by a reviewer. `relay ingest review --claim CLAIM --informed-by DECISION` takes your answer to a reviewer, in a new review.

Ingest's questions are listed by `relay ingest questions`. They are not in `relay inbox`.

### Challenging a claim

```console
relay challenge CLAIM --because "It adds VAT twice." --cite billing/vat.py:2-2 \
    --investigate "Whether VAT is added twice." --settled-by "A test that shows it." \
    [--provider codex] [--run RUN] [--version N]
relay challenges [--open]
relay challenge investigate CHALLENGE
relay challenge resolve CHALLENGE --uphold | --dismiss | --acknowledge [--text "Why."]
```

- **A challenge is yours,** given with the passphrase, and names all four things a challenge must: the claim, your counterevidence (at least one `--cite PATH:FIRST-LAST`, checked against the run's snapshot), what is to be investigated, and what would settle it. The claim is one of the accepted theory's run, of `--run RUN`, or as theory version `--version N` shows it; the dashboard's claim page gives the command with the run and version it shows, so the receipt names the occurrence you selected. Without `--version`, the accepted version is named only where it shows the claim, as the preview said; a claim added to its run since is of the run alone. A claim a refresh replaced is refused: challenge the claim that replaced it.
- **While it is open,** the claim is in dispute: no `verified` gate that rests on it holds, whether it is under an outcome or is the interface or dependency the component's gates rest on. Several challenges of one claim are independent; resolving one resolves no other.
- **A challenge follows the claim** through every refresh that carries it, whenever it was made.
- **`--provider codex`** puts it to a counterpart once it is recorded: a review of the claim, given your words and the lines on both sides. It is sent whole or not at all: where the claim, a cited file or your words may not be given to that provider (an uncommitted file under an approval of committed source, say), nothing is sent and the investigation is owed, saying which approval it needs. A required provider that cannot be had leaves it owed too, and makes no review. `relay challenge investigate` tries again, or retries the review already bound to it, always to the counterpart you named: every attempt is checked as it is admitted, `relay ingest review retry` included, so whoever runs it cannot send your words elsewhere, and a challenge resolved since the attempt was prepared sends nothing. A reply that gives no verdict of the challenged claim settles nothing, and the investigation stays bound for `relay challenge investigate` to try again; after three such replies it is **not reviewed**. An investigation is **owed**, **bound** to a review with no verdict yet, **answered** by the reviewer's verdict of the claim, or **not reviewed**. A verdict resolves nothing.
- **Resolution is yours, with the passphrase,** and of the challenge as you were shown it: `--uphold` rejects the claim, which then earns nothing and is given to the next reanalysis of its component to be replaced; `--dismiss` leaves the claim as it was; `--acknowledge` leaves it standing with the disagreement kept beside it. Nothing accepts a claim into evidence but the lines it cites (D-40).
- **A theory version never changes.** A challenge opened or resolved after a version was built is shown beside it, as since, by `relay ingest readiness` and the dashboard, with what it would do: an open challenge of a claim a component's gates rest on says that `verified` would not hold for it; `relay ingest publish` of the same run then makes a new version. One resolved while a version is being built makes that version superseded, and publishing again builds it with the challenge.
- `relay doctor` reports investigations that are owed or under way, with the command that moves each.

### Asking how something works

```console
relay explain "How is VAT added?" [--scope billing]...
relay explain --history
relay explain --show EXPLANATION
```

- **It is one call to the Interpreter, through your Claude login,** and a paid one on your plan. With `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, `CLAUDE_CODE_USE_BEDROCK` or `CLAUDE_CODE_USE_VERTEX` set, which could bill it beyond a subscription, it is refused and nothing is sent. It reads the accepted theory version, and only the components you name (all of them, without `--scope`). Its only tool is `understanding`; any other is refused, and the refusal is counted.
- **Nothing is shown as it arrives.** The answer must name, for each sentence, the claims it rests on. Relay checks each against what it included in the responses it built in that call, and strikes one it did not include. A sentence that names no included claim is shown as **not from the theory**. Whether a sentence follows from its claims is **never checked**.
- **An answer not in the form asked for**, or one larger than 64 KiB once checked, is shown masked and at most 64 KiB, marked unchecked. A claim named by anything but its identity is kept as none.
- **Held to its scope:** a claim in a named component is given without its citations of files outside the scope, which are counted; a component that may not be named to Claude is refused before anything is sent.
- **It is prepared under the approval for `claude` as it stands,** and its call is made only while that same approval is in force: one changed or withdrawn meanwhile sends nothing and draws nothing from the budget.
- **It is kept** (the question, the checked answer, the version and scope), and changes nothing: it is never a claim or evidence. It is on record as asked before the call is made, so one whose call is lost stays in `--history`. What is kept is masked and at most 64 KiB as stored. The call's own record keeps its cost and use, and not the reply's words. It counts the claims it included, which are kept as their own record. Shown again, it is held to everything its call was given (the components its briefing named, each page, and the files the claims' authors were given), read from the record of its conversation; one whose supplies are not on record is withheld: where any of that may no longer be given (uncommitted source after a committed-only approval, say), or after the approval for `claude` was withdrawn, it is withheld, question and all.
- Exit `2` with no accepted theory or an unknown component, `3` with no approval for `claude`, `4` where the answer could not be checked.

### Starting from a behaviour

```console
relay session --behaviour BEHAVIOUR --version 3
```

The dashboard's behaviour page gives this command. The session's first turn reads the version you selected; each later turn reads the version accepted when it begins, is bound to it before it is told anything, and is told whether the behaviour is unchanged, revised or absent there, also when it continues the provider's session rather than starting a new one. An analysis recorded in it keeps the behaviour and version selected and the versions actually read, whatever could be given; `relay feature start --analysis N` keeps both in the feature's origin, and its receipt says them.

### The theory, and whether a component is ready

```console
relay ingest publish               # build a theory of the project from the run, and accept it if it may be
relay ingest handoff-check         # look at what maintenance work needs; changes nothing
relay ingest readiness [--component billing]
relay ingest answer QUESTION --text "Known, and tolerable." --accept-limitation
```

- **A theory is a version of what Relay holds of the project,** from one run: its claims with their citations, its behaviours, its questions and your decisions, what reviewers said, what the project's commands did, and readiness as it was assessed. A version never changes. `relay ingest publish` with nothing changed gives you the same version again.
- **It is published even when partial.** What is missing is in it, under "not known". It says that nothing in it was observed by running a behaviour, and that a reviewer's acceptance verifies nothing.
- **It becomes the project's accepted theory only where** the run is of the project's trunk, the remote's trunk is at the run's commit when Relay looks, and nothing it was built from changed meanwhile. Otherwise it is kept as what it was (not of the trunk, trunk not established, superseded, failed), the reasons are printed, the accepted theory stays as it was, and the command exits `8`. A failed candidate keeps only why, as a short code; the details printed, which may name paths, are not kept.
- **Publishing the same inputs again gives the same version.** If another run's version has been accepted since, the command says both: which version these inputs made, and which is accepted now, and exits `8`.
- **Two files are written** in `.relay/knowledge/` of the checkout the accepted run is of, wherever you run the command: `theory.json` and `overview.md`, always of the version that is accepted now. If you have edited one, yours is kept and Relay says so. A version that holds a value now known to be secret is not written.
- **Readiness is by component,** a top-level directory or one a behaviour was declared for. There is no grade for the repository. Each level is a list of gates, and each gate says whether it holds, what it rests on, and why not.
  - **discovered:** the run listed it whole, and an interface, a dependency and a behaviour's outcome are recorded with citations that support them, into source or a test.
  - **verified:** discovered, and a command run in it has two executions that qualify and agree (a baseline), its latest execution still qualifies, the lines its outcomes cite were in what that command was run against, and nothing of it is in dispute or for investigation. An execution qualifies if it exited, its output is complete, its runner's report was read, and at least one test ran that was not skipped.
  - **maintenance ready:** verified, a handoff check established the workspace, the worker route and the gates, an integration by this installation was acknowledged by the trunk's remote, and no question holds it up.
- **A baseline that fails the same way each time** makes a question for you. Answering it with `--accept-limitation` accepts that failure, as shown, as a known limitation. Any other answer leaves the component not verified. A different failure is another question.
- **No ingested project is maintenance ready before its first feature has been integrated through Relay.** The handoff check commits nothing and pushes nothing, so it cannot show that this installation may push to the trunk. Only an acknowledged push does.
- **An assessment says when it was made.** `relay ingest readiness` prints it as assessed, and then whether it still applies now: the trunk is still at its commit, its handoff check is in time (a day) and is the latest, the configuration is unchanged, the worker route is there. Each is yes, no or not known.

### What the Interpreter is given of it

In `relay session`, the Interpreter is given the accepted theory: a summary when a session starts afresh, and the rest in pages when it asks (`understanding`), a component at a time: readiness, what holds it up, claims with their citations, behaviours, the baseline.

- **Everything it is given is held to the approval for `claude`, as it is at that moment** (`relay ingest allow claude`). A claim is given only if every file it cites, and every file its author was given, may be given now. With no approval in force, it is given the version and nothing else. What is left out is counted, with the reason.
- **Your words and a reviewer's are not given:** a question is its identity, what it is about and its state. A claim a person handed in is given as its identity. You can tell the Interpreter the rest yourself. Its `ledger` tool gives no payload of an ingest event.
- **A turn reads one version.** A theory accepted while a turn is under way is read by the next turn.
- **An analysis, a note or an action the Interpreter prepares records what its conversation had been given,** including what it was given of another conversation's writing. A feature started with `--analysis N` keeps that record, and says which version its problem was written from and whether a newer one is accepted.
- **If the approval is narrowed afterwards,** the provider's session is not continued. A new one is briefed from Relay's record, and an analysis, a note, a prepared action, a feature's problem, what you confirmed of such an action, or an earlier reply that drew on what may no longer be given appears as its identity, marked withheld. A feature you started with your own words is yours, whatever they say. The feature's own work is untouched: its workers are given the problem you approved. What a provider was already given stays with that provider.

### Keeping the theory up to date

```console
relay ingest refresh                       # from the accepted theory to what is checked out now
relay ingest refresh --dry-run             # what it would find, and nothing written
relay ingest refresh --since COMMIT        # from an earlier accepted version: for comparison only
relay ingest refresh --scope billing       # reanalyse no more than this
relay ingest refresh --resume RUN          # go on from where it stopped
relay ingest refresh --resume RUN --retry OPERATION
relay ingest refresh --resume RUN --publish-partial
relay ingest refresh --resume RUN --reconcile
relay ingest refresh --full                # reanalyse everything, even with nothing changed
```

- **A refresh is a new run of the checkout that knows which theory version it refreshes.** It compares the two snapshots from Git's objects, with renames, down to the lines a claim cites, each line with its own bytes. A citation is carried where the same lines are there, at their new place; otherwise it is stale, and kept as history of the snapshot where it was last checked. A file the new run did not list, because a limit or a gap left it out, is not taken to be deleted: what cites it is of unknown impact, and the next refresh compares it again. A file the baseline did not list and the new run does is newly listed, which is not a change, unless Git says it changed between the two commits. A file neither run could list stays of unknown impact.
- **`--full` and `--scope` are recorded when the refresh begins,** and its plan is made from them, whichever command walks it later. A scope inside a component, such as `billing/vat`, is what of that component is reanalysed.
- **Stale and doubtful knowledge is marked before anything is reanalysed, and never without a reason.** A claim is stale where evidence it rests on changed or went; of unknown impact where a configuration, manifest, lock, build or CI file of its component changed (at the root: every component), or its author was supplied a file that changed. Both travel along `depends_on` and `refines`. What is outside the change is carried as it was.
- **What a component keeps:** its current claims, behaviours and your decisions, and the project's commands the accepted theory shows. Not its verification or its handoff check: those are of the commit they ran against, and the theory shows where the component was last verified, through every later refresh. Every gate says on which snapshot it was earned. A claim a refresh superseded stays superseded, and a part a refresh changed keeps that change and when it was made. A stale claim earns no evidence level, whatever its own citations say. Where the new snapshot can have no export (two paths that are one name on some file systems, say), the refresh says verification is unavailable there and carries everything else.
- **The refresh then walks a plan:** reanalysis of architecture and of behaviour over what it affected and its recorded neighbours (a change to a root file reanalyses the root's files, not the whole checkout), a review, the project's commands that apply, and publication. Each call is told which earlier claims it may replace, and a behaviour call is given, as targets, the parts that can no longer be shown to hold, and says of each whether it is confirmed, revised or retired. Their words are given only where everything they rest on may be given to that provider, with what is known to be secret masked. Only a claim with evidence at the new snapshot can resolve anything. Nothing is moved by itself. Two replies about one thing are a question for you; two claims of one reply that replace the same claim replace nothing. A question a revision reopens stays open until it is answered after the revision.
- **It stops, with exit `3`, for what only you can give:** an approval, the allowance, a grant, a decision. It also waits, with exit `3`, while a review has no verdict on its first round or a command's execution has not ended: `relay ingest discover --finish` or `relay ingest verify recover` settles them. `--resume` goes on from there and never makes a call or spends a grant twice. A call that gave nothing usable keeps its charge; `--retry` makes a new attempt, and `--publish-partial` publishes what is known, with the rest listed as not known.
- **Publication is as `relay ingest publish` does it:** the checkout's `.relay/knowledge` files are written, and the exit is `0` only where the refresh's version is the one accepted now, otherwise `8`.
- **If another version was accepted while the refresh ran,** its theory is not accepted (`baseline displaced`). `--reconcile` refreshes the same snapshot again from the version accepted now, so that your later word is what is carried. It is pinned as the displaced run was, uncommitted files and limits included, for the displaced run's project whatever else is named, and refuses if the checkout is no longer that snapshot. A refresh `--since` an older version is a theory for comparison and is never accepted.
- **When the trunk moves,** `relay ingest readiness` and the Interpreter say what the accepted theory would hold stale at the trunk as observed, before any refresh. The Interpreter is told of each claim whether it is stale or in doubt and since which snapshot, which citations are history, and which review standing is of an earlier snapshot. A turn in `relay session` keeps the trunk it observed first. A changed path is named only where it may be given.
- **`relay ingest .` on a project with an accepted theory** makes a fresh run, changes nothing of the theory, and says that `relay ingest refresh` brings it up to date (D-36).

### When ingestion is interrupted

```console
relay ingest discover --stage behaviour --request-id REQUEST   # the same request, sent again
relay ingest discover --stage behaviour --again                # another attempt of a discovery already done
relay ingest discover --scope web --retry CALL                 # one more attempt at what CALL attempted
relay ingest release CALL                                      # you say a call's provider has ended
relay ingest abandon RUN                                       # end a run that made no accepted theory
relay ingest resume RUN                                        # finish publishing, then go on with what is owed
```

- **Each discovery you ask for is an operation of its run,** known by its stage and what it covers, for as long as the run lasts. Each call is an attempt at it. Asked for again once it is done, it gives the receipt of the call that did it and makes no call; `--again` makes another attempt.
- **Every `discover`, `review` (a new review, a round or a retry) and `verify run` prints `request <id>` before it does anything.** Sent again with `--request-id <id>`, it gives what that request came to and makes nothing more: the call, review or execution that fulfilled it, and the exit that one earned. A request refused for want of allowance is fulfilled by the next attempt at the same discovery, whoever makes it; sent again before that, it makes the attempt it asked for. A request is held to what it asked: sent again for another run, stage, scope, claim, review or command, or used before for another kind of request, it is refused before anything is recovered or made. Sending it again needs no checkout: a verification shows the execution it made from the record. A `discover` sent with `--request-id` that finds another call's reply waiting on the run applies that reply, says so on standard error, and is still made as it asked. A `review round` or `review retry` sent again exits as the attempt it made ended, whatever later attempts came to.
- **A review asked for as one was before is that review.** The same claims, reviewer, number of rounds, decision and designation give the latest review made of them, blocked or not, and make nothing; `--again` makes another. The request that asked is bound to the review it was given, a blocked one included, so that sent again it is that review.
- **A reply may be kept without effect.** Where its call no longer had the right to record anything (its lease ran out before the reply was made durable, a refresh carried the run past it, or the run was abandoned), the reply is kept as the attempt's evidence and records nothing. Only `--retry CALL` makes another attempt at it, and only of the call that is that operation's current attempt; any other is refused, naming which is. The retry names the same run, stage and `--scope`s as the call it retries: the command printed when a reply is kept says all of them, and a retry that asks for another selection is refused, leaving nothing owed behind it. A reply written by a command that had already lost its call is kept apart, once, and does nothing.
- **A call whose host is gone holds its run up** (D-43). A run has at most one provider at a time, so until a call's provider is known to have ended, the run admits no other call. `relay ingest discover --finish`, on the host the call was made on, looks for it again. If that host is gone for good, `relay ingest release CALL`, with your passphrase, records that you say its provider has ended: it ends nothing and counts no cost as known, and only an uncertain call past its deadline can be released. The record keeps your word apart from an observed end.
- **`relay ingest abandon RUN`** is an operator's command, refused for a run whose theory is accepted. Every operation of the run is abandoned, and no call is admitted for it, no reply applied to it and no theory of it accepted again. What it cost is still counted, and what it left is still recovered and cleaned up.
- **`relay ingest resume RUN` goes on with what is owed.** Once the run is published, it continues the first discovery that was asked for and not done: one refused for want of allowance or a budget, or one whose last attempt gave nothing usable. A reply kept without effect is not continued: that is `--retry`'s.
- **After an upgrade,** a discovery call made by an earlier Relay whose end is uncertain keeps its discovery bound: nothing continues it until its provider is seen to end or is released, and then only `--retry CALL`. A discovery that was asked for and never attempted, whose files the upgrade cannot read back with certainty (a selection of more than one path), is set aside, and nothing is sent for it: ask for it again with `discover --scope`. One whose request recorded the list of paths it asked for is owed again, under that list. A discovery whose key the upgrade found to be another selection's is set aside, with its attempts kept. A call an earlier Relay marked uncertain can be released like any other, though it carries no token.
- **A call a refresh asked for is the refresh's.** One kept without effect is tried again with `relay ingest refresh --resume RUN --retry OPERATION`, which binds the new attempt to the plan; `discover --retry` of it is refused, naming that command. Work a refresh skipped with `--publish-partial` stays skipped: a reply to it, a review's included, records nothing, and a command still on its way does not reopen it. A refresh supersedes only the accepted run's discoveries that lie wholly within what its plan asks a model for (the root component is the root's files), and a discovery of the whole run only where the refresh is `--full` without `--scope` (or with `--scope .`). A `--full` refresh with no bound supersedes every one. A discovery asked for with a glob is superseded where every file of the run it selects is reanalysed. A refresh's retry of a call keeps that call as the plan's own: it is not retried apart, even before the new attempt is made. A command's execution that a skipped refresh operation asked for is shown with its result, and does not count towards a baseline.
- **What no model was given is said.** `relay ingest status` and the run's report list, by component, the files left out of what any applied call was given and why (sensitive, too large, a limit), the parts of the checkout the run could not list, and the discoveries still owed.
- **A command run in the sandbox has deadlines.** A reservation is admitted within ten minutes of being made, or it ends without being launched. Once admitted, its lease covers setting up, the command's own time limit and collecting what it left. A start that would come after the lease, of the timer or of the command itself, is not issued, and the command's own start is held to what this process counts is left of the lease, less five seconds, at the moment it is issued, counted from before the database was asked what was left; the run ends as not launched, and cleanup is owed where its container may have been made. `relay ingest verify recover` settles one whose command is gone. Nothing is reserved or admitted for an abandoned run.
- **A call made on another host is left alone until its deadline,** whatever this host sees of its lock: only then is it recovered as uncertain.

`relay doctor` reports each of these, and does nothing about them: calls whose provider's end is not known, on another host or this one, with what looks for them or releases them; replies recorded and not yet applied, with `relay ingest discover --finish`; replies written after their call was lost; refresh runs left pinned before their carry, and refreshes stopped with work owed, with `relay ingest refresh --resume RUN`; and discoveries owed, with `relay ingest resume RUN` or the whole `relay ingest discover … --retry CALL` that retries that one (a call a refresh asked for is reported with its refresh's command only).

**Events.** In `relay ledger`, `ingest.requested` is a run first recorded, and `ingest.failed` a run abandoned, which is the only thing that emits it. `ingest.inventory_completed` is the inventory completed (section 9 of the specification calls it `ingest.inventory.completed`). `ingest.completed` is the run's files published. `ingest.theory.published` is a theory accepted as the project's, and `ingest.theory.not_accepted` one that was not. `ingest.readiness.assessed`, as a theory is accepted, carries its identity and the digest of its assessment, not the assessment. `ingest.call_released` is your release of a call. `relay ingest forget` emits `ingest.forgotten`, and `ingest.claims_availability_changed` where claims cited what it removed, and nothing more.

Exit codes add `3`, something of yours to decide is missing, and `6`, the allowance or a budget is used up.

| Command | What it does |
| --- | --- |
| `relay ingest status [--run RUN]` | How a run stands: its inventory; the theory accepted now and what this run published; readiness by component as assessed, and that it no longer applies where status saw the trunk move or its handoff check is out of time or no longer the latest; what holds it up, of this run; each command's baseline, as the run's executions stand now; publishing, where the run has what no publication of it was built from; spend, observed, estimated and unknown apart; and the one command that comes next, naming the run where it is of one |
| `relay ingest report [--run RUN]` | A run's report, from Relay's store, wherever the checkout is now |
| `relay ingest resume RUN` | Finish publishing an interrupted run, then go on with the first discovery still owed. Refuses if the checkout has moved to another commit |
| `relay ingest abandon RUN` | End a run that made no accepted theory: nothing more is admitted, applied or accepted of it |
| `relay ingest release CALL` | Record that you say the provider of a call whose host is gone has ended, so that its run may go on |
| `relay ingest forget RUN` | Remove the uncommitted file contents a run kept |
| `relay ingest claims [--run RUN] [--status S] [--disputed]` | The claims of a run |
| `relay ingest claims show CLAIM` | One claim, with what it is related to |
| `relay ingest claims publish` | Write `claims.md` again |
| `relay ingest proposals [--run RUN]` | Each proposal handed in, and what was refused |
| `relay ingest architecture [--run RUN]` | The recorded architecture, by directory, and what was not covered |
| `relay ingest discover --stage behaviour` | One call to a model about behaviour |
| `relay ingest discover [--request-id REQUEST \| --retry CALL \| --again]` | The same request again, making no call; another attempt at what a kept call attempted; or another attempt of a discovery already done |
| `relay ingest behaviours [--run RUN] [--capability C] [--conflicts] [--disputed]` | The recorded behaviours, part by part, and what was looked at for each component |
| `relay ingest verify [propose \| export \| allow \| disallow \| run \| show \| recover]` | Propose, grant, run and read a command of the project's, in the sandbox |
| `relay ingest review [round \| retry \| respond \| escalate]`, `relay ingest reviews` | A counterpart's review of claims, in rounds |
| `relay ingest questions [derive]`, `relay ingest ask`, `relay ingest answer` | Questions for the Product Owner, and their decisions |
| `relay ingest publish [--run RUN]` | Build a theory from a run, and accept it if it may be |
| `relay ingest readiness [--component C]` | Readiness by component, as assessed, and whether that still applies |
| `relay ingest handoff-check [--run RUN]` | What maintenance work needs, looked at and recorded. Changes nothing |
| `relay ingest refresh [--since COMMIT] [--scope C] [--dry-run] [--full]` | Bring the accepted theory up to date with what is checked out |
| `relay ingest refresh --resume RUN [--retry OPERATION \| --publish-partial \| --reconcile]` | Go on with a refresh from where it stopped |
| `relay ingest history [--limit N]` | The theory's versions, newest first, and what each refreshed |
| `relay challenge CLAIM …`, `relay challenge resolve`, `relay challenge investigate`, `relay challenges` | The Product Owner's challenges of claims |
| `relay explain "QUESTION" [--scope C]`, `relay explain --history`, `--show` | An explanation from the theory, checked against what Relay included |
| `relay session --behaviour B --version N` | A session started from a behaviour of a version |

Exit codes: `0` the inventory was completed; `2` the command was wrong, or refused; `4` PostgreSQL or the disk failed; `5` `.relay` is not a real directory inside the checkout; `7` the checkout is not at the run's commit; `8` a theory was built and not accepted.

## When something stops

Start with:

```sh
relay doctor
relay status
relay inbox
```

Between them they say what is not running, what work is owed and to whom, and what is waiting for you.

| What you see | What it means | What to do |
|---|---|---|
| `waiting for the control plane (relay up)` | Work only the control plane does: running a test, integrating, a final check | Start `relay up` |
| `waiting for a worker` | No worker of that role is running, or its role has no pass on record | Start the worker; run `relay doctor` |
| A worker starts and launches nothing | No policy stated, or no boundary pass for the installed CLI | `relay doctor` says which |
| A **parked call** in the inbox | A call ended and Relay cannot tell how, or several calls gave nothing usable. Relay will not pay for another without you | `relay retry <handle>` to allow one more, or `relay set-aside <handle>` to leave the work stopped |
| A **refused push** in the inbox | Your Git remote refused Relay's push to the trunk | Put the remote right, then `relay retry <handle> --reason "..."` |
| A **failed final check** in the inbox | The feature's tests did not all pass on the trunk at the end | `relay show <handle>` has what was observed; `relay retry <handle>` runs the check again |
| The board says a worker's lock is not held | Relay can no longer see that worker: its process has ended, or it is cut off from the database. To Relay it is gone, and the control plane picks its work up again. If it was cut off with a call open, that call's result may still arrive, and is kept. It is used if nothing has replaced it and it can still be used: a review cannot, since it was made from a checkout whose grant was taken back, and is done again. Otherwise it is kept as evidence | Start a worker of that role |
| A roadmap **needs a counterpart** in the inbox | A required review could not get one: no counterpart worker running, its calls used up, or its call set aside | `relay show <handle>` says why; `relay retry <handle>`, `relay waive <handle>`, or `relay extend F1 <calls>` then retry |
| `waiting until <time> before it is tried again` in `relay status` | The provider refused the last call for its rate limit or its load, or the call could not be launched: no reply that could be used. Relay waits, longer each time, or until the provider says its window resets | Nothing: it is tried again by itself. After eight in a row it is parked for you |
| A parked call that says `8 calls in a row gave nothing` | The provider kept refusing, or kept failing to launch. None of those calls produced a reply that could be used. A refused call can still report token use and a cost, and `relay costs` keeps whatever was reported | `relay retry <handle>` allows exactly one more call. If that one gives nothing either, you are asked again |
| `cannot launch` under a worker in `relay watch`, or in `relay doctor` | That worker's CLI is missing or silent, or its exact runtime has no boundary pass | `relay doctor` prints the command that puts it right, for the right provider, project and review. The worker checks again by itself every minute |
| `dead letters` in `relay doctor` | A message on a role's queue could not be read, named work it had no business naming, or failed three times. It is kept, with why. The work it announced is still owed, and is announced again | If they keep coming, put right what the latest one names |
| `transport.unreachable` in `relay ledger` | The control plane lost its Redis. `transport.restored` follows when it is back. Nothing owed is lost in between | Start Redis again if it is down: `docker compose up -d` |
| `stopped: the budget of ... is used up` in `relay status`, and a **budget used up** in the inbox | A budget you set has reached a limit. Nothing new starts in its scope | `relay show <handle>` says what was used; `relay budget raise <handle> --calls N` raises it, see Budgets above |
| You want a feature to wait | | `relay pause F1 --reason "..."`, later `relay resume F1` |
| You want a feature gone | It cannot be undone | `relay cancel F1 --reason "..."` |

Every command that decides or sets something prints `request <id>` before it asks for your passphrase. If such a command was interrupted and you do not know whether it took effect, send exactly the same command again with `--request-id <id>`: you get the same answer, and nothing is done twice. `relay requests` lists the requests made from this machine.

`relay prepare` is the exception: it decides nothing, prints a code and takes no `--request-id`. If you lose the code, nothing is lost with it. Only a code you confirm does anything, and one left unconfirmed lapses after an hour. Prepare the action again, or ask in `relay session` what is prepared and not yet confirmed.

`relay ledger` is Relay's whole record, in order. There is no other log: what is not in the ledger did not happen as far as Relay is concerned.

## What Relay does not do yet

- **It has only been run end to end on a very small feature**, on the cheapest model: one story, one behaviour, a few lines of Python. Expect rough edges on anything larger.
- **One provider for the work.** Every role runs on the Claude CLI; Codex only reviews roadmaps, and only if you turn it on.
- **One feature is delivered at a time** in a project. Others wait their turn.
- **Python projects only have been tried.** The container image and the test commands are whatever the agents and you agree, but nothing else has been exercised.
- **Models and spending caps cannot be changed from the command line.** Each role uses `claude-sonnet-5-5` with a cap of two US dollars a call unless the installation's settings say otherwise, and there is no command yet to change those settings. `relay session --model` does choose the session's model.
- **No API.** The dashboard shows and decides nothing; everything is done from the command line.
- **Ingest takes an inventory, records claims, and can ask a model about the architecture, a call at a time.** It has not been run against a real provider. It runs the project's own tests in a sandbox and assesses readiness by component, by rule. A refresh brings an accepted theory up to date when the code changes; it, too, has been run only on stand-ins. There is no way to import a backlog.
- **Not reviewed to completion.** The design and each step were reviewed by a second model in up to three rounds. No step was accepted outright, and the fixes made after each last round have not been reviewed. `docs/consensus/` has the whole exchange and every reservation.
