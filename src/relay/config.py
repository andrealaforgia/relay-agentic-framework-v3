"""The project's commands, in `relay.toml`, and how Relay proposes them."""

from __future__ import annotations

import json
import tomllib
from dataclasses import dataclass, fields
from pathlib import Path

FILE = "relay.toml"


@dataclass
class Config:
    test: str
    trunk: str
    setup: str = ""
    timeout: int = 1800
    model: str = ""
    push: bool = False
    remote: str = "origin"

    @classmethod
    def load(cls, root: Path) -> Config:
        path = root / FILE
        if not path.exists():
            raise SystemExit(f"no {FILE} here: run `relay init` first")
        data = tomllib.loads(path.read_text())
        known = {f.name for f in fields(cls)}
        unknown = sorted(set(data) - known)
        if unknown:
            raise SystemExit(f"{FILE}: unknown setting(s): {', '.join(unknown)}")
        if not data.get("test"):
            raise SystemExit(f"{FILE}: `test` is required: the command that runs every test")
        if not data.get("trunk"):
            raise SystemExit(f"{FILE}: `trunk` is required: the branch iterations are merged into")
        return cls(**data)

    def save(self, root: Path) -> None:
        lines = [
            "# Relay: how to build and test this project. See `relay --help`.",
            f"trunk = {json.dumps(self.trunk)}",
            f"test = {json.dumps(self.test)}      # exits 0 when every test passes",
            f"setup = {json.dumps(self.setup)}      # run before the tests in a fresh copy",
            f"timeout = {self.timeout}      # seconds allowed for setup and tests together",
            f"model = {json.dumps(self.model)}      # empty: the Claude CLI's default",
            f"push = {'true' if self.push else 'false'}      # push the trunk after each approval",
            f"remote = {json.dumps(self.remote)}",
        ]
        (root / FILE).write_text("\n".join(lines) + "\n")


def propose(root: Path) -> tuple[str, str, str]:
    """(what was recognised, setup, test) from the files at the repository's root."""

    def has(name: str) -> bool:
        return (root / name).exists()

    if has("Cargo.toml"):
        return "Rust (Cargo)", "cargo build --all-targets", "cargo test"
    if has("go.mod"):
        return "Go", "", "go test ./..."
    if has("package.json"):
        install = "npm ci" if has("package-lock.json") else "npm install"
        if has("pnpm-lock.yaml"):
            install, test = "pnpm install --frozen-lockfile", "pnpm test"
        elif has("yarn.lock"):
            install, test = "yarn install --frozen-lockfile", "yarn test"
        else:
            test = "npm test"
        return "JavaScript or TypeScript", install, test
    if has("CMakeLists.txt"):
        return (
            "C or C++ (CMake)",
            "cmake -S . -B build && cmake --build build",
            "ctest --test-dir build --output-on-failure",
        )
    if has("pom.xml"):
        return "Java (Maven)", "", "mvn -q test"
    if has("build.gradle") or has("build.gradle.kts"):
        return "Java or Kotlin (Gradle)", "", "./gradlew test"
    if has("pyproject.toml") or has("setup.py"):
        if has("uv.lock"):
            return "Python (uv)", "uv sync", "uv run pytest"
        return "Python", "", "python3 -m pytest"
    if has("Makefile"):
        return "Make", "", "make test"
    return "nothing recognised", "", ""
