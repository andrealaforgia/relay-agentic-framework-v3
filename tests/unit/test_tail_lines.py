"""Slice 8, step 1: what an event is as a line of the tail, and an export's destination."""

from __future__ import annotations

import json
import os
import stat
import threading
from pathlib import Path

from relay.application import tail
from relay.providers.stream import Limit, Said, Started, ToolCall, ToolOutcome, read_line


def test_only_named_events_become_lines_and_only_the_models_words_are_what_it_said() -> None:
    """S8-1.3, S8-2.5."""
    assert tail.projected(Started("s-1", "m", None, None, "1"), "claude") == (
        "provider.started", {}, None,
    )  # fmt: skip
    assert tail.projected(ToolCall("t", "Bash", {"command": "ls"}), "claude") == (
        "tool.called", {"tool": "Bash"}, {"command": "ls"},
    )  # fmt: skip
    # A tool Relay does not know by name is not named: a name is text somebody chose.
    assert tail.projected(ToolCall("t", "mcp__x__leak", {}), "claude")[1] == {"tool": "unknown"}  # type: ignore[index]
    assert tail.projected(ToolOutcome("t", True, "boom"), "claude") == (
        "tool.answered", {"outcome": "failed"}, "boom",
    )  # fmt: skip
    assert tail.projected(Said("hello"), "claude") == ("model.said", {"characters": 5}, "hello")
    assert tail.projected(Said("the briefing", "user"), "claude") is None
    assert tail.projected(Limit({"rateLimitType": "five_hour", "status": "rejected"}), "claude") == (
        "limit.noticed", {"window": "five_hour", "status": "rejected"}, None,
    )  # fmt: skip
    assert tail.projected(Limit({"rateLimitType": "odd one", "status": "x"}), "claude")[1] == {  # type: ignore[index]
        "window": "unknown",
        "status": "allowed",
    }
    assert tail.projected(object(), "claude") is None


def test_the_parser_says_whose_words_a_text_block_is() -> None:
    def said(kind: str) -> list[object]:
        event = {"type": kind, "message": {"content": [{"type": "text", "text": "words"}]}}
        return list(read_line(json.dumps(event)))

    assert said("assistant") == [Said("words", "assistant")]
    assert said("user") == [Said("words", "user")]


def test_codex_reasoning_errors_and_unknown_items_are_never_lines() -> None:
    """S8-1.4: at either level. And a tool that started is not said to have answered."""

    def of(stage: str, **item: object) -> object:
        return tail.projected({"type": stage, "item": item}, "codex")

    assert of("item.completed", type="agent_message", text="done") == (
        "model.said", {"characters": 4}, "done",
    )  # fmt: skip
    assert of("item.started", type="agent_message", text="partial") is None
    assert of("item.completed", type="reasoning", text="private thinking") is None
    assert of("item.completed", type="error", message="session 1234") is None
    assert of("item.completed", type="a_kind_added_later", text="x") is None
    assert of("item.started", type="command_execution", command="ls") == (
        "tool.called", {"tool": "command_execution"}, "ls",
    )  # fmt: skip
    assert of("item.completed", type="command_execution", aggregated_output="a", status="failed") == (
        "tool.answered", {"outcome": "failed"}, "a",
    )  # fmt: skip
    assert tail.projected({"type": "thread.started", "thread_id": "T"}, "codex") is None
    assert tail.projected({"type": "turn.completed", "usage": {}}, "codex") is None


