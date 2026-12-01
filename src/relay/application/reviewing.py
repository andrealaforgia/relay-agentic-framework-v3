"""The work of a roadmap's review (slice 4 step 3): the counterpart's review of a round,
made by a worker of the counterpart role through its own provider, and the Analyst's
response to its reply, made by a worker of the Analyst's.

Neither model calls Relay. Each replies; what the reply does is done here, in the
transaction that marks the work done, through the same services a person's actions go
through (`counterpart_replied`, `analyst_responded`, `publish_roadmap_in`)."""

from __future__ import annotations

import json
import shutil
import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from relay.application.assignments import complete
from relay.application.authoring import RoadmapTask, _entries
from relay.application.exchanges import DISPOSITIONS, ReplyRefused, still_owed
from relay.application.invocations import Effect, EffectRun, Invocations, Prepared
from relay.application.stories import (
    _revisions_of,
    _roadmap_material,
    analyst_responded,
    counterpart_replied,
    publish_roadmap_in,
)
from relay.application.tasks import Workspaces, caller_of, work_of
from relay.application.worker import Call
from relay.domain.story import ActionRefused
from relay.persistence.database import Connection, Pool
from relay.providers.claude import Confinement
from relay.providers.definitions import AgentDefinition, find_codex_definition

# The agent the counterpart of a roadmap is: the Analyst's own, as installed for Codex
# (specification section 5.3: "a Codex Analyst independently reviews").
ROADMAP_COUNTERPART = "alf-user-story-writer"

