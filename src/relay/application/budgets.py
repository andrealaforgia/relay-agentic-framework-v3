"""Budgets: what a scope may use, as Relay measures it.

A budget is set by the Product Owner for a project, a feature or a story. It bounds
calls always, and cost and tokens where they can be known. Cost is in US dollars at API
prices: on a subscription it is use against the plan's limits, not a bill (D-20, D-22).

A call is bound, where it is admitted, to the budgets in force for its scopes, and
counted as a call there. What it used is added to those budgets, once, when it is known.
A budget is exhausted in the transaction that makes it reach a limit, whichever that is:
the admission of its last call, the record of a call's use, or a change of its limits.
From then its scope is stopped, as by a pause, until it is raised: `standing()` says so.

Every caller here holds the project's gate lock exclusively, so that a stop is
established in one order with every approval and release (S6-2.1).
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from psycopg.types.json import Jsonb

from relay.application.assignments import revoke_unstarted_grants
from relay.persistence.database import Connection
from relay.persistence.ledger import append_event

PROJECT, FEATURE, STORY = "project", "feature", "story"
# Claude's four counters, as `relay costs` sums them. Another provider's counters are
# kept under their own names, and not added in (S6-1.3).
_COUNTED = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens")


class BudgetRefused(Exception):
    """A budget cannot be set as asked."""


@dataclass(frozen=True)
class Limits:
    calls: int
    cost_usd: Decimal | None = None
    tokens: int | None = None


@dataclass(frozen=True)
class Use:
    """What one call turned out to have used, as far as it is known."""

    # None: no price for it, from the provider or from Relay.
    cost_usd: Decimal | None
    # Of Claude's four counters, what was reported, and whether all four were.
    tokens: int
    tokens_complete: bool = True
    # What a provider counted under names of its own.
    counters: Mapping[str, int] | None = None


# The most a limit may be: what the columns hold.
MOST_CALLS, MOST_TOKENS = 2**31 - 1, 2**63 - 1


def _count(value: Any) -> int | None:
    """A count a provider reported, if it is one: a whole number, not negative. What is
    not is kept in the call's own record as evidence, and is no part of what a budget
    enforces (S6-S1-1.2)."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _cost(value: Any) -> Decimal | None:
    if value is None:
        return None
    try:
        cost = Decimal(str(value))
    except ArithmeticError, ValueError:
        return None
    return cost if cost.is_finite() and cost >= 0 else None


def _known(lines: Sequence[Mapping[str, Any]], name: str) -> bool:
    of_models = [each for each in lines if each.get("model") is not None]
    of_the_call = [each for each in lines if each.get("model") is None]
    return any(_count(each.get(name)) is not None for each in of_the_call) or (
        bool(of_models) and all(_count(each.get(name)) is not None for each in of_models)
    )


def use_of(
    usage: Sequence[Mapping[str, Any]] | None,
    provider_cost_usd: Decimal | None,
    estimated_cost_usd: Decimal | None,
    *,
    never_started: bool = False,
) -> Use:
    """A call's use from what was recorded of it. One proved never to have started used
    nothing, and that is known (S6-3.4). Tokens are what was reported of Claude's four
    counters, summed, with whether the report was whole: a partial report still counts
    for what it says (S6-S1-1.1). A cost that is negative or not finite is no cost."""
    if never_started:
        return Use(Decimal(0), 0)
    # The provider's figure if it is one that can be, else Relay's estimate if that is:
    # a figure that cannot be does not hide one that can (S6-S1-2.5).
    priced = _cost(provider_cost_usd)
    if priced is None:
        priced = _cost(estimated_cost_usd)
    lines = [each for each in usage or () if isinstance(each, Mapping)]
    reported = [_count(each.get(name)) for each in lines for name in _COUNTED]
    counters: dict[str, int] = {}
    for each in lines:
        own = each.get("provider_counters")
        for name, value in own.items() if isinstance(own, Mapping) else ():
            counted = _count(value)
            if counted is not None:
                counters[str(name)] = counters.get(str(name), 0) + counted
    return Use(
        priced,
        sum(each for each in reported if each is not None),
        # Whole if each of the four is known for the call: said by the line that speaks
        # for the call and no one model, or by every line of a model (S6-S1-3.2).
        all(_known(lines, name) for name in _COUNTED),
        counters or None,
    )


