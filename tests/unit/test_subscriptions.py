"""D-20: no test calls a real provider with a credential billed per call."""

from __future__ import annotations

from tests.integration.conftest import BILLED_PER_CALL, subscription_problem


def test_a_credential_billed_per_call_stops_a_real_run() -> None:
    for name in BILLED_PER_CALL:
        assert subscription_problem({name: "set"}) == (
            f"a credential billed per call is set: {name}"
        )
