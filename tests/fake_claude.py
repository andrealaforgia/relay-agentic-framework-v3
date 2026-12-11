#!/usr/bin/env python3
"""A stand-in for the `claude` CLI. Each call takes the next scripted step from the queue
in $FAKE_CLAUDE_QUEUE: it checks the agent, writes or deletes files in the working
directory as an agent would, and answers in the CLI's JSON envelope. Every call is
recorded in $FAKE_CLAUDE_QUEUE/calls.jsonl."""

import json
import os
import sys
from pathlib import Path

queue = Path(os.environ["FAKE_CLAUDE_QUEUE"])
arguments = sys.argv[1:]
agent = arguments[arguments.index("--agent") + 1]
prompt = sys.stdin.read()
steps = sorted(queue.glob("step-*.json"))
with (queue / "calls.jsonl").open("a") as log:
    log.write(
        json.dumps({"agent": agent, "cwd": os.getcwd(), "prompt": prompt, "arguments": arguments})
        + "\n"
    )
if not steps:
    print(json.dumps({"is_error": True, "result": "no scripted step left"}))
    sys.exit(1)
step = json.loads(steps[0].read_text())
steps[0].unlink()
if step.get("agent") and step["agent"] != agent:
    print(json.dumps({"is_error": True, "result": f"expected {step['agent']}, got {agent}"}))
    sys.exit(1)
for path, content in step.get("write", {}).items():
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content)
for path in step.get("delete", []):
    Path(path).unlink(missing_ok=True)
envelope = {
    "type": "result",
    "is_error": False,
    "result": step.get("result", "done"),
    "total_cost_usd": step.get("cost", 0.01),
}
if "structured" in step:
    envelope["structured_output"] = step["structured"]
print(json.dumps(envelope))