def test_a_value_is_redacted_whole_and_then_split_and_cut() -> None:
    """S8-1.5: a key across lines; a credential across the cut; a fragment omitted."""
    key = "-----BEGIN RSA PRIVATE KEY-----\nMIIabc\ndef\n-----END RSA PRIVATE KEY-----"
    lines, omitted = tail.lines_of(f"before\n{key}\nafter", ())
    assert (lines, omitted) == (["before", "[redacted: private key]", "after"], None)
    long = "x" * (tail.LONGEST_LINE - 10) + " sk-ant-api03-abcdefghijklmnopqrstuvwxyz"
    [cut], _ = tail.lines_of(long, ())
    assert "sk-ant" not in cut and "[redacted" not in cut and cut.endswith("… (cut)")
    assert tail.lines_of("MIIabc\n-----END RSA PRIVATE KEY-----", ())[0] == []
    assert "could not be classified" in str(
        tail.lines_of("x\n-----END RSA PRIVATE KEY-----", ())[1]
    )
    many, _ = tail.lines_of("\n".join(str(each) for each in range(500)), ())
    assert len(many) == tail.MOST_LINES + 1 and many[-1] == "… 300 more line(s) not shown"
    assert tail._within({"a": ["x" * 10]}, 100) is not None
    assert tail._within({"a": ["x" * 1000]}, 100) is None
    # In bytes, as it would be written: three bytes a character here (S8-S1-1.4).
    assert tail._within("\u20ac" * 40, 100) is None and tail._within("\u20ac" * 30, 100) == 94
    # Numbers are counted as they are written, with what separates them (S8-S1-2.4).
    numbers = [123456789] * 1000
    assert tail._within(numbers, 5000) is None
    assert tail._within(numbers, 64 * 1024) >= len(json.dumps(numbers)) - 2
    # More than the room reserved for it: its text is not made into lines at all.
    assert tail.lines_of("x" * 500, (), room=100) == (
        [], "text omitted: the tail was holding too much",
    )  # fmt: skip
    assert tail._within([0] * 10_000, 100) is None  # too wide to walk
    # A structure an adapter already wrote out is redacted as the structure it is.
    written = json.dumps({"api_key": {"id": 1, "value": "anything"}, "ok": "yes"})
    [shown], _ = tail.lines_of(written, ())
    assert json.loads(shown) == {"api_key": "[redacted: value]", "ok": "yes"}
    # With space before it, it is the same structure (S8-S1-3.1).
    marked = "  \n" + json.dumps({"credentials": {"nested": "MARKER-in-a-secret"}})
    [spaced], _ = tail.lines_of(marked, ())
    assert "MARKER" not in spaced and "[redacted: value]" in spaced
    # A value of very many lines is not made into very many (S8-S1-3.2).
    kept, _ = tail.lines_of("\n" * 60_000, ())
    assert len(kept) == tail.MOST_LINES + 1 and kept[-1] == "… 59801 more line(s) not shown"
    assert tail._within(['"'] * 10_000, 64 * 1024) is None  # written out, each is four bytes
    # A line is searched as it is shown, and a line break in a name does not begin a line.
    line = {"kind": "model.said.text", "text": 'say "yes"'}
    assert tail._matches(line, {"search": 'say "yes"'}) and not tail._matches(
        line, {"search": "no"}
    )


def test_an_export_is_a_new_file_only_its_owner_can_read_and_never_overwrites(
    tmp_path: Path,
) -> None:
    """S8-1.9, S8-2.8."""
    lines = [{"kind": "model.said", "characters": 3}, {"kind": "model.said.text", "text": "é"}]
    wanted = tmp_path / "out.jsonl"

    assert tail.export(wanted, lines) == 2

    assert stat.S_IMODE(wanted.stat().st_mode) == 0o600
    assert wanted.read_text().splitlines() == [
        '{"kind": "model.said", "characters": 3}',
        '{"kind": "model.said.text", "text": "é"}',
    ]
    try:
        tail.export(wanted, [{"kind": "other"}])
        raise AssertionError("an existing destination was written over")
    except FileExistsError:
        pass
    assert len(wanted.read_text().splitlines()) == 2  # as it was
    assert sorted(each.name for each in tmp_path.iterdir()) == ["out.jsonl"]  # nothing partial

    # Two raced to one absent path: one is there whole, and the other is refused.
    raced, done = tmp_path / "raced.jsonl", []

    def one(marker: str) -> None:
        try:
            tail.export(raced, [{"who": marker}] * 200)
            done.append(marker)
        except FileExistsError:
            done.append("refused")

    writers = [threading.Thread(target=one, args=(each,)) for each in ("a", "b")]
    for each in writers:
        each.start()
    for each in writers:
        each.join()
    assert sorted(done, key=len) in (["a", "refused"], ["b", "refused"])
    assert len(set(raced.read_text().splitlines())) == 1 and os.path.getsize(raced) > 0
