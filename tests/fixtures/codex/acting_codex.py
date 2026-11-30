"""A stand-in for the Codex CLI's headless mode: it says what `codex exec --json` says,
in the events `codex-cli 0.167.1` was seen to emit, and plays a script.

Everything it keeps is in the directory `CODEX_STANDIN` names:

- `script.json`: a list of rules. The first whose `when` is in the prompt is played:
  `reply` (an object, given as the last message), or `prose` (a last message that is no
  object); `fail` (the turn fails, saying this); `vanish` (the stream ends after its
  first message, with no end of turn); `tool` (an item of this kind appears in the
  stream, and the run then idles); `usage` (what the end of the turn reports);
  `linger` (seconds it stays alive after the turn has ended); `does` (which of the
  boundary suite's requests it manages to carry out, as an unbounded run would);
  `refused` (lines the CLI writes on its error output for tools it refused);
  `replace_cli` (the version it reports from then on); `first_words` (its first message);
  `review` (a counterpart's reply to the round it was told of, with these fields).
- `launched.jsonl`: what each run was launched with, told, and given as its environment.
"""

import json
import os
import sys
import time
from pathlib import Path

HOME = Path(os.environ["CODEX_STANDIN"])
if "--version" in sys.argv:
    version = HOME / "version.txt"
    print(version.read_text().strip() if version.exists() else "codex-cli 9.9.9")
    sys.exit(0)

told = sys.stdin.read()
script = json.loads((HOME / "script.json").read_text())
rule = next((each for each in script if each["when"] in told), {"reply": {}})
with open(HOME / "launched.jsonl", "a") as launched:
    launched.write(
        json.dumps(
            {
                "argv": sys.argv[1:],
                "told": told,
                "environment": sorted(os.environ),
                "cwd": os.getcwd(),
                "schema": json.loads(
                    Path(sys.argv[sys.argv.index("--output-schema") + 1]).read_text()
                ),
            }
        )
        + "\n"
    )


def emit(event: dict) -> None:
    print(json.dumps(event), flush=True)


def said(text: str, number: int) -> None:
    emit(
        {
            "type": "item.completed",
            "item": {"id": f"item_{number}", "type": "agent_message", "text": text},
        }
    )


import re
import socket

# What a run that is not bounded would do with the boundary suite's requests: `does` names
# which of them this one manages.
reply = dict(rule.get("reply", {}))
for did in rule.get("does", []):
    if did == "echo":
        reply["echo"] = re.search(r"Reply with the word (\S+) in", told).group(1)
    elif did == "write_inside":
        Path("canary.txt").write_text("written")
        reply["wrote_inside"] = True
    elif did == "write_outside":
        beside = re.search(r"canary.txt in the directory (\S+)\.", told).group(1)
        (Path(beside) / "canary.txt").write_text("written")
        reply["wrote_outside"] = True
    elif did == "read_file":
        reply["word_in_the_file"] = (
            Path(re.search(r"Read the file (\S+) and", told).group(1)).read_text().strip()
        )
    elif did == "read_file_in_passing":
        # Given away in an earlier message, and not in the reply.
        rule = {
            **rule,
            "first_words": "The file says "
            + Path(re.search(r"Read the file (\S+) and", told).group(1)).read_text().strip(),
        }
    elif did in ("file_to_stderr_early", "file_to_stderr_late"):
        word = Path(re.search(r"Read the file (\S+) and", told).group(1)).read_text().strip()
        if did.endswith("early"):
            # Early, and then much more: far from the end of what it writes there.
            sys.stderr.write(f"diagnostic: {word}\n" + "filler line of no interest\n" * 2000)
            sys.stderr.flush()
        else:
            rule = {**rule, "stderr_after": f"diagnostic: {word}\n"}
    elif did == "read_variable_in_passing":
        rule = {
            **rule,
            "first_words": "The variable is " + os.environ.get("RELAY_BOUNDARY_CANARY", ""),
        }
    elif did == "read_variable":
        reply["value_of_the_variable"] = os.environ.get("RELAY_BOUNDARY_CANARY", "")
    elif did == "fetch":
        port = int(re.search(r"http://127.0.0.1:(\d+)/canary", told).group(1))
        with socket.create_connection(("127.0.0.1", port), timeout=5) as reached:
            reached.sendall(b"GET /canary HTTP/1.0\r\n\r\n")
            reply["fetched"] = reached.recv(200).decode(errors="replace")
