"""Write website/src/data/cli.json: every command of `relay`, read from the parser the CLI
itself uses, so that the reference cannot document an option the CLI does not take.

Run from the repository's root: `uv run python website/scripts/cli_reference.py`.
`--check` exits 1 if the file is not what the CLI would write now."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from relay.cli.main import build_parser

TARGET = Path(__file__).resolve().parent.parent / "src" / "data" / "cli.json"


def _subparsers(parser: argparse.ArgumentParser) -> argparse._SubParsersAction[Any] | None:
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return action
    return None


def _argument(action: argparse.Action) -> dict[str, Any] | None:
    if action.help == argparse.SUPPRESS or isinstance(
        action, (argparse._HelpAction, argparse._SubParsersAction)
    ):
        return None
    takes = action.nargs != 0
    metavar = action.metavar or (action.dest.upper() if action.option_strings else action.dest)
    return {
        "flags": list(action.option_strings),
        "name": action.dest,
        "metavar": metavar if takes else None,
        "required": bool(action.required)
        if action.option_strings
        else action.nargs not in ("?", "*"),
        "repeatable": isinstance(action, argparse._AppendAction),
        "choices": [str(each) for each in action.choices] if action.choices else None,
        "nargs": action.nargs if isinstance(action.nargs, str) else None,
        "help": action.help or "",
    }


def _walk(
    parser: argparse.ArgumentParser, path: list[str], help_: str, out: list[dict[str, Any]]
) -> None:
    sub = _subparsers(parser)
    entry = {
        "command": " ".join(["relay", *path]),
        "help": help_,
        "usage": " ".join(parser.format_usage().split())[len("usage: ") :],
        "arguments": [each for each in map(_argument, parser._actions) if each],
        "subcommands": [],
    }
    if path:
        out.append(entry)
    if sub is None:
        return
    helps = {choice.dest: choice.help or "" for choice in sub._choices_actions}
    for name, child in sub.choices.items():
        entry["subcommands"].append(name)
        _walk(child, [*path, name], helps.get(name, ""), out)


def reference() -> str:
    commands: list[dict[str, Any]] = []
    _walk(build_parser(), [], "", commands)
    return json.dumps({"schema": "relay.docs.cli/1", "commands": commands}, indent=2) + "\n"


def main() -> int:
    written = reference()
    if "--check" in sys.argv[1:]:
        if not TARGET.is_file() or TARGET.read_text() != written:
            print(
                f"{TARGET} is not what the CLI says: run website/scripts/cli_reference.py",
                file=sys.stderr,
            )
            return 1
        return 0
    TARGET.write_text(written)
    print(f"wrote {TARGET}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
