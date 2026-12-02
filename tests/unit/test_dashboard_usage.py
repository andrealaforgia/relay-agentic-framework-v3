"""Slice 7, step 2: scenario 12, usage transparency. Given several model invocations,
the dashboard separates observed tokens, estimated costs and unavailable billing
information by model, provider, role and story (S7-1.8, S7-2.7)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from relay.dashboard.reads import usage_of


def call(role: str, feature: str | None, story: str | None, **more: Any) -> dict[str, Any]:
    return {
        "role": role,
        "state": "applied",
        "provider": "claude",
        "model": "claude-sonnet-5-5",
        "usage": [
            {"model": "claude-sonnet-5-5", "input_tokens": 100, "output_tokens": 10,
             "cache_read_tokens": 0, "cache_write_tokens": 0}
        ],
        "provider_cost_usd": Decimal("0.02"),
        "estimated_cost_usd": Decimal("0.019"),
        "price_table": "2026-11",
        "billed_by_model": None,
        "feature_id": feature,
        "story_id": story,
        **more,
    }  # fmt: skip


# Two stories, the feature's own roadmap work, and one turn of the project's.
ROADMAP = call("analyst", "F1", None)
BUILD_S1 = call("builder", "F1", "S1")
# Asked of one model, billed under two, with one charge for the whole call that the
# provider did not divide between them.
TWO_MODELS = call(
    "qa", "F1", "S1",
    usage=[
        {"model": "claude-sonnet-5-5", "input_tokens": 50, "output_tokens": 5,
         "cache_read_tokens": 0, "cache_write_tokens": 0},
        {"model": "claude-haiku-5-5", "input_tokens": 20, "output_tokens": 2,
         "cache_read_tokens": 0, "cache_write_tokens": 0},
    ],
    provider_cost_usd=Decimal("0.05"),
)  # fmt: skip
# No price Relay knows, and counters under the provider's own names.
CODEX_S2 = call(
    "counterpart", "F1", "S2", provider="codex", model="gpt-6-luna",
    usage=[{"model": None, "input_tokens": None, "output_tokens": None,
            "cache_read_tokens": None, "cache_write_tokens": None,
            "provider_counters": {"input_tokens": 400, "reasoning_output_tokens": 30}}],
    provider_cost_usd=None, estimated_cost_usd=None, price_table=None,
)  # fmt: skip
TURN = call("interpreter", None, None, model="claude-haiku-5-5")
CALLS = [ROADMAP, BUILD_S1, TWO_MODELS, CODEX_S2]


def test_scenario_12_usage_is_separated_and_its_parts_add_up_to_the_whole() -> None:
    shown = usage_of("vat", CALLS, [TURN])
    [feature] = shown["features"]
    s1, s2 = feature["stories"]

    # Every call once: in the feature or in none, in a story or in none.
    assert shown["whole"]["calls"] == 5
    assert feature["whole"]["calls"] + shown["of_the_project_and_no_feature"]["calls"] == 5
    assert (s1["story"], s1["calls"], s2["story"], s2["calls"]) == ("S1", 2, "S2", 1)
    # The roadmap's cost is the feature's and no story's: counted once, not per story.
    own = feature["of_the_feature_and_no_story"]
    assert (
        own["calls"] == 1 and own["calls"] + s1["calls"] + s2["calls"] == feature["whole"]["calls"]
    )

    def known(of: dict[str, Any]) -> Decimal:
        return Decimal(of["cost_call_by_call"]["cost_usd_known"])

    assert known(own) + known(s1) + known(s2) == known(feature["whole"]) == Decimal("0.09")
    assert known(shown["whole"]) == Decimal("0.11")
    # Unavailable billing: said, by story, and never as nought.
    assert s2["cost_call_by_call"] == {
        "cost_usd_known": "0",
        "calls_of_unknown_cost": 1,
        "calls_that_never_started": 0,
        "by_role": {
            "counterpart": {
                "cost_usd_known": "0", "calls_of_unknown_cost": 1, "calls_that_never_started": 0
            }
        },
    }  # fmt: skip
    assert "unknown" in s2["as_relay_costs_says_it"]
    assert shown["whole"]["cost_call_by_call"]["calls_of_unknown_cost"] == 1

    # By the model each call asked for: these add up to the whole.
    asked = shown["by_model_asked_for"]
    assert {name: each["calls"] for name, each in asked.items()} == {
        "claude / claude-haiku-5-5": 1,
        "claude / claude-sonnet-5-5": 3,
        "codex / gpt-6-luna": 1,
    }
    assert sum(each["calls"] for each in asked.values()) == shown["whole"]["calls"]
    assert sum(known(each) for each in asked.values()) == known(shown["whole"])
    # By the model billed, as the provider reported: the call billed under two appears
    # under both, so those appearances are more than the calls.
    billed = shown["whole"]["by_model"]
    # The call of two models is under each of them; the turn asked for one model and was
    # billed under another, which is why asked-for and billed are shown apart.
    assert billed["claude-haiku-5-5"]["calls"] == 1 and billed["claude-sonnet-5-5"]["calls"] == 4
    assert sum(each["calls"] for each in billed.values()) > shown["whole"]["calls"]
    # The whole-call charge the provider did not divide stays with the call.
    assert known(asked["claude / claude-sonnet-5-5"]) == Decimal("0.09")

    # By role and by provider; Codex's counters under their own names, in no token total.
    assert set(shown["whole"]["by_role"]) == {
        "analyst", "builder", "counterpart", "interpreter", "qa"
    }  # fmt: skip
    assert set(shown["whole"]["by_provider"]) == {"claude", "codex"}
    assert "reasoning_output_tokens" in str(shown["whole"]["by_provider"]["codex"])
    assert shown["whole"]["input_tokens"] == "unknown"  # one call reported none of them
    assert s1["input_tokens"] == 170
    assert "Neither is a bill" in shown["said"] and "API prices" in shown["said"]
    assert "not something Relay can know" in shown["said"]


def test_a_charge_not_divided_is_shown_against_its_call_and_each_part_is_labelled_by_its_heading() -> (
    None
):
    """S7-2.7, S7-S2-1.9, S7-S2-1.10."""
    shown = usage_of(
        "vat", [{**each, "call": f"call-{number}"} for number, each in enumerate(CALLS)], []
    )

    [undivided] = shown["charges_not_divided_between_models"]
    assert undivided == {
        "call": "call-2",
        "role": "qa",
        "asked_for": "claude / claude-sonnet-5-5",
        "billed_under": ["claude-haiku-5-5", "claude-sonnet-5-5"],
        "charge_usd": "0.05",
    }
    providers = shown["by_provider"]
    assert providers["claude"]["cost_call_by_call"]["cost_usd_known"] == "0.09"
    assert providers["codex"]["cost_call_by_call"] == {
        **providers["codex"]["cost_call_by_call"],
        "cost_usd_known": "0",
        "calls_of_unknown_cost": 1,
    }
    # No block says it is of the project: its heading says what it is of.
    [feature] = shown["features"]
    for part in (shown["whole"], feature["whole"], *feature["stories"], *providers.values()):
        assert "as known now" not in part["as_relay_costs_says_it"]
        assert part["as_relay_costs_says_it"].lstrip().startswith("calls made")


def test_a_charge_the_providers_own_breakdown_divided_is_not_said_to_be_undivided() -> None:
    """S7-S2-2.6: an older call record, with no charge on its usage lines and the
    provider's breakdown by model kept beside them."""
    older = {
        **TWO_MODELS,
        "call": "old",
        "billed_by_model": {
            "claude-sonnet-5-5": {"costUSD": 0.03},
            "claude-haiku-5-5": {"costUSD": 0.02},
        },
    }
    assert usage_of("vat", [older], [])["charges_not_divided_between_models"] == []
    # A figure that cannot be an amount divides nothing: the charge stays with its call
    # (S7-S2-3.3).
    unusable = {**older, "billed_by_model": {"claude-sonnet-5-5": {"costUSD": "lots"}}}
    [kept] = usage_of("vat", [unusable], [])["charges_not_divided_between_models"]
    assert kept["charge_usd"] == "0.05"
    assert (
        len(
            usage_of("vat", [{**TWO_MODELS, "call": "new"}], [])[
                "charges_not_divided_between_models"
            ]
        )
        == 1
    )


