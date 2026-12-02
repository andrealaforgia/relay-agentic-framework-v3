"""What calls have used, as it is known now: the live account.

Read from the record of each call, not from a feature's summary. A summary is written
once, when a feature completes, and says what was known then; this says what is known
at the moment it is asked, a call that reported late included.

Four things are kept apart, because adding them together would say something untrue:

- A call is counted once, however many models it was billed to.
- Each model's tokens are that model's. A counter a call did not report for a model
  leaves that model's total of it unknown: not zero, and not the sum of the rest.
- What the provider said a call cost is the call's, whole. It is not shared out among
  the models the call was billed to unless the provider shared it out.
- What Relay estimates is an estimate, by a table of prices that has a version. Estimates
  made by different tables are not added to each other.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import Decimal, localcontext
from typing import Any

from relay.application.conversations import STATE_NOW
from relay.application.reported import reported_use
from relay.persistence.database import Pool
from relay.providers.stream import money_as_reported

COUNTED = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens")
UNKNOWN = "unknown"


# How the provider's per-call figure is labelled wherever it is shown: what it reports, at
# API prices. On a subscription it is counted against the plan's limits and is not a bill;
# Relay cannot see a bill (S4-S4-3.8, D-20).
LABEL = "reported by the provider, at API prices (on a subscription, not a bill)"
PROVIDER_FIGURE = (
    "the provider's own report of each call, at API prices: on a subscription it counts "
    "against the plan's limits and is not a bill; Relay sees no bill"
)


def _usd(amount: Decimal) -> str:
    # To a hundred-millionth of a dollar: what a provider reports as a binary fraction is
    # not shown with the noise of one.
    # However large: an absurd amount is shown as it is, and breaks nothing.
    with localcontext() as context:
        # Room for every digit of it and the eight after the point, whatever its size:
        # any finite figure a provider's report can carry is shown, and none stops what
        # it is shown in (S6-S3-1.3).
        context.prec = max(100, amount.adjusted() + 20)
        return f"{amount.quantize(Decimal('0.00000001')).normalize():f}"


def _charged(ended: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """What the provider said these calls cost. Unknown, if it said so for none of them:
    a charge of nothing is something a provider can report, and is not the same thing.
    A sum, if for all. If for some, the sum of those, said to be of those."""
    charged = [each["provider_cost_usd"] for each in ended if each["provider_cost_usd"] is not None]
    return {
        "usd": (
            UNKNOWN
            if ended and not charged
            else _usd(sum((Decimal(each) for each in charged), Decimal(0)))
        ),
        "calls_it_said_the_cost_of": len(charged),
        "calls_it_did_not": len(ended) - len(charged),
    }


def _totals(ended: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """What some ended calls used and cost, each call counted once."""
    lines = [each for call in ended for each in call["usage"] or () if isinstance(each, Mapping)]
    silent = sum(1 for call in ended if not reported_use(call["usage"]))
    by_table: dict[str, list[Decimal]] = {}
    for call in ended:
        if call["estimated_cost_usd"] is not None:
            by_table.setdefault(str(call["price_table"] or UNKNOWN), []).append(
                Decimal(call["estimated_cost_usd"])
            )
    return {
        "calls": len(ended),
        # Nothing of what it used: an empty report is no report, and a zero is one.
        "calls_with_no_use_reported": silent,
        # A total only if nothing that goes into it is missing: every call said what it
        # used, and every line of what it said has the counter.
        **{
            counted: (
                UNKNOWN
                if silent or any(each.get(counted) is None for each in lines)
                else sum(each[counted] for each in lines)
            )
            for counted in COUNTED
        },
        "charged_by_the_provider": _charged(ended),
        # What that figure is: the provider's own report, at API prices. On a subscription
        # it counts against the plan's limits and is not a bill (S4-S4-3.8, D-20). The key
        # keeps its name: summaries already frozen are read by it.
        "what_the_provider_figure_is": PROVIDER_FIGURE,
        # Relay's own, each by the table of prices that made it.
        "estimated_by_relay": [
            {"price_table": table, "usd": _usd(sum(amounts, Decimal(0))), "calls": len(amounts)}
            for table, amounts in sorted(by_table.items())
        ],
        "calls_with_no_estimate": sum(1 for each in ended if each["estimated_cost_usd"] is None),
    }


def _money(value: Any) -> Decimal | None:
    """An amount Relay recorded, or None if what is there is not one."""
    if value is None or isinstance(value, bool):
        return None
    try:
        amount = Decimal(str(value))
    except ArithmeticError, ValueError:
        return None
    return amount if amount.is_finite() else None


def account_of(calls: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """The account of some calls. Each has its role, its state, what it reported using by
    model billed, its two costs, the price table its estimate was made by, and what the
    provider's own breakdown by model said, where the call's record of use predates
    keeping that."""
    made = [each for each in calls if each["state"] != "not_started"]
    ended = [each for each in made if each["state"] not in ("intended", "uncertain")]
    by_model: dict[str, dict[str, Any]] = {}
    parts: dict[str, dict[str, list[Any]]] = {}
    for call in ended:
        billed = [each for each in call["usage"] or () if isinstance(each, Mapping)]
        breakdown = call.get("billed_by_model")
        breakdown = breakdown if isinstance(breakdown, Mapping) else {}
        for model in {str(each.get("model") or UNKNOWN) for each in billed}:
            # Once for a call, however many lines of its report name the model.
            by_model.setdefault(model, {"calls": 0})["calls"] += 1
        for each in billed:
            model = str(each.get("model") or UNKNOWN)
            into = parts.setdefault(
                model, {name: [] for name in (*COUNTED, "charged", "estimated")}
            )
            # Relay's own estimate of this model's part, with the table that made it. A
            # record made before that was kept has neither, and it is not worked out
            # again here by prices that may not be those of the time.
            into["estimated"].append(
                (_money(each.get("estimated_cost_usd")), each.get("price_table"))
            )
            for counted in COUNTED:
                into[counted].append(each.get(counted))
            if "provider_cost_usd" in each:
                # The record's own reading of it, null included: a charge the reader
                # refused is unknown, and the raw report is not asked again.
                said = _money(each["provider_cost_usd"])
            else:
                # A record made before a model's charge was kept: read from what the
                # provider sent, by the provider reader's own rule for money.
                reported = breakdown.get(model)
                said = (
                    money_as_reported(reported.get("costUSD"))
                    if isinstance(reported, Mapping)
                    else None
                )
            into["charged"].append(said)
    for model, counters in parts.items():
        for counted in COUNTED:
            reported = counters[counted]
            by_model[model][counted] = UNKNOWN if None in reported else sum(reported)
        # What the provider attributed to this model, where it attributed anything: a
        # sum only if it did for every line billed to the model.
        charges = counters["charged"]
        by_model[model]["charged_usd"] = (
            UNKNOWN if None in charges else _usd(sum(charges, Decimal(0)))
        )
        by_table: dict[str, list[Decimal]] = {}
        for amount, table in counters["estimated"]:
            if amount is not None:
                by_table.setdefault(str(table or UNKNOWN), []).append(amount)
        by_model[model]["estimated_by_relay"] = [
            {"price_table": table, "usd": _usd(sum(amounts, Decimal(0))), "lines": len(amounts)}
            for table, amounts in sorted(by_table.items())
        ]
        by_model[model]["lines_with_no_estimate"] = sum(
            1 for amount, _ in counters["estimated"] if amount is None
        )
    # Every role that made a call, ended or not: a role whose only call is one nobody
    # knows the end of has an account, of that.
    roles = sorted({str(each["role"]) for each in made})
    return {
        # Counted once each, whatever they were billed to; the provider's charge for a
        # whole call is in this total once, and is not the sum of what is under models.
        **_totals(ended),
        "calls_in_flight": sum(1 for each in made if each["state"] == "intended"),
        "calls_whose_end_is_not_known": sum(1 for each in made if each["state"] == "uncertain"),
        "calls_that_never_started": len(calls) - len(made),
        # Who spent it (PO-8): each role's own calls, tokens, charges and estimates.
        "by_role": {
            role: {
                **_totals([each for each in ended if each["role"] == role]),
                "calls_in_flight": sum(
                    1 for each in made if each["role"] == role and each["state"] == "intended"
                ),
                "calls_whose_end_is_not_known": sum(
                    1 for each in made if each["role"] == role and each["state"] == "uncertain"
                ),
            }
            for role in roles
        },
        "by_model": dict(sorted(by_model.items())),
        "by_provider": _by_provider(ended),
    }


def _by_provider(ended: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Who was called, and what was asked of them: each provider's calls, by the model
    that was **asked for**, which is Relay's own record and is not what was billed. A
    provider that counts under names of its own has its counters here, under those
    names, added up only among themselves: nothing says they mean what another
    provider's mean, and there is no total of tokens across providers."""
    providers: dict[str, dict[str, Any]] = {}
    for call in ended:
        provider = str(call.get("provider") or UNKNOWN)
        into = providers.setdefault(
            provider, {"calls": 0, "by_model_asked_for": {}, "own": [], "without": 0}
        )
        into["calls"] += 1
        asked = str(call.get("model") or UNKNOWN)
        into["by_model_asked_for"][asked] = into["by_model_asked_for"].get(asked, 0) + 1
        own = [
            each["provider_counters"]
            for each in call["usage"] or ()
            if isinstance(each, Mapping) and isinstance(each.get("provider_counters"), Mapping)
        ]
        into["own"] += own
        into["without"] += 0 if own else 1
    said: dict[str, Any] = {}
    for provider, found in sorted(providers.items()):
        said[provider] = {
            "calls": found["calls"],
            "by_model_asked_for": dict(sorted(found["by_model_asked_for"].items())),
        }
        if found["own"]:
            names = sorted({name for each in found["own"] for name in each})
            said[provider]["counters_as_the_provider_names_them"] = {
                # A total only if every call of the provider's that reported this way
                # gave the counter, and every call of the provider's reported this way.
                name: (
                    UNKNOWN
                    if found["without"] or any(name not in each for each in found["own"])
                    else sum(int(each[name]) for each in found["own"])
                )
                for name in names
            }
    return said


