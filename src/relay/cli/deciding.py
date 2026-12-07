"""The Product Owner's decisions, as commands.

Each resolves what it is about from the record as it stands now, shows that on the
controlling terminal, reads the passphrase there, and only then asks the service, under
a request identity that was taken before anything was asked. The service's receipt is
what the command prints: the same request sent again is given the same receipt.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from relay.application import budgets
from relay.application.inbox import (
    BUDGET_USED_UP,
    COUNTERPART_NEEDED,
    FINAL_CHECK,
    GATE,
    PARKED_CALL,
    QUESTION,
    REFUSED_PUSH,
    Inbox,
    Item,
)
from relay.application.stories import MOST_CALLS_AT_ONCE, closure_in, live_review, standings_in
from relay.cli import journal
from relay.cli.terminal import visible
from relay.domain.story import (
    HumanAction,
    Principal,
    PrincipalKind,
    Receipt,
    StoryState,
    permits_behaviour_work,
)
from relay.runtime import Relay

PRODUCT_OWNER = Principal(PrincipalKind.HUMAN, "product-owner")

# The verbs that carry words of the person's own, and which.
TAKES_TEXT = (
    "answer", "replace-decision", "start", "extend", "budget", "raise", "autonomy", "logs",
    "ingest",
)  # fmt: skip
TAKES_A_REASON = ("request-changes", "reject", "retry", "pause", "cancel")

VERBS = (
    "approve",
    "request-changes",
    "reject",
    "retry",
    "set-aside",
    "answer",
    "replace-decision",
    "pause",
    "resume",
    "cancel",
    "start",
    "waive",
    "raise",
    "extend",
)


class CannotDecide(Exception):
    """There is nothing here that this can be done to, and it says why."""


@dataclass(frozen=True)
class Decision:
    """One thing a person is about to decide: what they are shown of it, what it is held
    to, and how it is carried out once they have confirmed."""

    verb: str
    # Shown on the terminal the passphrase is then read from.
    shown: str
    # What identifies exactly this decision: the same request sent again has the same.
    asked: str
    # A digest of the record as shown, for a decision prepared now and confirmed later.
    basis: str
    carry_out: Callable[[str], Awaitable[Receipt]]
    # The whole identity of what it is about, however the person named it: what a
    # prepared action keeps, so that it means the same thing when it is confirmed.
    target_id: str = ""
    # In Relay's own words and from identifiers only: what the passphrase is asked for.
    to: str = ""
    # The same basis as earlier builds of Relay worked it out: an action one of them
    # prepared is not stale merely because this build describes the record another way.
    also: tuple[str, ...] = ()


def _evidence(item: Item) -> str:
    # JSON shows every control character below a space as an escape, and everything
    # beyond ASCII too: what a model or a repository wrote cannot drive the terminal.
    return json.dumps(item.evidence, indent=2, sort_keys=True, default=str).replace(
        "\x7f", "\\u007f"
    )


async def resolve(
    relay: Relay,
    project_id: str,
    verb: str,
    target: str,
    text: str | None = None,
    reason: str | None = None,
    analysis: int | None = None,
) -> Decision:
    """What this verb on this target is, as the record has it now. Refuses what cannot be
    done to it, naming what can. `analysis`: for a start, the version of the Interpreter's
    analysis whose words `text` is."""
    # What each verb has a place for, asked before anything else: a word that is taken
    # is shown, decided on and recorded, and a word with no place is refused here,
    # before a code is given for it or a passphrase asked.
    if (text or "").strip() and verb not in TAKES_TEXT:
        raise CannotDecide(f"to {verb} carries no text: say it again without {text!r}")
    if (reason or "").strip() and verb not in TAKES_A_REASON:
        raise CannotDecide(f"to {verb} carries no reason: say it again without --reason")
    if verb == "start":
        problem = (text or "").strip()
        if not problem:
            raise CannotDecide("a feature starts from a stated problem")

        started_from = {"problem": problem}
        if analysis is not None:
            # Which version was adopted is part of what is confirmed and of what is
            # recorded: two versions that say the same thing are still two.
            started_from["analysis"] = str(analysis)

        async def start(request_id: str) -> Receipt:
            return await relay.stories.start_feature(
                project_id, HumanAction(PRODUCT_OWNER, request_id, "", "start", started_from)
            )

        source = (
            "this problem"
            if analysis is None
            else f"version {analysis} of the Interpreter's analysis, which a model wrote "
            "and you are adopting as the problem"
        )
        named = "" if analysis is None else f":analysis:{analysis}"
        return Decision(
            verb, f"Start a feature in {project_id} from {source}:\n\n  {visible(problem)}\n",
            f"{project_id}:start:{problem}{named}", f"start:{problem}{named}", start,
            "", f"start a feature in {project_id}",
        )  # fmt: skip
    if verb in ("pause", "resume", "cancel"):
        return await _on_a_feature(relay, project_id, verb, target, reason)
    if verb == "replace-decision":
        return await _on_a_decision(relay, project_id, target, text)
    if verb == "extend":
        return await _on_a_review(relay, project_id, target, text)
    if verb == "budget":
        return await _on_a_budget(relay, project_id, target, text)
    if verb == "autonomy":
        return await _on_autonomy(relay, project_id, target, text)
    if verb == "logs":
        return await _on_logs(relay, project_id, text)
    if verb == "ingest":
        return await _on_ingest(relay, project_id, text)
    item = await Inbox(relay.pool).item(project_id, target)
    if verb == "raise":
        # A budget that is used up, raised from its item: bound to that exhaustion, by its
        # whole identity, from here to the transaction that decides (S6-S1-2.1). Named as
        # the inbox names what is open (S6-S1-3.1); or, once it has closed, by the whole
        # of its identity, as a prepared raise keeps it, and answered stale (S6-S1-2.2).
        if item is not None and item.kind == BUDGET_USED_UP:
            return await _on_a_budget(
                relay, project_id, item.evidence["scope"], text, "raise", item.item_id
            )
        async with relay.pool.connection() as connection:
            closed = await (
                await connection.execute(
                    "SELECT CASE b.scope WHEN 'project' THEN 'project' ELSE b.scope || ':' || "
                    "b.scope_id END AS scope FROM budget_occasions o JOIN budgets b "
                    "USING (budget_id) WHERE o.project_id = %s AND o.occasion_id::text = %s",
                    (project_id, target),
                )
            ).fetchone()
        if closed is None:
            raise CannotDecide(
                f"nothing waiting in {project_id} is a used-up budget named {target!r}: see "
                "`relay inbox`, or set a budget by its scope with `relay budget set`"
            )
        return await _on_a_budget(relay, project_id, closed["scope"], text, "raise", target)
    if item is None:
        if verb == "reject":
            return await _on_a_story_at_work(relay, project_id, target, reason)
        raise CannotDecide(
            f"nothing waiting in {project_id} is {target!r}: see `relay inbox` for what is"
        )
    allowed = item.actions
    if verb not in allowed:
        raise CannotDecide(
            f"{item.about} is not something to {verb}: it can be "
            f"{', '.join(allowed[:-1]) + ' or ' + allowed[-1] if len(allowed) > 1 else allowed[0]}"
        )
    needs_reason = verb in ("request-changes", "reject") or (
        verb == "retry" and item.kind == REFUSED_PUSH
    )
    if needs_reason and not (reason or "").strip():
        raise CannotDecide(f"to {verb} this, say why with --reason")
    if verb == "answer" and not (text or "").strip():
        raise CannotDecide("an answer says something")
    # Every word that is taken reaches the decision and its receipt, and no word is
    # taken that the decision has no place for: nothing is shown to the person as part
    # of what they confirm and then dropped, or refused after the passphrase was asked.
    if (reason or "").strip() and not needs_reason:
        raise CannotDecide(
            f"to {verb} {item.about} carries no reason: say it again without --reason"
        )
    if (text or "").strip() and verb != "answer":
        raise CannotDecide(f"to {verb} this carries no text: say it again without {text!r}")
    # Trimmed once, here: what is shown, what is decided on, what the receipt records
    # and what a request sent again is compared with are the same words.
    said = ((text if verb == "answer" else reason) or "").strip()
    shown = (
        f"In {project_id}, you are about to {verb}: {item.about}\n\n{_evidence(item)}\n"
        + (f"\nYou say: {visible(said.strip())}\n" if said.strip() else "")
        + f"\n(item {item.item_id}, as shown: {item.basis})\n"
    )

    async def carry_out(request_id: str) -> Receipt:
        def by(action: str, **payload: str) -> HumanAction:
            return HumanAction(PRODUCT_OWNER, request_id, item.item_id, action, payload)

        if item.kind in (GATE, FINAL_CHECK):
            action = verb.replace("-", "_")
            return await relay.features.decide(by(action, **({"reason": said} if said else {})))
        if item.kind == QUESTION:
            return await relay.decisions.answer(by("answer", text=said))
        if item.kind == COUNTERPART_NEEDED:
            # Held to all the person was shown of the review.
            return await relay.stories.decide_review(project_id, by(verb, as_seen=item.basis))
        if item.kind == PARKED_CALL:
            # Held, where the retry is authorised, to all the person was shown of the
            # work: a bill that arrives late for an earlier call changes what they saw.
            return await relay.invocations.decide(by(verb.replace("-", "_"), as_seen=item.basis))
        assert item.kind == REFUSED_PUSH
        # The receipt is committed with the retry it allows: sent again, this request is
        # given it, though the item is by then no longer waiting.
        receipt = await relay.features.retry_integration(
            project_id,
            item.evidence["behaviour"],
            said,
            request_id,
            uuid.UUID(item.item_id),
            by("retry", reason=said),
        )
        assert receipt is not None
        return receipt

    return Decision(
        verb, shown, f"{project_id}:{verb}:{item.item_id}:{said}", item.basis, carry_out,
        item.item_id, f"{verb} {item.kind.replace('_', ' ')} {item.handle} in {project_id}",
    )  # fmt: skip


async def _on_autonomy(
    relay: Relay, project_id: str, feature_id: str, asked: str | None
) -> Decision:
    """Turn a feature's policy on, with its limits, or off. `asked` is `off`, or `on` and
    stories, hours, cost, retries and findings, each a number or `none`. Said in full
    before it is confirmed: what Relay will approve, and what stays the person's."""
    from relay.application import autonomy

    typed = (asked or "").split("|")
    turning_on = typed[0] == "on" and len(typed) == 6
    if not turning_on and typed != ["off"]:
        raise CannotDecide("autonomy is turned `on`, with its limits, or `off`")
    async with relay.pool.connection() as connection:
        known = await (
            await connection.execute(
                "SELECT closed_by FROM features WHERE project_id = %s AND feature_id = %s",
                (project_id, feature_id),
            )
        ).fetchone()
        if known is None:
            raise CannotDecide(f"there is no feature {feature_id} in {project_id}")
        # Read once: what is shown and what the decision is held to are of the same row
        # (S6-S2-2.1).
        last = await autonomy.latest(connection, project_id, feature_id)
        now = last if last is not None and last["state"] == "on" else None
        counted = await autonomy.counted(connection, now) if now else None
    revision = now["revision"] if now else 0
    # The latest revision there has been, and how it stands: what the decision is held to
    # (S6-S2-1.3).
    as_shown = f"{last['revision']}:{last['state']}" if last else "0"
    if not turning_on:
        if now is None:
            raise CannotDecide(f"no autonomy policy is in force for {feature_id}")
        shown = (
            f"In {project_id}, you are about to turn autonomy off for {feature_id}.\n\n"
            f"Revision {revision} has approved {now['stories_approved']} of "
            f"{now['stories_limit']} story(ies). From now every story gate of {feature_id} "
            "waits for you. Work under way goes on.\n"
        )
        payload = {"revision": as_shown}
        action = "autonomy_off"
    else:
        stories, hours, cost, retries, findings = typed[1:]
        try:
            bounds = autonomy.Bounds(
                int(stories),
                None if hours == "none" else Decimal(hours),
                None if cost == "none" else Decimal(cost),
                None if retries == "none" else int(retries),
                None if findings == "none" else int(findings),
            )
        except ValueError, ArithmeticError:
            raise CannotDecide(
                "a policy's limits are numbers: --stories, --retries and --findings whole"
            ) from None
        if (
            bounds.stories <= 0
            or bounds.stories > 2**31 - 1
            or (
                bounds.hours is not None
                and not (bounds.hours.is_finite() and 0 < bounds.hours <= autonomy.MOST_HOURS)
            )
            or (
                bounds.cost_usd is not None
                and not (bounds.cost_usd.is_finite() and bounds.cost_usd >= 0)
            )
            or any(
                each is not None and not 0 <= each <= 2**31 - 1
                for each in (bounds.retries, bounds.findings)
            )
        ):
            raise CannotDecide(
                f"--stories and --hours are above nought, --hours at most {autonomy.MOST_HOURS}, and "
                "no limit is negative"
            )
        shown = (
            f"In {project_id}, you are about to turn autonomy on for {feature_id}.\n\n"
            f"Relay will approve up to {bounds.stories} story(ies) without you, each only if "
            "the Analyst's assessment of it says `met`. The story after the last of them "
            "will be started, and its approval will wait for you.\n\n"
            "It approves story gates and nothing else. Roadmaps, questions, parked calls, "
            "refused pushes, failed final checks, reviews that need a counterpart and budgets "
            "stay yours, and a gate already waiting for you stays yours.\n\n"
            "It ends, and the next gate waits for you, when the first of these is reached:\n"
            f"  stories:  {bounds.stories} approved\n"
            + (f"  hours:    {bounds.hours}, by the clock, from now\n" if bounds.hours else "")
            + (
                f"  cost:     {bounds.cost_usd} US dollars at API prices (use, not a bill). "
                "A gate is approved only if the cost of every call under the policy is "
                "known: one call with no price, a Codex call say, and every later gate "
                "waits for you\n"
                if bounds.cost_usd is not None
                else ""
            )
            + (
                f"  retries:  {bounds.retries} call(s) that gave nothing\n"
                if bounds.retries is not None
                else ""
            )
            + (
                f"  findings: {bounds.findings} raised in review\n"
                if bounds.findings is not None
                else ""
            )
            + (
                f"\nThis replaces revision {revision}, in force now. What it has left, which "
                "is not carried over:\n"
                f"  stories:  {now['stories_limit'] - now['stories_approved']} of "
                f"{now['stories_limit']}\n"
                + (
                    f"  hours:    until {now['deadline']:%Y-%m-%d %H:%M %Z}\n"
                    if now["deadline"]
                    else ""
                )
                + (
                    f"  cost:     {counted['cost_usd_known']} known used of "
                    f"{now['cost_limit_usd']} US dollars; {counted['calls_of_unknown_cost']} "
                    "call(s) of unknown cost\n"
                    if now["cost_limit_usd"] is not None
                    else ""
                )
                + (
                    f"  retries:  {counted['retries']} counted of {now['retries_limit']}\n"
                    if now["retries_limit"] is not None
                    else ""
                )
                + (
                    f"  findings: {counted['findings']} counted of {now['findings_limit']}\n"
                    if now["findings_limit"] is not None
                    else ""
                )
                if now and counted
                else ""
            )
        )
        payload = {
            "stories": stories, "hours": hours, "cost_usd": cost, "retries": retries,
            "findings": findings, "revision": as_shown,
        }  # fmt: skip
        action = "autonomy_on"

    async def carry_out(request_id: str) -> Receipt:
        return await relay.features.autonomy(
            project_id, HumanAction(PRODUCT_OWNER, request_id, feature_id, action, payload)
        )

    return Decision(
        "autonomy", shown, f"{project_id}:autonomy:{feature_id}:{asked}",
        f"autonomy:{feature_id}:{as_shown}", carry_out, feature_id,
        f"turn autonomy {'on' if turning_on else 'off'} for {feature_id} in {project_id}",
    )  # fmt: skip


