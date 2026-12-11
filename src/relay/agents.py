"""The agents: each a call of the `claude` CLI on a published agent definition."""

from __future__ import annotations

import json
import os
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# Each role, the definition it runs on, and the tools it may use.
ROLES: dict[str, tuple[str, str]] = {
    "analyst": ("alf-user-story-writer", "Read,Glob,Grep"),
    "verifier": ("alf-atdd-developer", "Read,Glob,Grep,Edit,Write,Bash"),
    "builder": ("alf-atdd-developer", "Read,Glob,Grep,Edit,Write,Bash"),
}

# Set, any of these would make calls billed outside the CLI's own login.
BILLED = (
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "CLAUDE_CODE_USE_BEDROCK",
    "CLAUDE_CODE_USE_VERTEX",
)


class AgentFailed(Exception):
    pass


@dataclass
class Reply:
    text: str
    data: dict[str, Any] | None
    cost_usd: float
    seconds: float


def call(
    role: str,
    prompt: str,
    cwd: Path,
    *,
    schema: dict[str, Any] | None = None,
    model: str = "",
    timeout: int = 3600,
) -> Reply:
    billed = [name for name in BILLED if os.environ.get(name)]
    if billed:
        raise SystemExit(
            f"refusing to call a model while {', '.join(billed)} is set: unset it, so that "
            "calls go through the Claude CLI's own login"
        )
    definition, tools = ROLES[role]
    command = [
        os.environ.get("RELAY_CLAUDE", "claude"),
        "-p",
        "--output-format", "json",
        "--agent", definition,
        "--allowedTools", tools,
        "--permission-mode", "acceptEdits" if "Write" in tools else "default",
    ]  # fmt: skip
    if schema is not None:
        command += ["--json-schema", json.dumps(schema)]
    if model:
        command += ["--model", model]
    started = time.monotonic()
    try:
        done = subprocess.run(
            command,
            check=False,
            cwd=cwd,
            input=prompt,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        raise AgentFailed(f"the {role} did not finish within {timeout} seconds") from None
    except FileNotFoundError:
        raise SystemExit("the `claude` CLI is not installed, or not on the PATH") from None
    seconds = time.monotonic() - started
    try:
        envelope = json.loads(done.stdout)
    except json.JSONDecodeError:
        detail = (done.stderr or done.stdout).strip()[-2000:]
        raise AgentFailed(f"the {role}'s call failed (exit {done.returncode}): {detail}") from None
    text = str(envelope.get("result") or "")
    if envelope.get("is_error") or done.returncode != 0:
        raise AgentFailed(f"the {role}'s call failed: {text[-2000:] or done.stderr[-2000:]}")
    data = envelope.get("structured_output")
    if schema is not None and not isinstance(data, dict):
        data = _json_in(text)
        if data is None:
            raise AgentFailed(f"the {role} did not answer in the form asked: {text[-1000:]}")
    return Reply(text, data, float(envelope.get("total_cost_usd") or 0), seconds)


def _json_in(text: str) -> dict[str, Any] | None:
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        return None
    try:
        value = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None