async def _in_force(
    connection: Connection, project_id: str, feature_id: str | None, story_id: str | None
) -> list[dict[str, Any]]:
    """The budgets a call for this work draws on, locked, the widest first."""
    return await (
        await connection.execute(
            "SELECT * FROM budgets WHERE project_id = %s AND (scope = 'project' "
            "OR (scope = 'feature' AND scope_id = %s) OR (scope = 'story' AND scope_id = %s)) "
            "ORDER BY CASE scope WHEN 'project' THEN 0 WHEN 'feature' THEN 1 ELSE 2 END "
            "FOR UPDATE",
            (project_id, feature_id or "", story_id or ""),
        )
    ).fetchall()


def _named(budget: Mapping[str, Any]) -> str:
    return (
        "the project" if budget["scope"] == PROJECT else f"{budget['scope']} {budget['scope_id']}"
    )


def _reached(budget: Mapping[str, Any]) -> list[str]:
    """Which of its limits a budget has reached."""
    reached = []
    if budget["calls_used"] >= budget["calls_limit"]:
        reached.append("calls")
    if budget["cost_limit_usd"] is not None and budget["cost_used_usd"] >= budget["cost_limit_usd"]:
        reached.append("cost")
    if budget["tokens_limit"] is not None and budget["tokens_used"] >= budget["tokens_limit"]:
        reached.append("tokens")
    return reached


async def exhausted_for(
    connection: Connection, project_id: str, feature_id: str | None, story_id: str | None
) -> str | None:
    """Why a call for this work may not be admitted, if a budget it would draw on is used
    up; None if none is."""
    used_up = [each for each in await _in_force(connection, project_id, feature_id, story_id)
               if each["occasion_id"] is not None]  # fmt: skip
    if not used_up:
        return None
    return " and ".join(f"the budget of {_named(each)} is used up" for each in used_up)


async def draw(
    connection: Connection,
    project_id: str,
    feature_id: str | None,
    story_id: str | None,
    call_id: uuid.UUID,
) -> None:
    """Bind an admitted call to the budgets in force for its work, and count it. The
    call that reaches a budget's call limit is admitted, and the stop is set with it."""
    for budget in await _in_force(connection, project_id, feature_id, story_id):
        bound = await (
            await connection.execute(
                "INSERT INTO budget_draws (budget_id, call_id) VALUES (%s, %s) "
                "ON CONFLICT DO NOTHING RETURNING call_id",
                (budget["budget_id"], call_id),
            )
        ).fetchone()
        if bound is None:
            continue
        now = await (
            await connection.execute(
                "UPDATE budgets SET calls_used = calls_used + 1 WHERE budget_id = %s RETURNING *",
                (budget["budget_id"],),
            )
        ).fetchone()
        assert now is not None
        await _settle_state(connection, now)