async def _on_ingest(relay: Relay, project_id: str, asked: str | None) -> Decision:
    """Approve a provider for the project's source, withdraw that, or set a run's
    allowance of ingestion calls. `asked` is `allow`, the provider, the days and whether
    uncommitted source is covered; `disallow` and the provider; or `limit`, the run, the
    calls and the cost. Said in full before it is confirmed: what may leave the project,
    to where, until when, and what a withdrawal does not undo (D-34)."""
    from relay.ingest import approvals
    from relay.ingest.runs import Refused as IngestRefused

    typed = (asked or "").split("|")
    doing = typed[0]
    try:
        if doing == "release" and len(typed) == 2:
            from relay.ingest import calls as ingest_calls

            async with relay.pool.connection() as connection:
                row = await ingest_calls.releasable(connection, project_id, typed[1])
            identity = str(row["call_id"])
            where = row["process_host"] or "a host Relay did not record"
            shown = (
                f"In {project_id}, you are about to release ingestion call {identity} of run "
                f"{row['run_id']}.\n\n"
                f"It was made on {where} at {row['started_at']:%Y-%m-%d %H:%M:%S %Z}, with owner "
                f"token {row['issued_token']}. Its deadline passed at "
                f"{row['gives_up_at']:%Y-%m-%d %H:%M:%S %Z}, and its caller is gone. Whether its "
                "provider has ended is not known: it may still be running, and spending.\n\n"
                "What a release does: you say its provider has ended, and the run may admit its "
                "next call. It does not record that the provider ended, and Relay still looks "
                "for it on the host it was made on; if that host returns, its next ingest "
                "command ends what it finds and records the end.\n\n"
                "What it does not do: it ends nothing, and counts no cost as known.\n"
            )
            action = "ingest_release"
            payload = {"asked": asked or "", "call": identity,
                       "as_shown": ingest_calls.release_as_shown(row)}  # fmt: skip
            to = f"release ingestion call {identity} of {project_id}"
            basis = f"ingest:release:{payload['as_shown']}"
        elif doing == "limit" and len(typed) == 4:
            run, calls, cost = typed[1], typed[2], typed[3]
            approvals.limit_of(calls, money=False)
            approvals.limit_of(cost, money=True)
            async with relay.pool.connection() as connection:
                found = await approvals.allowance(connection, project_id, run)
            if found is None:
                raise CannotDecide(f"{project_id} has no ingestion run {run}")
            identity = str(found["run_id"])
            now_calls, now_cost = found["call_limit"], found["cost_limit_usd"]
            asked_for = found["configuration"].get("budget")
            shown = (
                f"In {project_id}, you are about to set what ingestion run {identity} may "
                "spend on calls to a model.\n\n"
                f"Now: {'no allowance: it can make no call' if now_calls is None else f'{now_calls} call(s) in all'}"
                + ("" if now_cost is None else f", and at most ${now_cost} at API prices")
                + f". Admitted so far: {found['calls_admitted']}.\n"
                f"To be: calls {calls}; cost {cost}. `keep` leaves a limit as it is, and "
                "`none` takes the limit on cost away. What has been admitted is kept.\n\n"
                "A limit on cost is of what Relay can price, at API prices: it is not your "
                "bill, and a call whose cost is not known counts against calls only.\n"
                + (
                    f"\nWhen the run was made, --budget {asked_for} was recorded. That was a "
                    "note of what was asked for, and is not an allowance.\n"
                    if asked_for
                    else ""
                )
            )
            action = "ingest_limit"
            payload = {"asked": asked or "", "run": identity, "calls": calls, "cost_usd": cost,
                       "as_shown": approvals.allowance_as_shown(found)}  # fmt: skip
            to = f"set what ingestion run {identity} of {project_id} may spend"
            basis = f"ingest:limit:{identity}:{payload['as_shown']}"
        elif doing in ("allow", "disallow") and len(typed) == (4 if doing == "allow" else 2):
            provider = typed[1]
            if provider not in approvals.PROVIDERS:
                raise CannotDecide(
                    f"source can be approved for one of: {', '.join(approvals.PROVIDERS)}"
                )
            async with relay.pool.connection() as connection:
                stands = await approvals.latest(connection, project_id, provider)
                under_way = await (
                    await connection.execute(
                        "SELECT call_id, run_id, started_at FROM ingest_calls "
                        "WHERE project_id = %s AND provider = %s AND state = 'intended' "
                        "ORDER BY started_at",
                        (project_id, provider),
                    )
                ).fetchall()
            held_to = approvals.as_shown(stands)
            in_force = stands if stands is not None and stands["in_force"] else None
            if doing == "disallow":
                if in_force is None:
                    raise CannotDecide(
                        f"no approval of {provider} is in force for the source of {project_id}"
                    )
                shown = (
                    f"In {project_id}, you are about to withdraw the approval for this "
                    f"project's source to be given to {provider}.\n\n"
                    f"Revision {in_force['revision']} would have run until "
                    f"{in_force['until']:%Y-%m-%d %H:%M:%S %Z}.\n\n"
                    "What this does: no new ingestion call is admitted for this project.\n\n"
                    "What it does not undo: source already given to the provider stays "
                    "given. A call that was admitted before this is not stopped by it, and "
                    "may still send what it was admitted to send.\n"
                    + (
                        "\nUnder way now, and not stopped by this: "
                        + "; ".join(
                            f"call {each['call_id']} of run {each['run_id']}, admitted at "
                            f"{each['started_at']:%H:%M:%S %Z}"
                            for each in under_way
                        )
                        + ".\n"
                        if under_way
                        else "\nNo call is under way now.\n"
                    )
                )
                action = "ingest_disallow"
                payload = {"asked": asked or "", "provider": provider, "as_shown": held_to}
            else:
                days = _minutes(typed[2])
                if days is None or not 0 < days <= approvals.LONGEST_DAYS:
                    raise CannotDecide(
                        f"--days is a whole number between 1 and {approvals.LONGEST_DAYS}"
                    )
                if typed[3] not in ("yes", "no"):
                    raise CannotDecide("an approval covers uncommitted source, or does not")
                shown = (
                    f"In {project_id}, you are about to approve this project's source being "
                    f"given to {provider}, for {days} day(s).\n\n"
                    "What may be given: files of this project that an ingestion run "
                    "inventoried from a commit and classified, a call at a time, within "
                    "each call's bounds. Never: a file matching the sensitive-file rules, a "
                    "file Git ignores, a link, a binary, or a file Relay's redaction could "
                    "not classify. What Relay knows to be a secret, or that has the shape "
                    "of one, is masked first. That is best effort: a secret of no known "
                    "shape, in a file of an ordinary name, will be given.\n\n"
                    + (
                        "UNCOMMITTED SOURCE IS COVERED: where a run was made with "
                        "--include-dirty, the working versions it kept may be given too.\n\n"
                        if typed[3] == "yes"
                        else "Uncommitted source is not covered: working versions a run kept "
                        "are left out of everything given.\n\n"
                    )
                    + f"To where: {provider}, through its command-line client on this host, "
                    "under the remote policy stated for this installation. Relay has no "
                    "setting for where a provider keeps or processes what it is given, and "
                    "none is applied.\n\n"
                    "It needs, besides this: an allowance for the run (`relay ingest limit`), "
                    "a stated remote policy and a boundary pass. It ends by itself. "
                    "`relay ingest disallow` withdraws it, for calls not yet admitted.\n"
                    + (
                        f"\nThis replaces revision {in_force['revision']}, which runs until "
                        f"{in_force['until']:%Y-%m-%d %H:%M:%S %Z} and covers "
                        + (
                            "uncommitted source too"
                            if in_force["with_uncommitted"]
                            else "committed source only"
                        )
                        + ".\n"
                        if in_force
                        else ""
                    )
                )
                action = "ingest_allow"
                payload = {"asked": asked or "", "provider": provider, "days": str(days),
                           "uncommitted": typed[3], "as_shown": held_to}  # fmt: skip
            to = (
                f"{'approve' if doing == 'allow' else 'withdraw the approval of'} {provider} "
                f"for the source of {project_id}"
            )
            basis = f"ingest:{doing}:{provider}:{held_to}"
        elif doing == "answer":
            from relay.ingest import behaviours, claims, questions, runs

            # The text is last, and may hold anything: it is not split.
            _, named, kind, intended, accepting, said_text = (asked or "").split("|", 5)
            async with relay.pool.connection() as connection:
                about = await (
                    await connection.execute(
                        "SELECT run_id FROM ingest_questions WHERE question_id::text = %s "
                        "AND project_id = %s",
                        (named.lower(), project_id),
                    )
                ).fetchone()
            if about is None:
                raise CannotDecide(
                    f"{project_id} has no question {named}: `relay ingest questions` lists them"
                )
            found = await claims.read(relay.pool, str(about["run_id"]))
            everything = claims.shown(found)
            question = next(
                each for each in questions.shown(found) if each["question"] == named.lower()
            )
            by_claim = {each["claim"]: each for each in everything}
            between = [by_claim[each] for each in question["subject"].get("claims", [])
                       if each in by_claim]  # fmt: skip
            if "claim" in question["subject"] and question["subject"]["claim"] in by_claim:
                between = [by_claim[question["subject"]["claim"]]]
            if intended and intended.lower() not in [each["claim"] for each in between]:
                raise CannotDecide(f"{intended} is not one of the claims this question is between")
            if intended and question["about"] != "part":
                raise CannotDecide("--intended is for a question about a part of a behaviour")
            if accepting and question["about"] != "baseline":
                raise CannotDecide("--accept-limitation is for a question about a baseline")
            if kind == "answered" and not (said_text.strip() or intended or accepting):
                raise CannotDecide("an answer says something")
            del behaviours, runs
            answering = {
                "answered": "answer", "deferred": "defer", "unknown": "say it is not known of",
                "not_applicable": "say it does not apply:",
            }[kind]  # fmt: skip
            shown = (
                f"In {project_id}, you are about to {answering} this question:\n\n"
                f"  {visible(question['prompt'])}\n\n"
                f"Why it is asked: {visible(question['why_it_cannot_be_established'])}\n"
                f"It holds up: {', '.join(claims.quoted(each) for each in question['holds_up'])}\n"
                + "".join(
                    f"\nClaim {each['claim']}: {visible(each['statement'])}\n"
                    + "".join(f"    cites {cited['citation']}\n" for cited in each["citations"])
                    for each in between
                )
                + (f"\nYou say: {visible(said_text.strip())}\n" if said_text.strip() else "")
                + (
                    f"\nYou name claim {intended.lower()} as the rule that is intended.\n"
                    if intended
                    else ""
                )
                + (
                    # As it was shown: this command, this export, this result (I-7-R3.5).
                    "\nYOU ACCEPT THIS FAILING BASELINE AS A KNOWN LIMITATION: "
                    f"{json.dumps(question['subject'].get('argv'))} in "
                    f"{claims.quoted(str(question['subject'].get('directory')))}, of export "
                    f"{str(question['subject'].get('export'))[:16]}, in image "
                    f"{question['subject'].get('image')} with a limit of "
                    f"{question['subject'].get('timeout_seconds')} seconds, which gives "
                    f"{json.dumps(question['subject'].get('report'))}. A different failure is "
                    "another question.\n"
                    if accepting
                    else "\nThis answer does not accept the failing baseline: the component "
                    "stays not verified.\n"
                    if question["about"] == "baseline"
                    else ""
                )
                + (
                    f"\nThe decision in force now is revision "
                    f"{question['decision']['revision']}: "
                    f"{question['decision']['kind'].replace('_', ' ')}. This replaces it; it "
                    "is kept.\n"
                    if question["decision"]
                    else "\nNo decision has been made of it yet.\n"
                )
                + f"\n{questions.NOT_EVIDENCE}\n"
            )
            action = "ingest_answer"
            payload = {"asked": asked or "", "question": named.lower(), "kind": kind,
                       # A decision carries every field it has, each saying something:
                       # where there is no text, or no claim, that is what is said.
                       "text": said_text.strip() or "(none)",
                       "intended": intended.lower() or "(none)",
                       "accepts": "yes" if accepting else "no",
                       "as_shown": question["held_to"]}  # fmt: skip
            to = f"{answering} question {named.lower()} of {project_id}"
            basis = f"ingest:answer:{named.lower()}:{question['held_to']}"
        elif doing in ("challenge", "challenge-resolve"):
            from relay.ingest import challenges, claims, runs

            wanted = json.loads((asked or "").split("|", 1)[1])
            if doing == "challenge":
                async with relay.pool.connection() as connection:
                    found = await challenges.occurrence(
                        connection,
                        project_id,
                        wanted["claim"],
                        wanted["run"],
                        wanted.get("version"),
                    )
                    run_record = await runs.read_in(connection, str(found["run_id"]))
                    assert run_record is not None
                    cites = await challenges.cited(connection, run_record, wanted["cites"])
                for name in ("because", "investigate", "settled_by"):
                    if not str(wanted.get(name) or "").strip():
                        raise CannotDecide(
                            "a challenge says --because, --investigate and --settled-by"
                        )
                shown = (
                    f"In {project_id}, you are about to challenge claim {found['claim_id']} of "
                    f"run {found['run_id']}"
                    + (f" (theory version {found['version']})" if found["version"] else "")
                    + f":\n\n  {visible(found['statement'])}\n\n"
                    f"Because: {visible(wanted['because'])}\n"
                    + "".join(
                        f"Counterevidence: {claims.quoted(each['path'])} lines "
                        f"{each['lines'][0]}-{each['lines'][1]} ({each['version']}, "
                        f"{each['content'][:20]})\n"
                        for each in cites
                    )
                    + f"To be investigated: {visible(wanted['investigate'])}\n"
                    f"What would settle it: {visible(wanted['settled_by'])}\n\n"
                    "While it is open, the claim is in dispute: no `verified` gate that rests "
                    "on it holds. The Interpreter is told the challenge's identity and state, "
                    "never your words.\n"
                    + (
                        f"\nIT IS THEN PUT TO {wanted['provider'].upper()}: your words above, the "
                        "claim, and the lines on both sides, as a review of it. That is a paid "
                        "call under the run's allowance and the provider's approval. Where they "
                        "cannot all be given, nothing is sent and the investigation is owed.\n"
                        if wanted["provider"]
                        else "\nNo counterpart is named: nothing is sent anywhere.\n"
                    )
                    + f"\n{challenges.NOT_EVIDENCE}\n"
                )
                action = "ingest_challenge"
                payload = {"asked": asked or "", "claim": str(found["claim_id"]),
                           "run": str(found["run_id"]),
                           # The version as shown, which the challenge records (I-9-B2.8).
                           "body": json.dumps({**wanted, "version": found["version"]}),
                           "as_shown": f"{found['claim_id']}:{found['lifecycle']}"}  # fmt: skip
                to = f"challenge claim {found['claim_id']} of {project_id}"
                basis = f"ingest:challenge:{found['claim_id']}:{found['lifecycle']}"
            else:
                async with relay.pool.connection() as connection:
                    row = await challenges.row_of(connection, project_id, wanted["challenge"])
                if row["state"] != challenges.OPEN:
                    raise CannotDecide(f"challenge {wanted['challenge']} is {row['state']}")
                held = challenges.as_shown(row)
                effect = {
                    "uphold": "UPHOLD it: the claim is rejected, and earns nothing. The next "
                    "refresh of its component gives it to be replaced",
                    "dismiss": "dismiss it: the claim stands as it did; the challenge is kept",
                    "acknowledge": "acknowledge it: the claim stands, and the disagreement is "
                    "kept beside it",
                }[wanted["kind"]]
                shown = (
                    f"In {project_id}, you are about to {effect}.\n\n"
                    f"Challenge {row['challenge_id']} (revision {row['revision']}) of claim "
                    f"{row['claim_id']}: {visible(row['reason'])}\n"
                    + (f"\nYou say: {visible(wanted['text'])}\n" if wanted.get("text") else "")
                    + f"\n{challenges.NOT_EVIDENCE}\n"
                )
                action = "ingest_challenge_resolve"
                payload = {"asked": asked or "", "challenge": str(row["challenge_id"]),
                           "kind": wanted["kind"], "text": wanted.get("text") or "(none)",
                           "as_shown": held}  # fmt: skip
                to = f"{wanted['kind']} challenge {row['challenge_id']} of {project_id}"
                basis = f"ingest:challenge-resolve:{held}"
        elif doing in ("verify-allow", "verify-disallow") and len(typed) == (
            5 if doing == "verify-allow" else 2
        ):
            import asyncio

            from relay.ingest import claims, runs, verify

            async with relay.pool.connection() as connection:
                proposal = await verify.proposal_of(connection, project_id, typed[1])
                if proposal is None:
                    raise CannotDecide(
                        f"{project_id} has no verification command {typed[1]}: `relay ingest "
                        "verify` lists them"
                    )
                stands = await verify.grant_of(connection, proposal["proposal_id"])
                under_way = await (
                    await connection.execute(
                        "SELECT execution_id, state FROM ingest_verifications "
                        "WHERE proposal_id = %s AND state <> 'ended'",
                        (proposal["proposal_id"],),
                    )
                ).fetchall()
            identity = str(proposal["proposal_id"])
            held_to = verify.as_shown(stands)
            in_force = stands if stands is not None and stands["in_force"] else None
            if doing == "verify-disallow":
                if in_force is None:
                    raise CannotDecide(f"no grant of command {identity} is in force")
                # One still being staged has not been admitted, and will not be: it is
                # checked again at admission (I-5-B1.7).
                reserved = [each for each in under_way if each["state"] in ("staging", "staged")]
                admitted = [each for each in under_way if each not in reserved]
                shown = (
                    f"In {project_id}, you are about to withdraw the grant to run:\n\n"
                    f"  {json.dumps(proposal['argv'])}  in "
                    f"{claims.quoted(proposal['directory'])}\n\n"
                    "What this does: no new execution of it is admitted.\n"
                    "What it does not stop: an execution already admitted runs to its end or "
                    f"to its limit of {in_force['timeout_seconds']} seconds.\n"
                    + (
                        "\nAdmitted, and not stopped by this: "
                        + ", ".join(str(each["execution_id"]) for each in admitted)
                        + ".\n"
                        if admitted
                        else "\nNone is admitted now.\n"
                    )
                    + (
                        "Reserved and not yet admitted, and stopped by this before anything "
                        "is started: "
                        + ", ".join(str(each["execution_id"]) for each in reserved)
                        + ".\n"
                        if reserved
                        else ""
                    )
                )
                action = "ingest_verify_disallow"
                payload = {"asked": asked or "", "proposal": identity, "as_shown": held_to}
            else:
                numbers = [_minutes(each) for each in typed[2:5]]
                if any(each is None for each in numbers):
                    raise CannotDecide("--timeout, --runs and --days are whole numbers")
                timeout, uses, days = (int(each) for each in numbers if each is not None)
                if not 0 < timeout <= verify.LONGEST_TIMEOUT:
                    raise CannotDecide(
                        f"--timeout is between 1 and {verify.LONGEST_TIMEOUT} seconds"
                    )
                if not 0 < uses <= verify.MOST_USES or not 0 < days <= verify.LONGEST_DAYS:
                    raise CannotDecide(
                        f"--runs is between 1 and {verify.MOST_USES}, and --days between 1 "
                        f"and {verify.LONGEST_DAYS}"
                    )
                of_run = await runs.read(relay.pool, str(proposal["run_id"]))
                assert of_run is not None
                export = await asyncio.to_thread(verify.export_of, of_run)
                image = str(relay.settings["image"])
                shown = (
                    f"In {project_id}, you are about to grant that this project's own code be "
                    f"run, {uses} time(s) at most, within {days} day(s).\n\n"
                    + verify.preview(of_run, proposal, export)
                    + "\n\nHow: in a container on this machine, made from the image "
                    f"{image}. It has no network. It can write nowhere but a temporary "
                    "directory of its own. It is given none of this machine's environment, "
                    "credentials or files but the export above, read-only. It is ended after "
                    f"{timeout} second(s) at most, by a timer it cannot reach.\n\n"
                    "What that does not protect against: the container shares this "
                    "machine's kernel, and a fault in the kernel or the engine is outside "
                    "what Relay defends. Whatever the command prints is kept, masked where "
                    "Relay knows a value to be secret.\n\n"
                    "Nothing it shows makes a behaviour observed. No network is granted, "
                    "and none can be.\n"
                    + (
                        f"\nThis replaces revision {in_force['revision']}, of which "
                        f"{in_force['used']} of {in_force['uses']} execution(s) were used.\n"
                        if in_force
                        else ""
                    )
                )
                action = "ingest_verify_allow"
                payload = {"asked": asked or "", "proposal": identity, "timeout": str(timeout),
                           "runs": str(uses), "days": str(days), "export": export.identity,
                           "image": image, "as_shown": held_to}  # fmt: skip
            to = (
                f"{'grant' if doing == 'verify-allow' else 'withdraw the grant of'} "
                f"verification command {identity} of {project_id}"
            )
            basis = f"ingest:{doing}:{identity}:{held_to}"
        else:
            raise CannotDecide(
                "an ingest decision is `allow` a provider, `disallow` one, `limit` a run, "
                "`release` a call, or `verify allow` or `verify disallow` a command"
            )
    except (approvals.Refused, IngestRefused) as refused:
        raise CannotDecide(str(refused)) from None

    async def carry_out(request_id: str) -> Receipt:
        receipt: Receipt = await relay.features.ingest(
            project_id, HumanAction(PRODUCT_OWNER, request_id, "ingest", action, payload)
        )
        if action == "ingest_challenge" and receipt.disposition == "effective":
            # Recorded first, with its receipt; then, where a counterpart was named, put
            # to it. That fails apart from the challenge, which stays open (I-9, C-6).
            await _investigate_after(relay, project_id, request_id)
        return receipt

    return Decision("ingest", shown, f"{project_id}:ingest:{asked}", basis, carry_out, "ingest", to)


