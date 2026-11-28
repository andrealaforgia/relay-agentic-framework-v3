"""A stand-in for the Codex CLI's headless mode: it says what `codex exec --json` says,
in the events `codex-cli 0.167.1` was seen to emit, and plays a script.

Everything it keeps is in the directory `CODEX_STANDIN` names:

- `script.json`: a list of rules. The first whose `when` is in the prompt is played:
  `reply` (an object, given as the last message), or `prose` (a last message that is no
  object); `fail` (the turn fails, saying this); `vanish` (the stream ends after its
  first message, with no end of turn); `tool` (an item of this kind appears in the
  stream, and the run then idles); `usage` (what the end of the turn reports);
  `linger` (seconds it stays alive after the turn has ended).
- `launched.jsonl`: what each run was launched with, told, and given as its environment.
"""

import json
import os
import sys
import time
from pathlib import Path

HOME = Path(os.environ["CODEX_STANDIN"])
if "--version" in sys.argv:
    print(os.environ.get("CODEX_STANDIN_VERSION", "codex-cli 9.9.9"))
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


emit({"type": "thread.started", "thread_id": "01a22347-9c5d-7c80-9a12-cbf292110b89"})
emit({"type": "turn.started"})
said("I will read what I was given and reply.", 0)
if rule.get("vanish"):
    sys.exit(0)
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
time.sleep(rule.get("linger", 0))