class NoSuchFeature(LookupError):
    """The feature named is not one of the project's."""


async def _require_feature(connection: Any, project_id: str, feature_id: str) -> None:
    there = await (
        await connection.execute(
            "SELECT 1 FROM features WHERE project_id = %s AND feature_id = %s",
            (project_id, feature_id),
        )
    ).fetchone()
    if there is None:
        raise NoSuchFeature(f"there is no feature {feature_id!r} in {project_id}")


def _by_the_budgets_rule(calls: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """What is known of the cost of some calls, call by call, by the rule a budget and a
    policy use: the provider's figure if it is one that can be, else Relay's estimate,
    else unknown; and nothing for a call that never started. By role, with how many
    calls have no cost that is known: the two figures that adding the provider's
    charges and Relay's estimates apart cannot give (S6-S3-1.2)."""
    from relay.application.budgets import use_of  # it is imported by this module's callers

    by_role: dict[str, dict[str, Any]] = {}
    # Exactly: a subtotal is what a budget has of the same calls, to the last digit, and
    # is rounded only where it is printed (S6-S3-2.4).
    with localcontext() as context:
        # Wide enough for every digit of every amount and of their sum: nothing is
        # rounded, whatever a report carried (S6-S3-3.2).
        context.prec = _room_for(
            [call["provider_cost_usd"] for call in calls]
            + [call["estimated_cost_usd"] for call in calls]
        )
        for call in calls:
            of = by_role.setdefault(
                str(call["role"]), {"known": Decimal(0), "unknown": 0, "never_started": 0}
            )
            if call["state"] in ("intended", "uncertain"):
                of["unknown"] += 1
                continue
            if call["state"] == "not_started":
                # Admitted, and counted by a budget as a call, though nothing was
                # launched: by role, so that it can be seen where they went (S6-S3-2.5).
                of["never_started"] += 1
            cost = use_of(
                None,
                call["provider_cost_usd"],
                call["estimated_cost_usd"],
                never_started=call["state"] == "not_started",
            ).cost_usd
            if cost is None:
                of["unknown"] += 1
            else:
                of["known"] += cost
        total = sum((each["known"] for each in by_role.values()), Decimal(0))
    return {
        "cost_usd_known": _exactly(total),
        "calls_of_unknown_cost": sum(each["unknown"] for each in by_role.values()),
        "calls_that_never_started": sum(each["never_started"] for each in by_role.values()),
        "by_role": {
            role: {
                "cost_usd_known": _exactly(each["known"]),
                "calls_of_unknown_cost": each["unknown"],
                "calls_that_never_started": each["never_started"],
            }
            for role, each in sorted(by_role.items())
        },
    }


def _room_for(amounts: Sequence[Any]) -> int:
    """How many digits hold each of these amounts, and their sum, exactly."""
    widest = 0
    for each in amounts:
        if each is None:
            continue
        amount = Decimal(str(each))
        if amount.is_finite():
            _, digits, exponent = amount.as_tuple()
            widest = max(widest, len(digits) + abs(int(exponent)))
    return 2 * widest + len(amounts) + 50


def _exactly(amount: Decimal) -> str:
    """An amount with every digit it has, and no exponent: written out, not rounded."""
    said = f"{amount:f}"
    if "." in said:
        said = said.rstrip("0").rstrip(".")
    return said or "0"


def cost_text(known: Mapping[str, Any], indent: str = "  ") -> list[str]:
    """What is known of cost call by call, for a person: in total and for each role."""
    lines = [
        f"{indent}cost known, call by call: {known['cost_usd_known']} US dollars at API "
        f"prices; {known['calls_of_unknown_cost']} call(s) of unknown cost"
        + (
            f"; {known['calls_that_never_started']} admitted that never started"
            if known["calls_that_never_started"]
            else ""
        )
    ]
    for role, each in known["by_role"].items():
        lines.append(
            f"{indent}  {role}: {each['cost_usd_known']} known; "
            f"{each['calls_of_unknown_cost']} of unknown cost"
            + (
                f"; {each['calls_that_never_started']} never started"
                if each["calls_that_never_started"]
                else ""
            )
        )
    return lines


async def story_account(
    connection: Any, project_id: str, feature_id: str, story_id: str
) -> dict[str, Any]:
    """A story's account as it is known now, on the caller's connection: its own calls,
    by the work they were admitted for; and, apart, the work of its feature that is of no
    story (the roadmap's proposal and its review), which no story's account includes
    (S6-1.9). Both from one statement, so that they are of one moment (S6-S3-1.4)."""
    calls = await (
        await connection.execute(
            "SELECT v.role, v.state, v.usage, v.provider_cost_usd, v.estimated_cost_usd, "
            "v.price_table, v.provider, v.model, v.envelope->'modelUsage' AS billed_by_model, "
            "a.story_id IS NULL AS of_no_story "
            "FROM invocations v JOIN assignments a USING (assignment_id) "
            "WHERE a.project_id = %s AND (a.story_id = %s OR (a.feature_id = %s "
            "AND a.story_id IS NULL)) ORDER BY v.started_at",
            (project_id, story_id, feature_id),
        )
    ).fetchall()
    own = [each for each in calls if not each["of_no_story"]]
    of_the_feature = [each for each in calls if each["of_no_story"]]
    return {
        "project": project_id,
        "feature": feature_id,
        "story": story_id,
        **account_of(own),
        "cost_by_the_budgets_rule": _by_the_budgets_rule(own),
        "of_the_feature_and_no_story": {
            **account_of(of_the_feature),
            "cost_by_the_budgets_rule": _by_the_budgets_rule(of_the_feature),
        },
    }


def story_costs_text(account: Mapping[str, Any]) -> list[str]:
    """What `relay costs --story` adds to a story's account: cost call by call, by role;
    and, apart and in no story's own figures, its feature's own work, the same way
    (S6-S3-2.3)."""
    own = account["of_the_feature_and_no_story"]
    return [
        *cost_text(account["cost_by_the_budgets_rule"]),
        "",
        (
            f"apart, the work of feature {account['feature']} that is of no story (its roadmap "
            "and the roadmap's review):"
        ),
        account_text({**own, "project": account["project"], "feature": account["feature"]}),
        *cost_text(own["cost_by_the_budgets_rule"]),
    ]


async def story_usage(pool: Pool, project_id: str, story_id: str) -> dict[str, Any]:
    """`relay costs --story`: a story's account as it stands now, which a late result may
    have added to since its gate froze what a decision saw."""
    async with pool.connection() as connection:
        of = await (
            await connection.execute(
                "SELECT feature_id FROM stories WHERE project_id = %s AND story_id = %s",
                (project_id, story_id),
            )
        ).fetchone()
        if of is None:
            raise NoSuchFeature(f"there is no story {story_id!r} in {project_id}")
        return await story_account(connection, project_id, of["feature_id"], story_id)


async def live_usage(pool: Pool, project_id: str, feature_id: str | None = None) -> dict[str, Any]:
    """The account of a project's calls, or of one feature's, as it is known now. A
    feature that has made no call yet has an account of nothing; a name that is no
    feature of the project has none at all."""
    async with pool.connection() as connection:
        if feature_id is not None:
            await _require_feature(connection, project_id, feature_id)
        calls = await (
            await connection.execute(
                "SELECT v.role, v.state, v.usage, v.provider_cost_usd, v.estimated_cost_usd, "
                "v.price_table, v.provider, v.model, "
                "v.envelope->'modelUsage' AS billed_by_model "
                "FROM invocations v JOIN assignments a USING (assignment_id) "
                "WHERE a.project_id = %s AND (%s::text IS NULL OR a.feature_id = %s) "
                "ORDER BY v.started_at",
                (project_id, feature_id, feature_id),
            )
        ).fetchall()
        if feature_id is None:
            # A conversation's turns are paid calls too (3C-3.6): by a role of their
            # own, for the project and for no feature. A turn nobody knows the end of
            # is counted as that, like any call.
            calls += await (
                await connection.execute(
                    # As it stands now: a turn left open past its own deadline is one
                    # nobody knows the end of, whoever is or is not there to say so.
                    f"SELECT role, {STATE_NOW} AS state, usage, provider_cost_usd, "
                    "estimated_cost_usd, price_table, 'claude' AS provider, model, "
                    "envelope->'modelUsage' AS billed_by_model "
                    "FROM conversation_turns WHERE project_id = %s ORDER BY started_at",
                    (project_id,),
                )
            ).fetchall()
            # And so are ingestion's calls, of a run and of no feature (D-33).
            from relay.ingest.calls import AS_A_CALL

            calls += await (await connection.execute(AS_A_CALL, (project_id,))).fetchall()
    return {"project": project_id, "feature": feature_id, **account_of(calls)}


def _charged_text(charged: Mapping[str, Any]) -> str:
    said, silent = charged["calls_it_said_the_cost_of"], charged["calls_it_did_not"]
    if charged["usd"] == UNKNOWN:
        return f"unknown (it gave a cost for none of {silent} call(s))"
    if silent:
        return (
            f"{charged['usd']} USD known, for {said} of {said + silent} call(s); the other "
            f"{silent} it gave no cost for"
        )
    return f"{charged['usd']} USD over {said} call(s)"


def _totals_text(totals: Mapping[str, Any], indent: str) -> list[str]:
    lines = [
        f"{indent}tokens: in {totals['input_tokens']}, out {totals['output_tokens']}, cache "
        f"read {totals['cache_read_tokens']}, cache written {totals['cache_write_tokens']}"
        + (
            f"  ({totals['calls_with_no_use_reported']} call(s) reported no use)"
            if totals["calls_with_no_use_reported"]
            else ""
        ),
        f"{indent}{LABEL}: {_charged_text(totals['charged_by_the_provider'])}",
    ]
    for estimate in totals["estimated_by_relay"]:
        lines.append(
            f"{indent}estimated by Relay (an estimate, price table "
            f"{_shown(estimate['price_table'])}): {estimate['usd']} USD over "
            f"{estimate['calls']} call(s)"
        )
    if totals["calls_with_no_estimate"]:
        lines.append(f"{indent}calls Relay could not estimate: {totals['calls_with_no_estimate']}")
    return lines


def _shown(text: object) -> str:
    """A name that came from outside (a model's, as the provider billed it), made safe to
    put on a terminal."""
    from relay.cli.terminal import visible

    return visible(str(text))


def account_text(account: Mapping[str, Any]) -> str:
    """The same facts, for a person: every estimate labelled an estimate, with its table,
    and whatever is not known said to be unknown."""
    of = (
        f"story {account['story']} of feature {account['feature']} of {account['project']}"
        if account.get("story")
        else f"feature {account['feature']} of {account['project']}"
        if account.get("feature")
        else f"project {account['project']}"
    )
    lines = [
        f"what calls have used, as known now: {of}",
        f"  calls made: {account['calls']}"
        + (f", and {account['calls_in_flight']} in flight" if account["calls_in_flight"] else "")
        + (
            f", and {account['calls_whose_end_is_not_known']} whose end is not known"
            if account["calls_whose_end_is_not_known"]
            else ""
        )
        + (
            f", and {account['calls_that_never_started']} that never started"
            if account["calls_that_never_started"]
            else ""
        ),
    ]
    if account["calls"]:
        lines += _totals_text(account, "  ")
    for role, totals in account["by_role"].items():
        lines.append(
            f"  the {_shown(role)}: {totals['calls']} call(s)"
            + (f", and {totals['calls_in_flight']} in flight" if totals["calls_in_flight"] else "")
            + (
                f", and {totals['calls_whose_end_is_not_known']} whose end is not known"
                if totals["calls_whose_end_is_not_known"]
                else ""
            )
        )
        if totals["calls"]:
            lines += _totals_text(totals, "    ")
    for model, used in account["by_model"].items():
        lines.append(
            f"  on {_shown(model)}: {used['calls']} call(s), in {used['input_tokens']}, out "
            f"{used['output_tokens']}, cache read {used['cache_read_tokens']}, cache written "
            f"{used['cache_write_tokens']}; the provider's charge for this model: "
            + ("not said" if used["charged_usd"] == UNKNOWN else f"{used['charged_usd']} USD")
        )
        for estimate in used["estimated_by_relay"]:
            lines.append(
                f"    estimated by Relay for this model (an estimate, price table "
                f"{_shown(estimate['price_table'])}): {estimate['usd']} USD"
            )
        if used["lines_with_no_estimate"]:
            lines.append(
                f"    with no estimate on record for this model: "
                f"{used['lines_with_no_estimate']} of its part(s) in calls"
            )
    for provider, of in account.get("by_provider", {}).items():
        asked = ", ".join(
            f"{_shown(model)} {calls}" for model, calls in of["by_model_asked_for"].items()
        )
        lines.append(
            f"  calls of {_shown(provider)}: {of['calls']}, by the model asked for "
            f"(not the model billed): {asked}"
        )
        own = of.get("counters_as_the_provider_names_them")
        if own:
            lines.append(
                f"    as {_shown(provider)} counts, under its own names: "
                + ", ".join(f"{_shown(name)} {value}" for name, value in own.items())
            )
    return "\n".join(lines)


NOT_ON_RECORD = "not on record"


def frozen_account(summary: Mapping[str, Any]) -> Any:
    """A stored summary's account of use, as it is shown: in text and in JSON alike. What
    is stored is not changed. An estimate is shown by the table that made it, with how
    many of the role's calls have none; a summary written before that was kept shows its
    one sum with its table said to be not on record, and never as a plain total."""
    usage = summary.get("usage")
    if not isinstance(usage, Mapping):
        return usage
    by_role: dict[str, Any] = {}
    for role, totals in dict(usage.get("by_role", {})).items():
        tables = totals.get("estimated_by_table")
        if tables is None:
            sum_then = totals.get("estimated_cost_usd", UNKNOWN)
            # The writer of that time gave a sum only when every one of the role's
            # calls had an estimate: a sum is of all of them, and only its table is
            # not on record. With no sum, how many had one is not on record either.
            whole = sum_then != UNKNOWN
            estimates: Any = [
                {
                    "price_table": NOT_ON_RECORD,
                    "usd": sum_then,
                    "calls": totals["calls"] if whole else NOT_ON_RECORD,
                }
            ]
            unestimated: Any = 0 if whole else NOT_ON_RECORD
        else:
            estimates = [dict(each) for each in tables]
            unestimated = totals["calls"] - sum(int(each["calls"]) for each in tables)
        by_role[role] = {
            "calls": totals["calls"],
            "calls_with_no_use_reported": totals.get("calls_with_no_use_reported", 0),
            **{counted: totals.get(counted, UNKNOWN) for counted in COUNTED},
            "charged_by_the_provider_usd": totals.get("provider_cost_usd", UNKNOWN),
            "estimated_by_relay": estimates,
            "calls_with_no_estimate": unestimated,
        }
    return {"calls_not_known_then": usage.get("calls_not_known", 0), "by_role": by_role}


async def summary_of(pool: Pool, project_id: str, feature_id: str) -> dict[str, Any] | None:
    """What a completed feature's summary recorded when it completed; None until then."""
    async with pool.connection() as connection:
        row = await (
            await connection.execute(
                "SELECT summary FROM feature_summaries WHERE project_id = %s AND feature_id = %s",
                (project_id, feature_id),
            )
        ).fetchone()
    return dict(row["summary"]) if row else None


async def beside_its_summary(
    pool: Pool, project_id: str, feature_id: str
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """A feature's account now, and what its summary froze. The summary is read first:
    what is frozen then never knows more than what is shown beside it as the present. A
    name that is no feature has no summary, and is refused by the reading of its account."""
    frozen = await summary_of(pool, project_id, feature_id)
    return await live_usage(pool, project_id, feature_id), frozen


def summary_text(frozen: Mapping[str, Any] | None) -> str:
    """A frozen summary's account of use, for a person: the same facts as `frozen_account`."""
    if frozen is None:
        return "the feature has not completed: it has no summary yet"
    account = frozen_account(frozen)
    if not isinstance(account, Mapping):
        return f"as recorded when the feature completed: {account}"
    lines = [
        "as recorded when the feature completed (never changed afterwards):",
        f"  calls whose use was not known then: {account['calls_not_known_then']}",
    ]
    for role, totals in account["by_role"].items():
        lines.append(f"  the {_shown(role)}: {totals['calls']} call(s)")
        lines.append(
            f"    tokens: in {totals['input_tokens']}, out {totals['output_tokens']}, cache "
            f"read {totals['cache_read_tokens']}, cache written {totals['cache_write_tokens']}"
            + (
                f"  ({totals['calls_with_no_use_reported']} call(s) reported no use)"
                if totals["calls_with_no_use_reported"]
                else ""
            )
        )
        lines.append(f"    {LABEL}: {totals['charged_by_the_provider_usd']}")
        for each in totals["estimated_by_relay"]:
            if each["price_table"] == NOT_ON_RECORD:
                lines.append(
                    f"    estimated by Relay (an estimate): {each['usd']}"
                    + (f" over {each['calls']} call(s)" if each["calls"] != NOT_ON_RECORD else "")
                    + ". This summary was "
                    "written before estimates were kept by price table: which table, or "
                    "tables, made it is not on record"
                )
            else:
                lines.append(
                    f"    estimated by Relay (an estimate, price table "
                    f"{_shown(each['price_table'])}): {each['usd']} USD over "
                    f"{each['calls']} call(s)"
                )
        if totals["calls_with_no_estimate"] not in (0, NOT_ON_RECORD):
            lines.append(f"    calls Relay could not estimate: {totals['calls_with_no_estimate']}")
    return "\n".join(lines)