async def _on_logs(relay: Relay, project_id: str, asked: str | None) -> Decision:
    """Enable the project's log tail, at a level and for a time, or turn it off. `asked` is
    `off`, or `on`, the level and the minutes. Said in full before it is confirmed: what
    will be captured, who can read it, until when, and what turning it off does and does
    not undo (D-26 to D-28)."""
    from relay.application import tail

    typed = (asked or "").split("|")
    turning_on = typed[0] == "on" and len(typed) == 3
    if not turning_on and typed != ["off"]:
        raise CannotDecide("a tail is turned `on`, at a level and for a time, or `off`")
    async with relay.pool.connection() as connection:
        # Read once: what is shown and what the decision is held to are of the same row.
        last = await tail.latest(connection, project_id)
    shown_as = tail.as_shown(last)
    active = last if last is not None and last["standing"] == "active" else None
    if not turning_on:
        if active is None:
            raise CannotDecide(f"no tail is on for {project_id}")
        shown = (
            f"In {project_id}, you are about to turn the log tail off.\n\n"
            f"Session {active['revision']}, at the {active['level']} level, would have run "
            f"until {active['ends_at']:%Y-%m-%d %H:%M:%S %Z}.\n\n"
            "What this does: workers stop capturing within ten seconds, and from now no "
            "command or dashboard of this installation returns this session's lines. Its "
            "lines are deleted from the Redis Relay uses.\n\n"
            "What it does not undo: lines already shown in a terminal or a browser, or "
            "written by `relay logs --export`, stay with whoever has them. A Redis that "
            "Relay used before and no longer uses keeps what it had until this session's "
            "original end.\n"
        )
        action, payload = "logs_off", {"as_shown": shown_as}
    else:
        level, minutes = typed[1], typed[2]
        if level not in tail.LEVELS:
            raise CannotDecide(f"a tail's level is one of {', '.join(tail.LEVELS)}")
        lasting = _minutes(minutes)
        if lasting is None:
            raise CannotDecide("--minutes is a whole number")
        if not 0 < lasting <= tail.LONGEST:
            raise CannotDecide(f"a tail is enabled for between 1 and {tail.LONGEST} minutes")
        shown = (
            f"In {project_id}, you are about to turn the log tail on for {lasting} minute(s), "
            f"at the {level} level.\n\n"
            + (
                "It will show what happens in each call, and nothing anyone wrote: that a "
                "call was launched and ended, that a tool was called and whether it "
                "succeeded, how many characters the model said, a limit notice.\n"
                if level == tail.ACTIVITY
                else "It will show what happens in each call AND WHAT IS WRITTEN IN IT: what "
                "the model says, each tool's input and each tool's output. That can include "
                "source code, the contents of files, and the output of commands.\n\n"
                "Relay masks what it knows to be secret and what has the shape of a secret, "
                "in the worker, before a line leaves it. This is best effort: a secret of no "
                "known shape, written out by a model or a tool, will be shown.\n"
            )
            + "\nWho can read it, until it ends: anyone who can run `relay logs` against "
            "this installation, and anyone who can open this project's dashboard, a "
            "published one included. What they have been shown, or have exported, stays "
            "with them after it ends.\n\n"
            "It ends by itself. A call already running takes up to ten seconds to notice. "
            "A provider's error output and a worker's own diagnostics are never in it.\n"
            + (
                f"\nThis replaces session {active['revision']}, at the {active['level']} "
                "level, whose lines are deleted.\n"
                if active
                else ""
            )
        )
        action = "logs_on"
        payload = {"level": level, "minutes": str(lasting), "as_shown": shown_as}

    async def carry_out(request_id: str) -> Receipt:
        receipt = await relay.features.logs(
            project_id, HumanAction(PRODUCT_OWNER, request_id, "logs", action, payload)
        )
        # The close of what is now over is this command's to try, and the control
        # plane's pass's if Redis cannot be told now (S8-3.3).
        await _close_tails(relay)
        return receipt

    return Decision(
        "logs", shown, f"{project_id}:logs:{asked}", f"logs:{shown_as}", carry_out, "logs",
        f"turn the log tail {'on' if turning_on else 'off'} in {project_id}",
    )  # fmt: skip