async def settle(connection: Connection, call_id: uuid.UUID, use: Use) -> None:
    """Add what a call used to the budgets it was bound to at its admission, once,
    whenever it is known and whatever has become of its work since (S6-2.3)."""
    drawn = await (
        await connection.execute(
            "UPDATE budget_draws d SET settled = true FROM budgets b "
            "WHERE d.call_id = %s AND NOT d.settled AND b.budget_id = d.budget_id "
            "RETURNING d.budget_id",
            (call_id,),
        )
    ).fetchall()
    for each in drawn:
        await connection.execute(
            "SELECT 1 FROM budgets WHERE budget_id = %s FOR UPDATE", (each["budget_id"],)
        )
        now = await (
            await connection.execute(
                "UPDATE budgets SET cost_used_usd = cost_used_usd + %s, "
                "tokens_used = tokens_used + %s, "
                "calls_of_unknown_cost = calls_of_unknown_cost + %s, "
                "calls_with_incomplete_tokens = calls_with_incomplete_tokens + %s, "
                "provider_counters = (SELECT coalesce(jsonb_object_agg(name, total), '{}') "
                "FROM (SELECT name, sum(value::bigint) AS total FROM (SELECT * FROM "
                "jsonb_each_text(provider_counters) UNION ALL SELECT * FROM "
                "jsonb_each_text(%s)) both_of(name, value) GROUP BY name) summed) "
                "WHERE budget_id = %s RETURNING *",
                (
                    use.cost_usd or Decimal(0),
                    use.tokens,
                    int(use.cost_usd is None),
                    int(not use.tokens_complete),
                    Jsonb(dict(use.counters or {})),
                    each["budget_id"],
                ),
            )
        ).fetchone()
        assert now is not None
        await _settle_state(connection, now)


async def _settle_state(
    connection: Connection, budget: Mapping[str, Any], *, by_a_person: bool = False
) -> None:
    """Bring a budget's stop into line with its limits and its use: exhausted, with a new
    occasion, when it reaches one while available. A further limit reached while
    exhausted opens nothing new (S6-2.2). It becomes available again only where a person
    changed its limits and none is then reached: nothing a provider reports lifts a stop
    (S6-S1-1.2)."""
    reached = _reached(budget)
    if reached and budget["occasion_id"] is None:
        cancelled = budget["scope"] != PROJECT and await _is_cancelled(connection, budget)
        if cancelled:
            # Nothing is left to resume in a feature that was cancelled: its budget, and
            # its stories', stop nothing and ask nobody (S6-2.3).
            return
        occasion = uuid.uuid7()
        await connection.execute(
            "INSERT INTO budget_occasions (occasion_id, budget_id, project_id) VALUES (%s, %s, %s)",
            (occasion, budget["budget_id"], budget["project_id"]),
        )
        await connection.execute(
            "UPDATE budgets SET occasion_id = %s WHERE budget_id = %s",
            (occasion, budget["budget_id"]),
        )
        # As a pause does: a grant in the scope that has had no effect is taken back, so
        # that nobody goes on under one from before the stop, and whoever is alive when
        # it lifts may take the work (S6-S1-1.8). The call whose admission reached the
        # limit has had its first effect, and keeps its grant.
        await _take_back_unstarted(connection, budget)
        await append_event(
            connection,
            budget["project_id"],
            "budget.exhausted",
            subject_id=budget["scope_id"] or None,
            payload={**_facts(budget), "occasion_id": str(occasion), "reached": reached},
        )
    elif not reached and budget["occasion_id"] is not None and by_a_person:
        await _close(connection, budget, "raised")


async def raises(
    connection: Connection, project_id: str, scope: str, scope_id: str, limits: Limits
) -> bool:
    """Whether these limits allow more of something than the budget's own, and less of
    nothing: what a raise is (S6-S1-3.5). No limit is the most there is."""
    now = await (
        await connection.execute(
            "SELECT calls_limit, cost_limit_usd, tokens_limit FROM budgets "
            "WHERE project_id = %s AND scope = %s AND scope_id = %s",
            (project_id, scope, scope_id),
        )
    ).fetchone()
    if now is None:
        return False

    def most(limit: Any) -> Decimal:
        return Decimal("Infinity") if limit is None else Decimal(str(limit))

    was = (most(now["calls_limit"]), most(now["cost_limit_usd"]), most(now["tokens_limit"]))
    would_be = (most(limits.calls), most(limits.cost_usd), most(limits.tokens))
    return would_be != was and all(new >= old for new, old in zip(would_be, was, strict=True))


