from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from relay import cli

FAKE = Path(__file__).with_name("fake_claude.py")


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout.strip()


class Project:
    """A Git repository with Relay's agents scripted."""

    def __init__(self, root: Path, queue: Path, capsys: pytest.CaptureFixture[str]) -> None:
        self.root, self.queue, self.capsys = root, queue, capsys
        self.steps = 0

    def write(self, files: dict[str, str]) -> None:
        for path, content in files.items():
            target = self.root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content)

    def commit(self, files: dict[str, str], message: str = "change") -> None:
        self.write(files)
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", message)

    def script(self, *steps: dict[str, Any]) -> None:
        for step in steps:
            self.steps += 1
            (self.queue / f"step-{self.steps:04}.json").write_text(json.dumps(step))

    def relay(self, *arguments: str) -> tuple[int, str]:
        self.capsys.readouterr()
        try:
            cli.main(list(arguments))
            code = 0
        except SystemExit as stop:
            code = stop.code if isinstance(stop.code, int) else 1
            if isinstance(stop.code, str):
                print(stop.code)
        return code, self.capsys.readouterr().out

    def ok(self, *arguments: str) -> str:
        code, out = self.relay(*arguments)
        assert code == 0, out
        return out

    def calls(self) -> list[dict[str, Any]]:
        path = self.queue / "calls.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text().splitlines()]

    def state(self) -> dict[str, Any]:
        return json.loads((self.root / ".relay" / "state.json").read_text())  # type: ignore[no-any-return]

    def status(self) -> str:
        return str(self.state()["feature"]["status"])


@pytest.fixture
def project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> Project:
    root, queue = tmp_path / "project", tmp_path / "queue"
    root.mkdir()
    queue.mkdir()
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.name", "Tester")
    git(root, "config", "user.email", "tester@example.com")
    monkeypatch.chdir(root)
    monkeypatch.setenv("RELAY_CLAUDE", str(FAKE))
    monkeypatch.setenv("FAKE_CLAUDE_QUEUE", str(queue))
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    assert FAKE.stat().st_mode & 0o111 and sys.executable
    return Project(root, queue, capsys)


def roadmap(*titles: str, notes: str = "") -> dict[str, Any]:
    structured: dict[str, Any] = {
        "summary": "A plan.",
        "iterations": [
            {"title": t, "outcome": f"{t} works.", "acceptance_criteria": [f"{t} is right"]}
            for t in titles
        ],
    }
    if notes:
        structured["notes"] = notes
    return {"agent": "alf-user-story-writer", "structured": structured}


def verifier(files: dict[str, str], result: str = "Wrote the tests.") -> dict[str, Any]:
    return {"agent": "alf-atdd-developer", "write": files, "result": result}


def builder(
    files: dict[str, str], result: str = "Implemented it.", delete: list[str] | None = None
) -> dict[str, Any]:
    return {"agent": "alf-atdd-developer", "write": files, "delete": delete or [],
            "result": result}  # fmt: skip