async def _investigate_after(relay: Relay, project_id: str, request_id: str) -> None:
    from relay.cli.ingesting import _reviewers
    from relay.ingest import challenges

    async with relay.pool.connection() as connection:
        row = await (
            await connection.execute(
                "SELECT challenge_id, provider FROM ingest_challenges WHERE project_id = %s "
                "AND request_id = %s",
                (project_id, request_id),
            )
        ).fetchone()
    if row is None or row["provider"] is None:
        return
    providers = await _reviewers(relay.pool, relay.streams.client, project_id)
    requires = bool(providers.pop("requires", False))
    done = await challenges.investigate(
        relay.pool, providers, project=project_id, challenge=str(row["challenge_id"]),
        installation_requires=requires,
    )  # fmt: skip
    print(f"investigation: {done['investigation']['state']}"
          + (f" ({done['investigation']['why']})" if done["investigation"].get("why") else ""))  # fmt: skip


def _minutes(typed: str) -> int | None:
    """How many minutes were typed, however: `30`, `030`, `+30`."""
    try:
        return int(typed.strip())
    except ValueError:
        return None


async def _close_tails(relay: Relay) -> None:
    import contextlib

    from relay.application import tail

    with contextlib.suppress(Exception):
        async with relay.pool.connection() as connection:
            row = await (await connection.execute("SELECT term FROM installation")).fetchone()
        await tail.close_what_is_owed(
            relay.pool, relay.streams.client, relay.installation, int(row["term"]) if row else 0
        )