async def _take_back_unstarted(connection: Connection, budget: Mapping[str, Any]) -> None:
    project_id, scope, scope_id = budget["project_id"], budget["scope"], budget["scope_id"]
    if scope == FEATURE:
        await revoke_unstarted_grants(connection, project_id, scope_id)
        return
    if scope == STORY:
        of = await (
            await connection.execute(
                "SELECT feature_id FROM stories WHERE project_id = %s AND story_id = %s",
                (project_id, scope_id),
            )
        ).fetchone()
        if of is not None:
            await revoke_unstarted_grants(connection, project_id, of["feature_id"], scope_id)
        return
    features = await (
        await connection.execute(
            "SELECT feature_id FROM features WHERE project_id = %s ORDER BY feature_id",
            (project_id,),
        )
    ).fetchall()
    for each in features:
        await revoke_unstarted_grants(connection, project_id, each["feature_id"])


async def _close(connection: Connection, budget: Mapping[str, Any], how: str) -> None:
    await connection.execute(
        "UPDATE budget_occasions SET closed_at = clock_timestamp(), closed_by = %s "
        "WHERE occasion_id = %s",
        (how, budget["occasion_id"]),
    )
    await connection.execute(
        "UPDATE budgets SET occasion_id = NULL WHERE budget_id = %s", (budget["budget_id"],)
    )
    await append_event(
        connection,
        budget["project_id"],
        "budget.available",
        subject_id=budget["scope_id"] or None,
        payload={**_facts(budget), "occasion_id": str(budget["occasion_id"]), "how": how},
    )


async def _is_cancelled(connection: Connection, budget: Mapping[str, Any]) -> bool:
    row = await (
        await connection.execute(
            "SELECT f.closed_by = 'cancelled' AS cancelled FROM features f WHERE f.project_id = %s "
            "AND f.feature_id = CASE WHEN %s = 'feature' THEN %s ELSE (SELECT s.feature_id "
            "FROM stories s WHERE s.project_id = %s AND s.story_id = %s) END",
            (
                budget["project_id"],
                budget["scope"],
                budget["scope_id"],
                budget["project_id"],
                budget["scope_id"],
            ),
        )
    ).fetchone()
    return bool(row and row["cancelled"])


def _facts(budget: Mapping[str, Any]) -> dict[str, Any]:
    """A budget as it stands, for the ledger and for whoever is shown it. Cost is said
    with what it does not include, never as if it were whole (PO-9)."""
    return {
        "budget_id": str(budget["budget_id"]),
        "scope": budget["scope"],
        "scope_id": budget["scope_id"] or None,
        "revision": budget["revision"],
        "limits": {
            "calls": budget["calls_limit"],
            "cost_usd": None if budget["cost_limit_usd"] is None else str(budget["cost_limit_usd"]),
            "tokens": budget["tokens_limit"],
        },
        "used": {
            "calls": budget["calls_used"],
            "cost_usd_known": str(budget["cost_used_usd"]),
            "calls_of_unknown_cost": budget["calls_of_unknown_cost"],
            "tokens_known": budget["tokens_used"],
            "calls_with_incomplete_tokens": budget["calls_with_incomplete_tokens"],
            # Under the provider's own names, and no part of the token figure.
            "other_counters": dict(budget["provider_counters"] or {}),
        },
    }