def test_every_call_can_be_traced_from_the_usage_page() -> None:
    """S7-S2-2.7: two calls that asked the same model are two rows, each with what it
    was for, what it was billed under and what is known of its cost."""
    from relay.dashboard.reads import _reply_shown

    shown = usage_of(
        "vat",
        [{**each, "call": f"call-{number}"} for number, each in enumerate(CALLS)],
        [{**TURN, "call": "turn-1"}],
    )
    by_call = {each["call"]: each for each in shown["calls"]}
    assert len(by_call) == 5
    assert by_call["call-1"] == {
        "call": "call-1", "role": "builder", "feature": "F1", "story": "S1", "state": "applied",
        "asked_for": "claude / claude-sonnet-5-5", "billed_under": ["claude-sonnet-5-5"],
        "charged_usd": "0.02", "estimated_usd": "0.019",
    }  # fmt: skip
    assert by_call["call-3"]["charged_usd"] == "unknown" and by_call["call-3"]["story"] == "S2"
    assert (by_call["turn-1"]["feature"], by_call["turn-1"]["story"]) == (None, None)
    # A counterpart's questions are read by the names its reply gives them (S7-S2-2.1).
    asked = _reply_shown(
        {"took_effect": False, "disposition": "REQUEST_INFORMATION", "arrived": "time not recorded",
         "said": {"asks": ["which rate for exports?"], "repeats": ["r-1"]}}
    )  # fmt: skip
    assert asked["asks"] == ["which rate for exports?"] and asked["repeats"] == ["r-1"]