def _most(limit: Any) -> Decimal:
    """A limit as an amount to compare: none is the most there is."""
    return Decimal("Infinity") if limit is None else Decimal(str(limit))


async def _on_a_budget(
    relay: Relay,
    project_id: str,
    scope: str,
    asked: str | None,
    verb: str = "budget",
    answering: str | None = None,
) -> Decision:
    """Set a scope's budget, or change its limits. `scope` is `project`, `feature:F1` or
    `story:S1`. `asked` is calls, cost and tokens as typed, each a number, `none` to have
    no such limit, or `keep` to leave it as it is (S6-S1-1.4). Each is checked here, before
    a code is given or a passphrase asked (S6-S1-1.9)."""
    typed = (asked or "").split("|")
    if len(typed) != 3:
        raise CannotDecide("a budget is given as calls, cost and tokens")
    kind, _, named = scope.partition(":")
    of = "the project" if kind == "project" else f"{kind} {named}"
    async with relay.pool.connection() as connection:
        now = [
            each
            for each in await budgets.of_project(connection, project_id)
            if (each["scope"], each["scope_id"] or "") == (kind, named)
        ]
    current = now[0] if now else None
    kept = current["limits"] if current else {"calls": None, "cost_usd": None, "tokens": None}
    try:
        calls = kept["calls"] if typed[0] == "keep" else int(typed[0])
        cost = (
            (None if kept["cost_usd"] is None else Decimal(kept["cost_usd"]))
            if typed[1] == "keep"
            else None
            if typed[1] == "none"
            else Decimal(typed[1])
        )
        tokens = (
            kept["tokens"] if typed[2] == "keep" else None if typed[2] == "none" else int(typed[2])
        )
    except ValueError, ArithmeticError:
        raise CannotDecide(
            "a budget's limits are numbers: --calls and --tokens whole, --cost in US dollars"
        ) from None
    if calls is None:
        raise CannotDecide(f"{of} has no budget yet: a budget has a limit on calls (--calls N)")
    if cost is not None and not cost.is_finite():
        raise CannotDecide("a limit on cost is a number of US dollars")
    if calls < 0 or (tokens is not None and tokens < 0) or (cost is not None and cost < 0):
        raise CannotDecide("a limit cannot be negative")
    if calls > budgets.MOST_CALLS or (tokens is not None and tokens > budgets.MOST_TOKENS):
        raise CannotDecide(
            f"a budget holds at most {budgets.MOST_CALLS} calls and {budgets.MOST_TOKENS} tokens"
        )
    revision = current["revision"] if current else 0
    open_now = current["occasion_id"] if current and current["exhausted"] else None
    # A raise answers the exhaustion it was asked of, whatever has happened since.
    occasion = answering if verb == "raise" else open_now
    ended = verb == "raise" and answering != open_now
    if verb == "raise" and not ended and current is not None:
        # A raise allows more of something and less of nothing (S6-S1-3.5). No limit is
        # the most there is.
        was = (_most(kept["calls"]), _most(kept["cost_usd"]), _most(kept["tokens"]))
        would_be = (_most(calls), _most(cost), _most(tokens))
        if any(new < old for new, old in zip(would_be, was, strict=True)) or would_be == was:
            raise CannotDecide(
                "a raise allows more of at least one of calls, cost and tokens, and less of "
                "none: to lower a limit, `relay budget set`"
            )
    used = current["used"] if current else None
    # The same question the budget itself asks, of the limits as they would be (S6-S1-1.5).
    would_reach = [
        name
        for name, limit, spent in (
            ("calls", calls, used["calls"] if used else 0),
            ("cost", cost, Decimal(used["cost_usd_known"]) if used else Decimal(0)),
            ("tokens", tokens, used["tokens_known"] if used else 0),
        )
        if limit is not None and spent >= limit
    ]
    shown = (
        f"In {project_id}, you are about to "
        + ("change" if current else "set")
        + f" the budget of {of}:\n\n"
        f"  calls:  {calls}" + (f"   ({used['calls']} used)" if used else "") + "\n"
        f"  cost:   {'no limit' if cost is None else str(cost) + ' US dollars at API prices'}"
        + (f"   ({used['cost_usd_known']} known used)" if used else "")
        + "\n"
        f"  tokens: {'no limit' if tokens is None else tokens}"
        + (f"   ({used['tokens_known']} known used)" if used else "")
        + "\n\n"
        "A budget bounds use as Relay measures it. Cost is at API prices: on a subscription "
        "it counts against your plan's limits and is not a bill. A call with no price "
        "Relay knows is bounded by the limit on calls alone. What was used stays used.\n"
        + (
            "\nThe stop this was asked of has ended since: confirming it changes nothing.\n"
            if ended
            else ""
        )
        + (
            f"\nUsed already reaches these limits ({', '.join(would_reach)}): the budget will "
            f"be used up at once, and the work of {of} "
            + ("stays stopped.\n" if occasion else "stopped.\n")
            if would_reach and not ended
            else (f"\nThis lifts the stop on the work of {of}.\n" if occasion and not ended else "")
        )
    )

    async def carry_out(request_id: str) -> Receipt:
        return await relay.features.budget(
            project_id,
            HumanAction(
                PRODUCT_OWNER, request_id, scope, "budget",
                {"calls": str(calls), "cost_usd": "none" if cost is None else str(cost),
                 "tokens": "none" if tokens is None else str(tokens),
                 "revision": str(revision), "occasion": occasion or "none",
                 "asked": asked or "", "as": verb},
            ),
        )  # fmt: skip

    return Decision(
        verb, shown, f"{project_id}:budget:{scope}:{asked}",
        # With whether the exhaustion it answers is still open: a raise prepared of one
        # that has closed since is stale before anything is asked (S6-S1-3.4).
        f"budget:{scope}:{revision}:{occasion or 'none'}:{'ended' if ended else 'as-shown'}",
        carry_out,
        answering if verb == "raise" and answering else scope,
        f"set the budget of {of} in {project_id}",
    )  # fmt: skip