async def set_limits(
    connection: Connection,
    project_id: str,
    scope: str,
    scope_id: str,
    limits: Limits,
    by: str,
) -> dict[str, Any]:
    """Set a scope's budget, or change the limits of the one it has, keeping its period:
    what was used stays used (S6-1.1). A limit at or below what is used exhausts it there
    and then; one that leaves no limit reached lifts its stop (S6-3.1)."""
    if scope not in (PROJECT, FEATURE, STORY):
        raise BudgetRefused(f"a budget is a project's, a feature's or a story's, not {scope!r}")
    if limits.calls < 0 or (limits.tokens is not None and limits.tokens < 0):
        raise BudgetRefused("a limit cannot be negative")
    if limits.cost_usd is not None and (not limits.cost_usd.is_finite() or limits.cost_usd < 0):
        raise BudgetRefused("a limit on cost is a number, and cannot be negative")
    if limits.calls > MOST_CALLS or (limits.tokens is not None and limits.tokens > MOST_TOKENS):
        # More than a budget can hold (S6-S1-1.9).
        raise BudgetRefused(f"a budget holds at most {MOST_CALLS} calls and {MOST_TOKENS} tokens")
    if scope != PROJECT and not await _exists(connection, project_id, scope, scope_id):
        raise BudgetRefused(f"there is no {scope} {scope_id} in {project_id}")
    budget = await (
        await connection.execute(
            "INSERT INTO budgets (budget_id, project_id, scope, scope_id, calls_limit, "
            "cost_limit_usd, tokens_limit, set_by) VALUES (%s, %s, %s, %s, %s, %s, %s, %s) "
            "ON CONFLICT (project_id, scope, scope_id) DO UPDATE SET "
            "calls_limit = EXCLUDED.calls_limit, cost_limit_usd = EXCLUDED.cost_limit_usd, "
            "tokens_limit = EXCLUDED.tokens_limit, set_by = EXCLUDED.set_by, "
            "set_at = clock_timestamp(), revision = budgets.revision + 1 RETURNING *",
            (
                uuid.uuid7(),
                project_id,
                scope,
                scope_id if scope != PROJECT else "",
                limits.calls,
                limits.cost_usd,
                limits.tokens,
                by,
            ),
        )
    ).fetchone()
    assert budget is not None
    await append_event(
        connection,
        project_id,
        "budget.set",
        subject_id=budget["scope_id"] or None,
        payload={**_facts(budget), "by": by},
    )
    await _settle_state(connection, budget, by_a_person=True)
    now = await (
        await connection.execute(
            "SELECT * FROM budgets WHERE budget_id = %s", (budget["budget_id"],)
        )
    ).fetchone()
    assert now is not None
    return {**_facts(now), "exhausted": now["occasion_id"] is not None, "reached": _reached(now)}


async def _exists(connection: Connection, project_id: str, scope: str, scope_id: str) -> bool:
    table, column = ("features", "feature_id") if scope == FEATURE else ("stories", "story_id")
    row = await (
        await connection.execute(
            f"SELECT 1 FROM {table} WHERE project_id = %s AND {column} = %s",
            (project_id, scope_id),
        )
    ).fetchone()
    return row is not None


async def of_project(connection: Connection, project_id: str) -> list[dict[str, Any]]:
    """Every budget of the project as it stands, the widest first."""
    rows = await (
        await connection.execute(
            "SELECT b.*, (SELECT count(*) FROM budget_draws d WHERE d.budget_id = b.budget_id "
            "AND NOT d.settled) AS unresolved FROM budgets b WHERE b.project_id = %s "
            "ORDER BY CASE scope WHEN 'project' THEN 0 WHEN 'feature' THEN 1 ELSE 2 END, scope_id",
            (project_id,),
        )
    ).fetchall()
    return [
        {
            **_facts(each),
            # Admitted, and not yet known to have ended: each has its call counted, and
            # nothing of what it will have used. Apart from calls that ended with no
            # price (S6-S1-1.6).
            "calls_unresolved": each["unresolved"],
            "exhausted": each["occasion_id"] is not None,
            "occasion_id": None if each["occasion_id"] is None else str(each["occasion_id"]),
            "reached": _reached(each),
        }
        for each in rows
    ]


async def retire_for_cancelled(connection: Connection, project_id: str, feature_id: str) -> None:
    """A cancelled feature's budget, and its stories', ask nobody anything more: an
    occasion open for one is closed, and what a person prepared from it is stale
    (S6-3.3)."""
    open_ones = await (
        await connection.execute(
            "SELECT * FROM budgets WHERE project_id = %s AND occasion_id IS NOT NULL "
            "AND ((scope = 'feature' AND scope_id = %s) OR (scope = 'story' AND scope_id IN "
            "(SELECT story_id FROM stories WHERE project_id = %s AND feature_id = %s))) FOR UPDATE",
            (project_id, feature_id, project_id, feature_id),
        )
    ).fetchall()
    for each in open_ones:
        await _close(connection, each, "its feature was cancelled")