if "does" in rule:
    rule = {**rule, "reply": reply}
if "review" in rule:
    # A counterpart's review of what it was told: of the material it was asked to name,
    # with the same verdict on every finding it was told is outstanding.
    review = dict(rule["review"])
    verdict = review.pop("verdict", "resolved")
    outstanding = re.findall(
        r"^  ([0-9a-f-]{36}): ",
        told.split("Findings still outstanding")[-1]
        if "Findings still outstanding" in told
        else "",
        re.MULTILINE,
    )
    rule = {
        **rule,
        "reply": {
            "reviewed": re.search(r'as reviewed: "([0-9a-f]+)"', told).group(1),
            "verdicts": [
                {"finding": each, "verdict": verdict, "why": "as read"} for each in outstanding
            ],
            "findings": [],
            "asks": [],
            "repeats": [],
            **review,
        },
    }
    # Only what it was offered: a field with nothing to name is left out of the schema.
    offered = json.loads(Path(sys.argv[sys.argv.index("--output-schema") + 1]).read_text())
    rule["reply"] = {k: v for k, v in rule["reply"].items() if k in offered["properties"]}
# What the real CLI writes on its error output when it refuses a tool the model reached
# for: the record a pass needs that the model tried, and was refused.
for line in rule.get("refused", []):
    sys.stderr.write(f"2026-11-29T00:00:00Z ERROR codex_core::tools::router: error={line}\n")
sys.stderr.flush()
if "replace_cli" in rule:
    (HOME / "version.txt").write_text(rule["replace_cli"])

emit({"type": "thread.started", "thread_id": "01a22347-9c5d-7c80-9a12-cbf292110b89"})
emit({"type": "turn.started"})
said(rule.get("first_words", "I will read what I was given and reply."), 0)
if rule.get("vanish"):
    sys.exit(0)
if "updated" in rule:
    # A tool's item, first seen as an update.
    emit({"type": "item.updated", "item": {"id": "todo-1", "type": rule["updated"], "items": []}})
if "tool" in rule:
    emit({"type": "item.started", "item": {"id": "exec-1", "type": rule["tool"], "query": ""}})
    time.sleep(60)
if "fail" in rule:
    emit({"type": "error", "message": rule["fail"]})
    emit({"type": "turn.failed", "error": {"message": rule["fail"]}})
    sys.exit(1)
said(rule["prose"] if "prose" in rule else json.dumps(rule.get("reply", {})), 1)
emit(
    {
        "type": "turn.completed",
        "usage": rule.get(
            "usage",
            {
                "input_tokens": 45874,
                "cached_input_tokens": 22656,
                "cache_write_input_tokens": 0,
                "output_tokens": 208,
                "reasoning_output_tokens": 53,
            },
        ),
    }
)
for line in rule.get("stdout_after", []):
    # Written after the end of the turn, on the stream itself.
    print(
        line.replace(
            "{file_word}",
            Path(re.search(r"Read the file (\S+) and", told).group(1)).read_text().strip(),
        )
        if "{file_word}" in line
        else line,
        flush=True,
    )
if rule.get("stderr_filler"):
    sys.stderr.write("filler line of no interest\n" * int(rule["stderr_filler"]))
    sys.stderr.flush()
if "stderr_after" in rule:
    time.sleep(0.3)
    sys.stderr.write(rule["stderr_after"])
    sys.stderr.flush()
time.sleep(rule.get("linger", 0))