async def _on_a_review(
    relay: Relay, project_id: str, feature_id: str, calls: str | None
) -> Decision:
    """More counterpart calls for the review of a feature's roadmap that is under way."""
    try:
        more = int((calls or "").strip())
    except ValueError:
        raise CannotDecide("say how many more calls, as a whole number") from None
    if not 1 <= more <= MOST_CALLS_AT_ONCE:
        # Refused here, before a code is given or a passphrase asked for (S4-S3B-2.11).
        raise CannotDecide(f"an extension allows between 1 and {MOST_CALLS_AT_ONCE} more calls")
    async with relay.pool.connection() as connection:
        review = await live_review(connection, project_id, feature_id)
    if review is None:
        raise CannotDecide(f"no review of the roadmap of {feature_id} is under way in {project_id}")
    shown = (
        f"In {project_id}, you are about to allow the review of the roadmap of {feature_id} "
        f"{more} more counterpart call(s).\n\n  allowed now: {review['allowance']}, used: "
        f"{review['used']}, through {review['provider']} {review['model']}\n\n"
        "This launches nothing and retries nothing: what is waiting stays waiting until it "
        "is retried. A call of this provider has no price Relay knows (D-16).\n"
    )

    async def carry_out(request_id: str) -> Receipt:
        return await relay.stories.extend_review(
            project_id,
            HumanAction(
                PRODUCT_OWNER, request_id, feature_id, "extend",
                {"calls": str(more), "allowance": str(review["allowance"]),
                 "review": str(review["exchange_id"])},
            ),
        )  # fmt: skip

    return Decision(
        "extend", shown, f"{project_id}:extend:{feature_id}:{more}",
        f"review:{review['exchange_id']}:{review['allowance']}", carry_out, feature_id,
        f"extend the review of {feature_id} in {project_id} by {more} call(s)",
    )  # fmt: skip


