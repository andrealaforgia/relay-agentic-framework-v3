"""The documentation site cannot say what the CLI does not do: its command reference is
generated from the CLI's own parser and must be current, every command must be in the
reference, and every `relay` command in a shell example must be one the CLI accepts."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import re
import shlex
from pathlib import Path

import pytest

from relay.cli.main import build_parser

WEBSITE = Path(__file__).resolve().parents[2] / "website"
PAGES = WEBSITE / "src" / "content" / "docs"
# Indented too: a block inside a list of steps is an example like any other.
SHELL_BLOCK = re.compile(
    r"^[ \t]*```(?:sh|bash|console)\n(.*?)^[ \t]*```", re.MULTILINE | re.DOTALL
)


def _generator():  # type: ignore[no-untyped-def]
    spec = importlib.util.spec_from_file_location(
        "cli_reference", WEBSITE / "scripts" / "cli_reference.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _pages() -> dict[Path, str]:
    return {page: page.read_text() for page in sorted(PAGES.rglob("*.mdx"))}


def _examples() -> list[tuple[str, str]]:
    found = []
    for page, text in _pages().items():
        for block in SHELL_BLOCK.findall(text):
            for line in block.replace("\\\n", " ").splitlines():
                line = line.strip()
                if line.startswith("relay "):
                    found.append((page.relative_to(PAGES).as_posix(), line))
    return found


def test_the_command_reference_is_what_the_cli_says_now() -> None:
    generator = _generator()
    assert generator.TARGET.read_text() == generator.reference(), (
        "website/src/data/cli.json is out of date: run "
        "`uv run python website/scripts/cli_reference.py`"
    )


def test_every_command_of_the_cli_is_shown_in_the_reference() -> None:
    commands = json.loads(_generator().reference())["commands"]
    leaves = {each["command"] for each in commands if not each["subcommands"]}
    shown = set(re.findall(r'<Command name="([^"]+)" />', "".join(_pages().values())))
    assert leaves - shown == set(), "commands with no section in the reference"
    assert shown - leaves == set(), "the reference shows commands the CLI does not have"


def test_there_are_examples_to_check() -> None:
    assert len(_examples()) > 100


@pytest.mark.parametrize(("page", "line"), _examples())
def test_every_relay_command_in_an_example_is_one_the_cli_takes(page: str, line: str) -> None:
    words = shlex.split(line, comments=True)[1:]
    # As `relay` itself does: what follows `--` in a proposal is the project's command.
    if words[:3] == ["ingest", "verify", "propose"] and "--" in words:
        words = words[: words.index("--")]
    refused = io.StringIO()
    with contextlib.redirect_stderr(refused), contextlib.redirect_stdout(io.StringIO()):
        try:
            build_parser().parse_args(words)
        except SystemExit as exit:
            if exit.code in (0, None):  # `--help`
                return
            pytest.fail(
                f"{page}: `{line}` is refused by the CLI ({exit.code}): {refused.getvalue()}"
            )
