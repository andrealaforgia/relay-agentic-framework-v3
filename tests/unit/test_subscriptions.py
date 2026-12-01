"""D-20: no test calls a real provider unless it stays within the subscriptions."""

from __future__ import annotations

import re
from pathlib import Path

from tests.integration.conftest import BILLED_PER_CALL, subscription_problem

TESTS = Path(__file__).resolve().parents[1] / "integration"


def test_a_credential_billed_per_call_stops_a_real_run() -> None:
    for name in BILLED_PER_CALL:
        assert subscription_problem(("claude",), {name: "set"}) == (
            f"a credential billed per call is set: {name}"
        )


def test_no_real_run_without_the_persons_confirmation_that_nothing_is_bought_beyond_the_plans() -> (
    None
):
    problem = subscription_problem(("claude",), {})
    assert problem is not None and "RELAY_WITHIN_SUBSCRIPTIONS" in problem


def _status(tmp_path: Path, name: str, says: str, exit_code: int) -> dict[str, str]:
    stand_in = tmp_path / name
    stand_in.write_text(f"#!/bin/sh\necho '{says}'\nexit {exit_code}\n")
    stand_in.chmod(0o755)
    return {"PATH": str(tmp_path), "RELAY_WITHIN_SUBSCRIPTIONS": "1"}


SUBSCRIBED = '{"loggedIn": true, "authMethod": "claude.ai", "apiProvider": "firstParty"}'


def test_a_cli_whose_status_does_not_say_a_subscription_stops_a_real_run(tmp_path: Path) -> None:
    """S4-S4-3.2: a status command that fails, whatever it printed; or one that succeeds
    and says nobody is signed in."""
    refused = "the Claude CLI is not signed in with a claude.ai subscription"
    failing = _status(tmp_path, "claude", SUBSCRIBED, 1)
    assert subscription_problem(("claude",), failing) == refused
    signed_out = _status(tmp_path, "claude", SUBSCRIBED.replace("true", "false"), 0)
    assert subscription_problem(("claude",), signed_out) == refused
    assert subscription_problem(("claude",), _status(tmp_path, "claude", SUBSCRIBED, 0)) is None
    codex_failing = _status(tmp_path, "codex", "Logged in using ChatGPT", 1)
    assert subscription_problem(("codex",), codex_failing) == (
        "the Codex CLI is not signed in with a ChatGPT plan"
    )


def test_every_test_that_calls_a_real_provider_is_marked_so() -> None:
    """S4-S4-3.1: whatever file it is in, a test gated on a real provider is marked with
    it, and the guard keys on the mark."""
    for path in TESTS.glob("test_*.py"):
        text = path.read_text()
        for provider in ("CLAUDE", "CODEX"):
            gated = len(re.findall(rf'os\.environ\.get\("RELAY_REAL_{provider}"\) != "1"', text))
            marked = len(re.findall(rf'pytest\.mark\.real\([^)]*"{provider.lower()}"', text))
            assert marked >= gated, (path.name, provider)


def test_a_test_marked_as_calling_a_real_provider_is_stopped_before_it_starts() -> None:
    """S4-S4-3.1: the guard keys on the mark, wherever the test is."""
    import pytest

    from tests.integration.conftest import stop_unless_within

    class Marked:
        def get_closest_marker(self, name: str) -> object:
            return pytest.mark.real("claude").mark if name == "real" else None

    class Unmarked:
        def get_closest_marker(self, name: str) -> object:
            return None

    with pytest.raises(pytest.skip.Exception, match="RELAY_WITHIN_SUBSCRIPTIONS"):
        stop_unless_within(Marked(), {})
    stop_unless_within(Unmarked(), {})  # nothing stops a test that calls no provider
