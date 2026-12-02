# Slice 8: the live, redacted log tail (design)

Provenance: written by Claude (Fable 5.2) on 2026-12-02 for review by Astra (gpt-6.2-astra via Codex). Round one of at most three for this design (D-8). No code of slice 8 exists.

The slice answers specification scenario 13 ("Given a worker is active, the Product Owner may enable a live, redacted stream of authorised log output") and section 18's optional live logs: "on-demand worker and agent tailing, searching and safe export, with secrets redacted".

## What exists

I surveyed both repositories.

**Relay v3 keeps no log.**

- Workers and the control plane print one-line diagnostics to stderr (`processes._say`). Nothing redirects or keeps them.
- A provider's events (it started, it called a tool, a tool answered, it said something, it ended, a limit notice) are parsed as they arrive and seen only in memory. The worker passes no `on_event`. Only the terminal event and the usage are kept, in PostgreSQL.
- A provider's stderr goes to a temporary file; its last 2000 bytes are read only for a run whose end is uncertain.
- The one sanitiser is `terminal.visible`, which makes control characters visible. **Nothing masks a secret.**
- `relay session` streams the Interpreter's text to the terminal that started it. It is not a log and is not changed here.

**The old Relay's tail was a file follower with no redaction.** Each worker's stdout and stderr were appended to `~/.relay/<swarm>/logs/<role>.log`; `relay tail ROLE` and the board followed those files. The lines were the worker's own prints: what it was handling, how long it took, a turn's cost, an error. I keep that behaviour where it is practical: a tail by role, of what a worker is doing now. I do not keep the files.

## Three decisions the design rests on

I recommend these, and will record them in `DECISIONS.md` as delegated decisions.

**D-26. Nothing is captured until the Product Owner enables it, and enabling ends by itself.** `relay logs on` is the Product Owner's action, with their passphrase, for one project and for a stated time, at most a day. Outside that time no worker captures anything, and nothing of a call's stream leaves the worker's memory, as today. This is the scenario's "may enable", read strictly.

**D-27. What is captured is redacted in the worker, before it leaves the process, and redaction is best effort.** No reader, command or dashboard, is trusted to redact. Because no redaction can be complete, the default level captures no text a model or a tool wrote at all.

**D-28. Logs are transport, not record.** They go to a capped Redis stream per project and are gone when it is trimmed or Redis is restarted. Nothing in Relay depends on them. If Redis is away, work goes on and the tail says it has nothing.

## What is built

**S8-1. Two levels of what is authorised.** Chosen when enabling, and said in the preview before the passphrase.

- **`activity`, the default.** What happened, and nothing anyone wrote:
  - a call was admitted and launched, for which work, asking which model;
  - the provider started; a tool was called, by its name only; a tool answered, as succeeded or failed; the model said something, as a count of characters; a limit notice arrived, by its window and status; the call ended, with its outcome and duration;
  - the worker's own diagnostics, which are Relay's words.
- **`text`.** As `activity`, and also, redacted: what the model said; each tool call's input and each tool's output, cut to a stated length; and the tail of the provider's stderr for a call that ended in an error. The preview says plainly that this can show source code, file contents and command output, and that redaction is best effort.

**S8-2. Capture, in the worker.**

- At each call's admission the worker reads whether a tail is enabled for the project, and at which level. It reads again at most every ten seconds during a long call, so turning a tail off takes effect within that.
- If enabled, the worker passes an `on_event` to the provider adapter and wraps its own diagnostics. Each line is built, redacted, and appended to the project's stream with its time, role, worker, call, kind and level.
- Capture can never affect the call: appending is bounded in time, any failure of it is swallowed and counted, and the count is itself a line when Redis returns.
- The Interpreter's session turns are not captured: the person is already reading them.

**S8-3. Redaction, as a pure function with its own tests.** Applied to every line of either level.

- **Values Relay knows are secret:** the value of any variable of the worker's own environment whose name suggests a secret (`TOKEN`, `KEY`, `SECRET`, `PASSWORD`, `PASSPHRASE`, `CREDENTIAL`, `AUTH`), wherever that value appears, if it is eight characters or longer. And `RELAY_DASHBOARD_TOKEN` and the database and Redis URLs by name.
- **Shapes of secrets:** provider and platform token formats (`sk-ant-`, `sk-`, `ghp_`, `github_pat_`, `xox.-`, `AKIA`), JSON Web Tokens, PEM private key blocks, `Authorization` header values, the userinfo of a URL, and the value of an assignment or JSON member whose name suggests a secret.
- **Not masked:** long hexadecimal strings as such. A commit identity is one, and is useful.
- Each mask says what kind of thing was there (`[redacted: token]`), never any part of it.
- Control characters are made visible, as `terminal.visible` does.
- **Its limits are stated where the tail is enabled and where it is read:** a secret of no known shape, in no known variable, written out by a model or a tool, will pass. That is why `text` is not the default.

**S8-4. Reading.**

- `relay logs` prints the lines kept, oldest first. `--follow` stays and prints new ones. `--role`, `--worker`, `--call` narrow it. `--search TEXT` keeps lines containing the text, searched after redaction.
- `relay logs --export FILE` writes the same lines, as they are kept, one JSON object a line. "Safe export" is that the export is of what was already redacted at capture: no export reads anything unredacted, because nothing unredacted is kept.
- `relay logs status` says whether a tail is enabled, at which level, by whom and until when, and how many lines are kept. Anyone may read it.
- The dashboard gains a **Logs** page: the same lines, the same filters, live over server-sent events, behind the dashboard's own access rules. It says, at its head, whether a tail is enabled and until when.

**S8-5. Enabling and its audit.**

- `relay logs on [--level activity|text] [--minutes N]` and `relay logs off`, with a preview and the passphrase, replayed by request identity like every decision.
- The ledger has `logs.enabled` and `logs.disabled` with who, the level and until when. The lines themselves are not on the ledger.
- A tail that runs out is off without anything having to happen.

**S8-6. Bounds.** The stream holds at most 5000 lines per project, trimmed oldest first. A line is at most 2000 characters after redaction, and says when it was cut.

## Steps

1. **Capture and redaction:** the levels, the redaction function, the worker's capture, enabling and its audit, `relay logs` with follow, filters, search and export.
2. **The dashboard's page, scenario 13 by name, and the slice's record.**

Each step test-first and reviewed in at most three rounds.

## What I know is thin

- **Redaction is best effort,** and at `text` level a secret of no known shape will pass.
- **Logs are lost with Redis.** A tail is not evidence of anything, and the ledger is unchanged by it.
- **The control plane's own diagnostics are captured only where it runs work** (red runs, integrations, final checks), not its every print.
- **Up to ten seconds pass before a running call notices a tail was turned on or off.**
- **`relay session` gives its CLI the whole environment.** That is an existing fact the survey found, outside this slice, and I record it here so that it is not lost.

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for the slice 8 design), saying for each finding which step it belongs to.