_FINDING: dict[str, Any] = {
    "type": "object",
    "properties": {
        "claim": {"type": "string"},
        "evidence": {"type": "string"},
        "resolution": {"type": "string"},
        "blocking": {"type": "boolean"},
    },
    "required": ["claim", "evidence", "resolution", "blocking"],
    "additionalProperties": False,
}
_VERDICT: dict[str, Any] = {
    "type": "object",
    "properties": {
        "finding": {"type": "string"},
        "verdict": {"enum": ["resolved", "stands"]},
        "why": {"type": "string"},
    },
    "required": ["finding", "verdict", "why"],
    "additionalProperties": False,
}
# Every property is required, and nothing else is allowed: the form a provider that
# enforces a schema strictly accepts, and one reading of every reply.
COUNTERPART_REPLY: dict[str, Any] = {
    "type": "object",
    "properties": {
        "disposition": {"enum": list(DISPOSITIONS)},
        "reviewed": {"type": "string"},
        "verdicts": {"type": "array", "items": _VERDICT},
        "findings": {"type": "array", "items": _FINDING},
        "asks": {"type": "array", "items": {"type": "string"}},
        "repeats": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["disposition", "reviewed", "verdicts", "findings", "asks", "repeats"],
    "additionalProperties": False,
}


async def _nothing(run: EffectRun) -> None:
    """What these effects do, they do where they are marked done."""


def _said(effect_settle: Any) -> Any:
    """The same settle, with a reply the service refuses said as a refusal: the call is
    rejected with why, and the next briefing says it."""

    async def settle(connection: Connection, run: EffectRun) -> Mapping[str, Any] | None:
        try:
            result: Mapping[str, Any] | None = await effect_settle(connection, run)
            return result
        except ReplyRefused as refused:
            raise ActionRefused(str(refused)) from None

    return settle


class CounterpartTask:
    """The counterpart reviews the material of one round: what the person would be shown
    at the gate, stored with the round. It is given nothing else: no checkout, no tool."""

    role = "counterpart"
    provider = "codex"

    def __init__(
        self,
        pool: Pool,
        invocations: Invocations,
        workspaces: Workspaces,
        definitions: Sequence[Path],
        host: str,
        timeout: float = 1800.0,
    ) -> None:
        self._pool = pool
        self._invocations = invocations
        self._workspaces = workspaces
        self._definitions = definitions
        self._host = host
        self._timeout = timeout
        self._worker_id: uuid.UUID | None = None

    async def prepare(
        self, assignment: Mapping[str, Any], grant: uuid.UUID, last_problem: str | None
    ) -> Call:
        read_on = await self._invocations.as_it_stands(assignment["assignment_id"])
        round_id = uuid.UUID(assignment["issued_on"]["round_id"])
        async with self._pool.connection() as connection, connection.transaction():
            await connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            if (why := await still_owed(connection, assignment)) is not None:
                raise ActionRefused(why)
            about = await _round(connection, round_id)
        if about["provider"] != self.provider:
            # Not this worker's provider: the briefing goes to nobody else's (S4-S3A-1.7).
            why = f"this worker reviews through {self.provider}, and this review is by {about['provider']}"
            await self._unable(about["exchange_id"], why)
            raise ActionRefused(why)
        definition = await self._definition(about["exchange_id"])
        workdir = self._workspaces.fresh()
        try:
            # Where the call will run, made now: a host that cannot make it cannot serve,
            # and says so, before anything is admitted (S4-S3A-2.7).
            workdir.parent.mkdir(parents=True, exist_ok=True)
        except OSError as cannot:
            why = f"this host cannot make a place for the counterpart's call: {cannot}"
            await self._unable(about["exchange_id"], why)
            raise ActionRefused(why) from None
        lines = _counterpart_briefing(about)
        if last_problem:
            lines += [
                "",
                f"Your last reply could not be used: {last_problem}. Reply again in full.",
            ]
        return Call(
            Prepared(
                provider=about["provider"],
                model=about["model"],
                # As the exchange fixed it when it started (specification 5.2).
                effort=about["effort"],
                definition=definition,
                effective_agent_sha256=definition.sha256,
                briefing="\n".join(lines) + "\n",
                schema=_counterpart_schema(about),
                read_on=read_on,
                evidence={"round_id": str(round_id), "digest": about["digest"]},
            ),
            workdir,
            Confinement((), {}),
            self._timeout,
        )

    async def _definition(self, exchange_id: uuid.UUID) -> AgentDefinition:
        """The counterpart's agent as this host has it. A host that cannot find it, or
        cannot read it, cannot serve this exchange, and that is put on record with why
        (S4-3.7, S4-S3A-1.9)."""
        try:
            return find_codex_definition(ROADMAP_COUNTERPART, self._definitions)
        except (LookupError, ValueError, OSError) as cannot:
            why = f"this host cannot prepare the counterpart's call: {cannot}"
            await self._unable(exchange_id, why)
            raise ActionRefused(why) from None

    def serving_as(self, worker_id: uuid.UUID) -> None:
        """The worker this task prepares calls for: what it cannot do is said of it."""
        self._worker_id = worker_id

    async def _unable(self, exchange_id: uuid.UUID, why: str, lacking: str | None = None) -> None:
        if self._worker_id is None:
            return  # prepared by no worker: nobody to say it of
        async with self._pool.connection() as connection, connection.transaction():
            await connection.execute(
                "INSERT INTO counterpart_unable (exchange_id, host, worker_id, reason, digest) "
                "VALUES (%s, %s, %s, %s, %s) ON CONFLICT (exchange_id, worker_id) DO UPDATE "
                "SET reason = excluded.reason, digest = excluded.digest, "
                "recorded_at = clock_timestamp()",
                (exchange_id, self._host, self._worker_id, why, lacking),
            )

    async def cannot_serve(
        self, assignment: Mapping[str, Any], why: str, lacking: str | None = None
    ) -> None:
        """Said by the worker when this host cannot launch the call: no pass of the bounds
        of its exact runtime, no statement of its policy (S4-S3A-1.8)."""
        await self._unable(uuid.UUID(assignment["issued_on"]["exchange_id"]), why, lacking)

    def problem_with(self, reply: Any) -> str | None:
        """Its form: what it means is read where it is applied, against the exchange."""
        if not isinstance(reply, dict):
            return "the reply is an object"
        if reply.get("disposition") not in DISPOSITIONS:
            return f"the disposition is one of {', '.join(DISPOSITIONS)}"
        if not isinstance(reply.get("reviewed"), str):
            return "the reply names the material it reviewed"
        for name in ("verdicts", "findings", "asks", "repeats"):
            # Left out of what was offered when there was nothing to name: none.
            if not isinstance(reply.get(name, []), list):
                return f"{name} is a list"
        return None

    async def retain(
        self, assignment: Mapping[str, Any], call: Call, invocation_id: uuid.UUID
    ) -> str | None:
        return None  # the reply is all there is of it

    def discard(self, call: Call) -> None:
        shutil.rmtree(call.workdir.parent, ignore_errors=True)

    def effects(self, invocation: Mapping[str, Any]) -> list[Effect]:
        return [Effect("review", _nothing, _said(self._review))]

    async def _review(self, connection: Connection, run: EffectRun) -> None:
        work = await work_of(connection, run)
        # Done first: what follows may end every other piece of the exchange's work.
        await complete(connection, work["assignment_id"])
        reply = {
            **run.invocation["reply"],
            # What a verdict says of why is kept with the reply; the exchange reads the
            # verdict.
        }
        await counterpart_replied(connection, uuid.UUID(work["issued_on"]["round_id"]), reply)


def _naming(identities: Sequence[str]) -> dict[str, Any]:
    """A field that names one of these, and nothing else: a model is offered exactly the
    identities it may name (step 4: a real model named findings by their claims)."""
    return {"enum": list(identities)} if identities else {"type": "string"}


def _without(schema: dict[str, Any], names: Sequence[str]) -> dict[str, Any]:
    """The schema with these fields left out: a field that could name nothing is not
    offered at all, so nothing can be invented for it (S4-S4-1.6)."""
    return {
        **schema,
        "properties": {k: v for k, v in schema["properties"].items() if k not in names},
        "required": [each for each in schema["required"] if each not in names],
    }


def _counterpart_schema(about: Mapping[str, Any]) -> dict[str, Any]:
    """The counterpart's reply, with the findings it gives verdicts on and the requests it
    may ask again named by their identities, and not offered where there are none."""
    findings = [str(each["finding_id"]) for each in about["findings"]]
    answered = [str(each["request_id"]) for each in about["answered"]]
    verdict = {
        **_VERDICT,
        "properties": {**_VERDICT["properties"], "finding": _naming(findings)},
    }
    schema = {
        **COUNTERPART_REPLY,
        "properties": {
            **COUNTERPART_REPLY["properties"],
            "verdicts": {"type": "array", "items": verdict},
            "repeats": {"type": "array", "items": _naming(answered)},
        },
    }
    return _without(
        schema, [*([] if findings else ["verdicts"]), *([] if answered else ["repeats"])]
    )


async def _round(connection: Connection, round_id: uuid.UUID) -> dict[str, Any]:
    turn = await (
        await connection.execute(
            "SELECT r.round_id, r.number, r.material, r.digest, r.exchange_id, e.provider, "
            "e.model, e.effort, e.cap, e.feature_id FROM exchange_rounds r JOIN exchanges e "
            "USING (exchange_id) WHERE r.round_id = %s",
            (round_id,),
        )
    ).fetchone()
    assert turn is not None
    findings = await (
        await connection.execute(
            "SELECT finding_id, claim, evidence, resolution, answer FROM exchange_findings "
            "WHERE exchange_id = %s AND state = 'outstanding' ORDER BY finding_id",
            (turn["exchange_id"],),
        )
    ).fetchall()
    answered = await (
        await connection.execute(
            "SELECT request_id, asked, answer FROM exchange_requests WHERE exchange_id = %s "
            "AND state = 'answered' ORDER BY request_id",
            (turn["exchange_id"],),
        )
    ).fetchall()
    return {**dict(turn), "findings": findings, "answered": answered}


def _counterpart_briefing(about: Mapping[str, Any]) -> list[str]:
    lines = [
        (
            "You review, independently, a roadmap proposed by Relay's Analyst for one feature: "
            "its user stories, in order. You are not the Analyst and you change nothing. A "
            "person decides the proposal at a gate; you say whether it holds, and why not."
        ),
        (
            "Look for gaps against the problem, stories that are not independent or not "
            "valuable on their own, dependencies in the wrong order, acceptance criteria that "
            "cannot be observed, and unnecessary complexity. Say only what you can show from "
            "the material. A product question that only the person can settle is asked, not "
            "settled by you."
        ),
        "",
        (
            f"Round {about['number']} of at most {about['cap']}. The material, as the person "
            "would be shown it:"
        ),
        json.dumps(about["material"], indent=2, sort_keys=True),
        "",
        f'Name it, exactly, as reviewed: "{about["digest"]}".',
    ]
    if about["findings"]:
        lines += ["", "Findings still outstanding, with the Analyst's answer where there is one:"]
        for each in about["findings"]:
            lines.append(f"  {each['finding_id']}: {each['claim']}")
            lines.append(f"      evidence: {each['evidence']}")
            lines.append(f"      proposed resolution: {each['resolution']}")
            if each["answer"]:
                lines.append(
                    f"      the Analyst {each['answer']['verdict']} it: {each['answer']['why']}"
                )
        lines.append(
            "Give exactly one verdict on each of these, by its identity: resolved, or stands."
        )
    else:
        # Said as the schema offers it: there is no verdicts field to give (S4-S4-2.5).
        lines += ["", "No finding is outstanding: you give no verdicts."]
    if about["answered"]:
        lines += ["", "What you asked before, and the Analyst's answers:"]
        lines += [
            f"  {each['request_id']}: {each['asked']}\n      answer: {each['answer']}"
            for each in about["answered"]
        ]
        lines.append(
            "If an answer does not answer, name that request under repeats, once. Anything "
            "else answered is closed."
        )
    lines += [
        "",
        "Your disposition:",
        "  ACCEPT: nothing found, nothing asked, nothing left standing.",
        (
            "  ACCEPT_WITH_RESERVATIONS: findings, none of them blocking; nothing asked, "
            "nothing left standing."
        ),
        "  CHALLENGE: at least one blocking finding, new, or one that stands.",
        "  REQUEST_INFORMATION: something asked, and no findings of your own.",
        (
            "Each new finding has a claim, the evidence for it in the material, the resolution "
            "you propose, and whether it blocks. Give "
            + ", ".join(
                name
                for name, offered in (
                    ("verdicts", bool(about["findings"])),
                    ("findings", True),
                    ("asks", True),
                    ("repeats", bool(about["answered"])),
                )
                if offered
            )
            + ", each a list, empty if it has nothing, and no other."
        ),
    ]
    return lines


_ANSWER: dict[str, Any] = {
    "type": "object",
    "properties": {
        "finding": {"type": "string"},
        "verdict": {"enum": ["accepted", "rebutted"]},
        "why": {"type": "string"},
    },
    "required": ["finding", "verdict", "why"],
    "additionalProperties": False,
}
_REQUEST_ANSWER: dict[str, Any] = {
    "type": "object",
    "properties": {"request": {"type": "string"}, "answer": {"type": "string"}},
    "required": ["request", "answer"],
    "additionalProperties": False,
}


class ResponseTask(RoadmapTask):
    """The Analyst answers the counterpart's reply: each outstanding finding accepted or
    rebutted with why, each request answered; and then either the proposal stands as it
    is, and is put to the counterpart again, or a revised proposal answers what was
    accepted, and is the next round."""

    delivered: Mapping[str, Any] = {
        "type": "object",
        "properties": {
            "findings": {"type": "array", "items": _ANSWER},
            "requests": {"type": "array", "items": _REQUEST_ANSWER},
            "then": {"enum": ["restate", "revise"]},
            "stories": RoadmapTask.delivered["properties"]["stories"],
        },
        "required": ["findings", "requests", "then"],
        "additionalProperties": False,
    }

    async def _about(self, connection: Connection, assignment: Mapping[str, Any]) -> dict[str, Any]:
        about = await super()._about(connection, assignment)
        if (why := await still_owed(connection, assignment)) is not None:
            raise ActionRefused(why)
        round_id = uuid.UUID(assignment["issued_on"]["round_id"])
        turn = await (
            await connection.execute(
                "SELECT number, reply, material, exchange_id FROM exchange_rounds "
                "WHERE round_id = %s",
                (round_id,),
            )
        ).fetchone()
        assert turn is not None
        about["round"] = {
            "number": turn["number"],
            "reply": turn["reply"],
            "material": turn["material"],
            "findings": await (
                await connection.execute(
                    "SELECT finding_id, claim, evidence, resolution FROM exchange_findings "
                    "WHERE exchange_id = %s AND state = 'outstanding' ORDER BY finding_id",
                    (turn["exchange_id"],),
                )
            ).fetchall(),
            "requests": await (
                await connection.execute(
                    "SELECT request_id, asked, history FROM exchange_requests "
                    "WHERE exchange_id = %s AND state = 'unanswered' ORDER BY request_id",
                    (turn["exchange_id"],),
                )
            ).fetchall(),
        }
        return about

    def _evidence(self, about: Mapping[str, Any]) -> dict[str, Any]:
        return {**super()._evidence(about), "round_id": str(about["issued_on"]["round_id"])}

    def _asked_for(self, about: Mapping[str, Any]) -> Mapping[str, Any]:
        """What this response is to deliver, with each finding and request it answers named
        by its identity, and offered only those: a real Analyst named them otherwise."""
        turn = about["round"]
        findings = [str(each["finding_id"]) for each in turn["findings"]]
        requests = [str(each["request_id"]) for each in turn["requests"]]
        answer = {**_ANSWER, "properties": {**_ANSWER["properties"], "finding": _naming(findings)}}
        replied = {
            **_REQUEST_ANSWER,
            "properties": {**_REQUEST_ANSWER["properties"], "request": _naming(requests)},
        }
        return _without(
            {
                **self.delivered,
                "properties": {
                    **self.delivered["properties"],
                    "findings": {"type": "array", "items": answer},
                    "requests": {"type": "array", "items": replied},
                },
            },
            [*([] if findings else ["findings"]), *([] if requests else ["requests"])],
        )

    def _briefing(self, about: Mapping[str, Any]) -> list[str]:
        roadmap = super()._briefing(about)
        # The roadmap's context as the Analyst always has it, up to what it is asked to
        # deliver, which is said here instead.
        context = roadmap[: roadmap.index("What to deliver: the stories of the roadmap, in order. "
                                          "Each story is small, valuable on its own, independent "
                                          "of the ones after it, and testable: its acceptance "
                                          "criteria are what would be observed if it were "
                                          "delivered.")]  # fmt: skip
        turn = about["round"]
        lines = [
            *context,
            (
                f"Your proposal (revision {about['proposed']}) was reviewed by an independent "
                f"counterpart, round {turn['number']}. It replied "
                f"{turn['reply'].get('disposition')}."
            ),
        ]
        lines += [
            "",
            "Your proposal, exactly as the counterpart reviewed it (as the person would see it):",
            json.dumps(turn["material"], indent=2, sort_keys=True),
        ]
        verdicts = [each for each in turn["reply"].get("verdicts", []) if isinstance(each, dict)]
        if verdicts:
            lines += ["", "What the counterpart said of the findings it was shown before:"]
            lines += [
                f"  {each.get('finding')}: {each.get('verdict')}"
                + (f", because {each['why']}" if each.get("why") else "")
                for each in verdicts
            ]
        if turn["findings"]:
            lines += ["", "Findings outstanding: accept or rebut each, by its identity, with why."]
            for each in turn["findings"]:
                lines.append(f"  {each['finding_id']}: {each['claim']}")
                lines.append(f"      evidence: {each['evidence']}")
                lines.append(f"      proposed resolution: {each['resolution']}")
        if turn["requests"]:
            lines += ["", "What the counterpart asks: answer each, by its identity."]
            for each in turn["requests"]:
                lines.append(f"  {each['request_id']}: {each['asked']}")
                # Asked again: what was answered before, and that it did not answer
                # (S4-S3A-3.7).
                lines += [
                    f"      you answered before: {earlier.get('answer')}; the counterpart saw "
                    f"that in round {earlier.get('seen_in_round')} and asked again"
                    for earlier in (each["history"] or [])
                    if isinstance(earlier, dict)
                ]
        lines += [
            "",
            (
                'Then say "restate" if the proposal stands as it is, and it is put to the '
                'counterpart again; or "revise", and give the roadmap as it should now be, '
                "under stories, in the form below. A revision answers what you accepted."
            ),
            *roadmap[len(context) + 1 :],
        ]
        return lines

    def _problem_with_delivered(self, delivered: Any) -> str | None:
        if not isinstance(delivered, dict):
            return "what is delivered is an object"
        if delivered.get("then") == "revise":
            if "stories" not in delivered:
                return "a revision gives the roadmap as it should now be, under stories"
            return super()._problem_with_delivered(delivered)
        if delivered.get("stories"):
            return "a proposal that stands as it is gives no stories"
        if any(
            isinstance(each, dict) and each.get("verdict") == "accepted"
            for each in delivered.get("findings", [])
        ):
            # An accepted finding is answered by the revision that changes the proposal
            # for it: a proposal restated unchanged answers nothing (S4-S3A-1.5).
            return "a finding accepted is answered by a revision, and this restates the proposal"
        return None

    def _deliver(self, invocation: Mapping[str, Any]) -> list[Effect]:
        return [Effect("respond", _nothing, self._respond)]

    async def _respond(self, connection: Connection, run: EffectRun) -> None:
        work = await work_of(connection, run)
        read = run.invocation["evidence"]
        delivered = run.invocation["reply"]["delivered"]
        round_id = uuid.UUID(work["issued_on"]["round_id"])
        await complete(connection, work["assignment_id"])
        response = {
            "findings": delivered.get("findings", []),
            "requests": delivered.get("requests", []),
        }
        restate = delivered["then"] == "restate"
        if not restate:
            now = await _revisions_of(connection, work["project_id"], work["feature_id"])
            if now != (read["revises"], read["replaces"]):
                raise ActionRefused("the roadmap moved on while this response was being written")
        reviewed = await (
            await connection.execute(
                "SELECT material FROM exchange_rounds WHERE round_id = %s", (round_id,)
            )
        ).fetchone()
        await analyst_responded(connection, round_id, response, restate=restate)
        if not restate:
            await publish_roadmap_in(
                connection,
                caller_of(run.invocation),
                work["project_id"],
                work["feature_id"],
                _entries(delivered, read["stories"]),
                basis=run.invocation["expects"]["basis"],
                revises=read["revises"],
                replaces=read["replaces"],
                submitted_for=work["assignment_id"],
            )
            accepted = any(each["verdict"] == "accepted" for each in delivered.get("findings", []))
            _, proposed = await _revisions_of(connection, work["project_id"], work["feature_id"])
            feature = await (
                await connection.execute(
                    "SELECT * FROM features WHERE project_id = %s AND feature_id = %s",
                    (work["project_id"], work["feature_id"]),
                )
            ).fetchone()
            assert reviewed is not None and feature is not None and proposed is not None
            revised = await _roadmap_material(connection, work["project_id"], feature, proposed)
            # What the counterpart will review: the stories and the decisions in force, an
            # assumption the response records among them (S4-S3A-3.6).
            if accepted and all(
                revised.get(part) == reviewed["material"].get(part)
                for part in ("stories", "decisions")
            ):
                # A finding accepted is answered by a proposal that changes: the same
                # stories again answer nothing (S4-S3A-2.9). Refused, and nothing of it
                # stays.
                raise ActionRefused(
                    "a finding accepted is answered by a revision that changes the proposal, "
                    "and this one proposes the same stories, under the same decisions, as the "
                    "one reviewed"
                )
