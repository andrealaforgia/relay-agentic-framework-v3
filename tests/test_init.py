from __future__ import annotations

import tomllib

import pytest

from conftest import Project, git
from relay.config import propose


@pytest.mark.parametrize(
    ("files", "setup", "test"),
    [
        (["Cargo.toml"], "cargo build --all-targets", "cargo test"),
        (["go.mod"], "", "go test ./..."),
        (["package.json", "package-lock.json"], "npm ci", "npm test"),
        (["package.json", "pnpm-lock.yaml"], "pnpm install --frozen-lockfile", "pnpm test"),
        (["CMakeLists.txt"], "cmake -S . -B build && cmake --build build",
         "ctest --test-dir build --output-on-failure"),
        (["pom.xml"], "", "mvn -q test"),
        (["pyproject.toml", "uv.lock"], "uv sync", "uv run pytest"),
        (["Makefile"], "", "make test"),
    ],
)  # fmt: skip
def test_the_commands_are_proposed_from_the_project(
    files: list[str], setup: str, test: str, project: Project
) -> None:
    project.write({name: "" for name in files})
    assert propose(project.root)[1:] == (setup, test)


def test_init_records_the_commands_and_keeps_its_own_files_out_of_git(project: Project) -> None:
    project.commit({"Makefile": "test:\n\ttrue\n"}, "start")
    out = project.ok("init")
    assert "make test" in out
    config = tomllib.loads((project.root / "relay.toml").read_text())
    assert config["test"] == "make test" and config["trunk"] == "main"
    (project.root / ".relay").mkdir(exist_ok=True)
    (project.root / ".relay" / "x").write_text("x")
    assert ".relay" not in git(project.root, "status", "--porcelain")


def test_init_without_a_recognisable_project_asks_for_the_test_command(project: Project) -> None:
    project.commit({"README": "x"}, "start")
    code, out = project.relay("init")
    assert code != 0 and "--test" in out


def test_commands_before_init_say_what_to_do(project: Project) -> None:
    project.commit({"README": "x"}, "start")
    code, out = project.relay("status")
    assert code != 0 and "relay init" in out