async def _on_a_feature(
    relay: Relay, project_id: str, verb: str, feature_id: str, reason: str | None
) -> Decision:
    async with relay.pool.connection() as connection:
        feature = await (
            await connection.execute(
                "SELECT feature_id, problem, state, closed_by FROM features "
                "WHERE project_id = %s AND feature_id = %s",
                (project_id, feature_id),
            )
        ).fetchone()
        closure = await closure_in(connection, project_id, feature_id)
        standing_now, as_earlier_builds_said = (
            await standings_in(connection, project_id, feature_id, feature)
            if feature is not None
            else ("", ())
        )
    if feature is None:
        raise CannotDecide(f"there is no feature {feature_id!r} in {project_id}")
    standing = feature["closed_by"] or feature["state"]
    if verb != "resume" and not (reason or "").strip():
        raise CannotDecide(f"to {verb} a feature, say why with --reason")
    if verb == "resume" and closure is None:
        raise CannotDecide(
            f"feature {feature_id} is {standing}, not paused: there is nothing to resume"
        )
    shown = (
        f"In {project_id}, you are about to {verb} feature {feature_id} ({standing}):\n\n"
        f"  {visible(feature['problem'])}\n"
        + (f"\nYou say: {visible((reason or '').strip())}\n" if verb != "resume" else "")
        + (
            f"\n(the pause this lifts is entry {closure} of the ledger)\n"
            if verb == "resume"
            else ""
        )
    )

    # Its state, whether it is closed, and the last time it was paused, resumed or
    # cancelled: paused and resumed since, it is open as it was and not as it was shown.
    basis = standing_now
    # Held, in the transaction that decides, to the feature as the person is shown it
    # now: they may take their time over the passphrase, and it may move meanwhile.
    held_to = basis

    async def carry_out(request_id: str) -> Receipt:
        if verb == "resume":
            action = HumanAction(
                PRODUCT_OWNER,
                request_id,
                feature_id,
                "lift",
                {"closure": str(closure), "as_seen": held_to},
            )
        else:
            action = HumanAction(
                PRODUCT_OWNER,
                request_id,
                feature_id,
                verb,
                {"reason": (reason or "").strip(), "as_seen": held_to},
            )
        return await relay.features.close(project_id, action)

    return Decision(
        verb, shown, f"{project_id}:{verb}:{feature_id}:{reason or ''}:{closure}", basis, carry_out,
        feature_id, f"{verb} feature {feature_id} in {project_id}", as_earlier_builds_said,
    )  # fmt: skip


async def _on_a_decision(relay: Relay, project_id: str, target: str, text: str | None) -> Decision:
    if not (text or "").strip():
        raise CannotDecide("a decision that replaces another says something")
    async with relay.pool.connection() as connection:
        rows = await (
            await connection.execute(
                "SELECT decision_id, feature_id, number, text FROM decisions d "
                "WHERE project_id = %s AND NOT EXISTS (SELECT 1 FROM decisions later "
                "WHERE later.replaces = d.decision_id)",
                (project_id,),
            )
        ).fetchall()
    matching = [
        row
        for row in rows
        if str(row["decision_id"]) == target
        or (len(target) >= 6 and str(row["decision_id"]).startswith(target))
        or f"{row['feature_id']}/D{row['number']}" == target
    ]
    if len(matching) != 1:
        raise CannotDecide(
            f"no one decision in force in {project_id} is {target!r}: name it by its id, "
            "or as FEATURE/Dnumber"
        )
    decision = matching[0]
    said = (text or "").strip()
    shown = (
        f"In {project_id}, you are about to replace decision {decision['number']} of "
        f"{decision['feature_id']}:\n\n  {visible(decision['text'])}\n\nwith:\n\n  "
        f"{visible(said)}\n"
    )

    async def carry_out(request_id: str) -> Receipt:
        return await relay.decisions.replace(
            HumanAction(
                PRODUCT_OWNER, request_id, str(decision["decision_id"]), "replace", {"text": said}
            )
        )

    return Decision(
        "replace-decision", shown, f"{project_id}:replace:{decision['decision_id']}:{said}",
        f"decision:{decision['decision_id']}", carry_out, str(decision["decision_id"]),
        f"replace decision {decision['number']} of {decision['feature_id']} in {project_id}",
    )  # fmt: skip


async def _on_a_story_at_work(
    relay: Relay, project_id: str, story_id: str, reason: str | None
) -> Decision:
    """Setting aside a story that is being worked on: not one fixed thing, as a gate is,
    so the decision names the revision of the story and the decisions it stood under, as
    the person is shown them."""
    if not (reason or "").strip():
        raise CannotDecide("to reject a story, say why with --reason")
    async with relay.pool.connection() as connection:
        story = await (
            await connection.execute(
                "SELECT story_id, feature_id, title, state, revision, "
                "story_basis(project_id, story_id) AS basis FROM stories "
                "WHERE project_id = %s AND story_id = %s",
                (project_id, story_id),
            )
        ).fetchone()
    if story is None:
        raise CannotDecide(
            f"nothing waiting in {project_id} is {story_id!r}, and there is no story of that "
            "name: see `relay inbox` and `relay status`"
        )
    if not permits_behaviour_work(StoryState(story["state"])):
        # The service's own rule, applied here as well: a story that is not being worked
        # on is not rejected this way, and is not prepared to be.
        raise CannotDecide(
            f"story {story_id} is {story['state'].replace('_', ' ')}, not being worked on: "
            "there is nothing of it to reject this way (see `relay inbox` for what is "
            "waiting at a gate)"
        )
    said = (reason or "").strip()
    shown = (
        f"In {project_id}, you are about to reject story {story_id} of {story['feature_id']} "
        f"({story['state']}), which is being worked on:\n\n  {visible(story['title'])}\n\n"
        f"You say: {visible(said)}\n\n(as it stands at revision {story['revision']}, under "
        f"decision basis {story['basis']})\n"
    )

    async def carry_out(request_id: str) -> Receipt:
        return await relay.stories.reject(
            project_id,
            HumanAction(
                PRODUCT_OWNER, request_id, story_id, "reject",
                {"reason": said, "revision": str(story["revision"]),
                 "basis": str(story["basis"]), "state": str(story["state"])},
            ),
        )  # fmt: skip

    return Decision(
        "reject", shown, f"{project_id}:reject:{story_id}:{said}",
        f"story:{story_id}:{story['revision']}:{story['basis']}:{story['state']}", carry_out,
        story_id, f"reject story {story_id} in {project_id}",
    )  # fmt: skip


