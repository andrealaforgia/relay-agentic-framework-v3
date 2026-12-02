"""Slice 6, step 3: what a cancelled feature's calls used is counted, once, and nothing
of theirs is applied (S6-1.9, S6-2.3). In both orders: the reply after the cancel, and
the reply recorded before it and not yet applied."""

from __future__ import annotations

from typing import Any

import pytest

from relay.application.usage import live_usage
from relay.domain.story import HumanAction
from tests.integration.fixtures import PRODUCT_OWNER
from tests.integration.test_invocations import (  # noqa: F401 - the fixture
    KEPT,
    Calling,
    calling,
    said,
)
from tests.integration.trunk_world import PROJECT


async def cancel(calling: Calling) -> None:  # noqa: F811
    receipt = await calling.world.features.close(
        PROJECT, HumanAction(PRODUCT_OWNER, "c-1", "F1", "cancel", {"reason": "not wanted"})
    )
    assert receipt.disposition == "effective"


async def account(calling: Calling) -> dict[str, Any]:  # noqa: F811
    return await live_usage(calling.world.database, PROJECT, "F1")


@pytest.mark.parametrize("reply_first", [False, True])
async def test_a_call_of_a_cancelled_feature_is_paid_for_once_and_applied_never(
    calling: Calling,  # noqa: F811
    reply_first: bool,
) -> None:
    worker = await calling.worker()
    invocation = await calling.admitted(worker)
    before = await account(calling)
    assert before["calls_in_flight"] == 1

    if reply_first:
        await calling.invocations.record(invocation, said(), retained=KEPT)
        await cancel(calling)
    else:
        await cancel(calling)
        await calling.invocations.record(invocation, said(), retained=KEPT)
    await worker.stop()
    await calling.invocations.recover(PROJECT)
    await calling.world.features.reconcile(PROJECT)

    assert await calling.states() == ["overtaken"]
    assert calling.applying.ran == []
    after = await account(calling)
    assert (after["calls"], after["calls_in_flight"]) == (1, 0)
    assert after["input_tokens"] != "unknown" and after["input_tokens"] > 0
    # Recorded again, it adds nothing.
    await calling.invocations.record(invocation, said(), retained=KEPT)
    assert await account(calling) == after
    events = await calling.world.column("SELECT event_type FROM events ORDER BY sequence")
    # After the cancel: no gate, no approval, no work owed again.
    since = events[events.index("feature.cancelled") + 1 :]
    assert not [
        each
        for each in since
        if each.endswith("gate_opened") or each.startswith(("gate.", "story.released", "autonomy."))
    ], since
    assert (
        await calling.world.column("SELECT 1 FROM assignments WHERE state IN ('wanted', 'granted')")
        == []
    )