# The service's word for each verb, as its receipt records it.
_ACTION = {
    "approve": "approve",
    "request-changes": "request_changes",
    "reject": "reject",
    "retry": "retry",
    "set-aside": "set_aside",
    "answer": "answer",
    "replace-decision": "replace",
    "pause": "pause",
    "resume": "lift",
    "cancel": "cancel",
    "start": "start",
    "waive": "waive",
    "extend": "extend",
    "budget": "budget",
    "raise": "budget",
}


async def receipt_on_record(
    pool: Any,
    request_id: str,
    project_id: str,
    verb: str,
    target: str,
    text: str | None,
    reason: str | None,
    analysis: int | None = None,
) -> Receipt | None:
    """The receipt the Product Owner's request was given, if it has one and it is this
    request's: asked before a passphrase is asked for, since a request sent again decides
    nothing. The receipt on record says what it was for (the action, what it was done
    to, what was said), and a command is given it only if that is what the command
    asks: so `cancel` is not answered with the receipt of an `approve`, and a receipt
    made by any build of Relay is still its request's own."""
    async with pool.connection() as connection:
        row = await (
            await connection.execute(
                "SELECT action, target, payload, disposition, outcome, material FROM human_actions "
                "WHERE principal = %s AND request_id = %s",
                (PRODUCT_OWNER.identity, request_id),
            )
        ).fetchone()
    if row is None:
        return None
    recorded, said = str(row["target"]), dict(row["payload"])
    typed = (target or "").strip()
    async with pool.connection() as connection:
        if verb == "start":
            # Recorded against the project it was started in.
            same_target = recorded == project_id
        elif verb == "extend" and "/" not in recorded:
            # Recorded by the build before as the feature alone: its project is the one its
            # event was written in (S4-S3B-2.7).
            extended = await (
                await connection.execute(
                    "SELECT project_id FROM events WHERE event_type = 'exchange.extended' "
                    "AND payload->>'request_id' = %s",
                    (request_id,),
                )
            ).fetchone()
            # One that went stale wrote no event: its project is the one this machine's
            # journal noted it in, if it noted it (S4-S3B-3.8).
            noted = [
                each.project
                for each in journal.read(journal.journal_file())
                if each.request_id == request_id
            ]
            of_project = (
                extended["project_id"] == project_id
                if extended is not None
                else bool(noted) and noted[0] == project_id
            )
            same_target = recorded == typed and of_project
        elif verb == "raise":
            # Recorded under the scope its item was of, with the exhaustion it answered.
            # It is this request's only if what is typed names that very exhaustion, open
            # or closed, in this project (S6-S1-2.3).
            # Compared with the request as it was made, letter for letter, and with
            # nothing else that has been exhausted since (S6-S1-3.1).
            answered = str(said.get("occasion"))
            same_target = (
                (answered == typed or (len(typed) >= 6 and answered.startswith(typed)))
                and recorded.startswith(f"{project_id}/")
                and said.get("as") == "raise"
            )
        elif verb == "autonomy":
            same_target = recorded == f"{project_id}/{typed}"
        elif verb == "logs":
            same_target = recorded == f"{project_id}/logs"
        elif verb == "ingest":
            same_target = recorded == f"{project_id}/ingest"
        elif verb == "budget":
            # A scope, with its type, under its project; and set as a `set`, not raised.
            same_target = recorded == f"{project_id}/{typed}" and said.get("as") == "budget"
        elif verb in ("pause", "resume", "cancel", "extend") or (
            verb == "reject" and "/" in recorded
        ):
            # A feature or a story, recorded under its project and named in full: these
            # names are not abbreviated, and the same name in another project is
            # another feature.
            same_target = recorded == f"{project_id}/{typed}"
        else:
            # An item or a decision, recorded by its identity. It is this request's only
            # if it is of this project, and if what was typed names it: its identity, the
            # start of it, or for a decision its feature and number.
            of = await (
                await connection.execute(
                    "SELECT project_id FROM gates WHERE gate_id::text = %s UNION ALL "
                    "SELECT project_id FROM questions WHERE question_id::text = %s UNION ALL "
                    "SELECT project_id FROM invocations WHERE invocation_id::text = %s UNION ALL "
                    "SELECT project_id FROM integration_intents WHERE intent_id::text = %s "
                    "UNION ALL SELECT project_id FROM decisions WHERE decision_id::text = %s "
                    # A review waiting for a counterpart (S4-S3B-1.2).
                    "UNION ALL SELECT project_id FROM exchanges WHERE exchange_id::text = %s",
                    (recorded,) * 6,
                )
            ).fetchone()
            named = recorded == typed or (len(typed) >= 6 and recorded.startswith(typed))
            if not named and verb == "replace-decision" and "/" in typed:
                feature_id, _, number = typed.partition("/D")
                numbered = await (
                    await connection.execute(
                        "SELECT 1 FROM decisions WHERE decision_id::text = %s AND project_id = %s "
                        "AND feature_id = %s AND number::text = %s",
                        (recorded, project_id, feature_id, number),
                    )
                ).fetchone()
                named = numbered is not None
            same_target = named and of is not None and of["project_id"] == project_id
    # The same words, trimmed on both sides: an earlier build recorded them as typed.
    words = (
        ("problem", "analysis")
        if verb == "start"
        else ("calls",)
        if verb == "extend"
        # The limits as they were typed: the same three, said the same way.
        else ("asked",)
        if verb in ("budget", "raise", "ingest")
        else ("text", "reason")
    )
    given = {
        # How many more calls an extension allowed, as typed (S4-S3B-1.2).
        "calls": text,
        "asked": text,
        "problem": text,
        "text": text,
        "reason": reason,
        # The version it was started from, if it was from one: a request for another
        # version, or for the same words stated by the person, is another request.
        "analysis": None if analysis is None else str(analysis),
    }
    same_words = all(
        _as_asked(each, said.get(each, "")) == _as_asked(each, given[each] or "") for each in words
    )
    action = _ACTION.get(verb)
    if verb == "autonomy":
        # On, with the same limits said the same way; or off.
        action = "autonomy_off" if text == "off" else "autonomy_on"
        same_words = action == "autonomy_off" or text == "on|" + "|".join(
            str(said.get(each, ""))
            for each in ("stories", "hours", "cost_usd", "retries", "findings")
        )
    if verb == "ingest":
        # The whole of what was typed is compared above, letter for letter.
        action = f"ingest_{(text or '').split('|')[0]}"
    if verb == "logs":
        action = "logs_off" if text == "off" else "logs_on"
        # The same level, and the same number of minutes however it was typed (S8-S1-1.9).
        typed_as = (text or "").split("|")
        same_words = action == "logs_off" or (
            len(typed_as) == 3
            and typed_as[1] == said.get("level")
            # Read as it was when it was first resolved, by the one reader of minutes
            # (S8-S1-2.8).
            and _minutes(typed_as[2]) is not None
            and _minutes(typed_as[2]) == _minutes(str(said.get("minutes", "")))
        )
    if row["action"] != action or not same_target or not same_words:
        raise CannotDecide(
            f"request {request_id} is a request for something else: a request's identity is "
            "used again only to ask for the same thing. Nothing is done"
        )
    return Receipt(row["disposition"], row["outcome"], row["material"])


def _as_asked(field: str, value: Any) -> str:
    """A word as a request is compared by: trimmed, and a number of calls as the number it
    is, the way it was carried out (S4-S3B-2.7)."""
    said = str(value).strip()
    if field == "calls":
        try:
            return str(int(said))
        except ValueError:
            return said
    return said
