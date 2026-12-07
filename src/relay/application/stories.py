"""Stories, roadmaps and the gates at which only the Product Owner decides.

Everything here is state the control plane owns. Roles propose (a roadmap, a sealed list
of behaviours, an assessment); code decides what that makes possible; and a gate is
settled by a person, on the exact review that person was shown.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal
from types import MappingProxyType
from typing import Any

from psycopg.types.json import Jsonb

from relay.application import autonomy, budgets, exchanges
from relay.application.assignments import (
    CORRECT,
    PLAN,
    REVISE,
    ROADMAP_WORK,
    owe,
    owe_again,
    retire_all_of_feature,
    retire_all_of_story,
    retire_what_a_roadmap_answers,
    revoke_unstarted_grants,
)
from relay.application.closure import (
    CANCELLED,
    PAUSED,
    as_shown,
    closure_of_feature,
    closure_of_story,
    decisions_in_force,
    feature_basis,
    lock_gate,
    require_basis,
    require_open,
    require_startable,
    story_basis,
)
from relay.application.completion import end_request as end_completion_request
from relay.application.completion import evaluate_completion, roadmap_changed
from relay.application.completion import settle_gate as settle_completion_gate
from relay.application.confirmation import confirmation_in
from relay.application.inbox import review_basis, review_evidence
from relay.application.owed import owe_what_is_needed
from relay.domain.evidence import ProcessContract
from relay.domain.identifiers import require_identifier
from relay.domain.story import (
    HOLDING_THE_SLOT,
    IN_A_PROJECT,
    IN_A_PROJECT_FROM_AN_ANALYSIS,
    ON_A_FEATURE,
    ON_A_FEATURE_AS_SEEN,
    ON_A_STORY,
    ON_A_STORY_AS_SEEN,
    ActionRefused,
    Candidate,
    Entry,
    HumanAction,
    Member,
    Principal,
    PrincipalKind,
    Receipt,
    SealRefused,
    StoryState,
    answer_again,
    next_story_to_release,
    permits_behaviour_work,
    require_human,
    require_sealable,
    require_well_formed,
    why_not_a_revision,
)
from relay.persistence.database import Connection, Pool
from relay.persistence.ledger import append_event
from relay.persistence.outbox import enqueue
from relay.transport.envelope import Envelope, MessageKind

CONTROL_PLANE = "relay/control-plane"


@dataclass(frozen=True)
class StoryDraft:
    """A story as proposed: a new one, which may be the correction of a rejected story."""

    story_id: str
    title: str
    outcome: str
    criteria: Mapping[str, str]
    corrects: str | None = None

    def __post_init__(self) -> None:
        # A copy of its own, taken before anything is checked: what is validated here,
        # stored and shown must be one and the same thing.
        criteria = MappingProxyType(dict(self.criteria))
        object.__setattr__(self, "criteria", criteria)
        require_identifier("story", self.story_id)
        if not self.title.strip() or not self.outcome.strip():
            raise ValueError("a story needs a title and the outcome it is for")
        if not criteria:
            raise ValueError("a story needs at least one acceptance criterion")
        for criterion_id, text in criteria.items():
            require_identifier("criterion", criterion_id)
            if not text.strip():
                raise ValueError(f"criterion {criterion_id} says nothing")


@dataclass(frozen=True)
class Kept:
    """A story of the roadmap being revised, as it is, at the place this entry holds."""

    story_id: str


@dataclass(frozen=True)
class Reworded:
    """A planned story given a new text. It names the story's revision and decision
    basis as the Analyst read them: if either has moved by approval, this is no longer
    an edit of that story."""

    story_id: str
    title: str
    outcome: str
    criteria: Mapping[str, str]
    story_revision: int
    story_basis: int

    def __post_init__(self) -> None:
        text = StoryDraft(self.story_id, self.title, self.outcome, self.criteria)
        object.__setattr__(self, "criteria", text.criteria)


@dataclass(frozen=True)
class Dropped:
    """A planned story left out, with the revision and basis it was read at."""

    story_id: str
    story_revision: int
    story_basis: int


Proposed = StoryDraft | Kept | Reworded | Dropped


@dataclass(frozen=True)
class Roadmap:
    """Where a feature's roadmap stands: the revision in force, the proposal waiting, and
    the stories in force, in order."""

    effective: int | None
    proposed: int | None
    stories: tuple[str, ...]


@dataclass(frozen=True)
class InboxItem:
    """Something waiting for the Product Owner, with exactly what there is to decide on."""

    gate_id: uuid.UUID
    kind: str
    story_id: str | None
    manifest: dict[str, Any]
    manifest_digest: str


class Stories:
    def __init__(self, pool: Pool) -> None:
        self._pool = pool

    async def open_feature(
        self, principal: Principal, project_id: str, feature_id: str, problem: str
    ) -> None:
        require_human(principal)
        if not problem.strip():
            raise ValueError("a feature starts from a stated problem")
        async with self._pool.connection() as connection, connection.transaction():
            await lock_gate(connection, project_id)
            await _open_feature_in(connection, principal, project_id, feature_id, problem)

    async def start_feature(self, project_id: str, action: HumanAction) -> Receipt:
        """The Product Owner starts a feature from a stated problem. Relay names it, and
        the receipt says the name. The receipt is committed with the feature: the same
        request sent again is given it again, and starts nothing more."""
        require_human(action.principal)
        require_well_formed(
            action, IN_A_PROJECT_FROM_AN_ANALYSIS if "analysis" in action.payload else IN_A_PROJECT
        )
        action = replace(action, target=project_id)
        async with self._pool.connection() as connection, connection.transaction():
            await lock_gate(connection, project_id, exclusive=True)
            if (seen := answer_again(action, await _recorded(connection, action))) is not None:
                return seen
            row = await (
                await connection.execute(
                    "SELECT count(*) AS n FROM features WHERE project_id = %s", (project_id,)
                )
            ).fetchone()
            assert row is not None
            # A name nobody has: features opened by other means chose their own names,
            # and the next number may be one of them.
            number = int(row["n"]) + 1
            while await (
                await connection.execute(
                    "SELECT 1 FROM features WHERE project_id = %s AND feature_id = %s",
                    (project_id, f"F{number}"),
                )
            ).fetchone():
                number += 1
            feature_id = f"F{number}"
            if not action.payload["problem"].strip():
                raise ActionRefused("a feature starts from a stated problem")
            await _open_feature_in(
                connection, action.principal, project_id, feature_id, action.payload["problem"]
            )
            if "analysis" in action.payload:
                # The feature keeps what its problem was written from: the theory its
                # analysis's conversation had been supplied, as recorded then (I-7.8).
                # And the behaviour it was started from, with the versions it read (I-9, C-7).
                await connection.execute(
                    "UPDATE features SET drew_on = a.drew_on, origin = CASE WHEN a.subject IS NULL "
                    "THEN NULL ELSE jsonb_build_object('selected', a.subject, 'versions_read', "
                    "coalesce(a.drew_on->'versions', '[]'::jsonb)) END FROM analyses a WHERE "
                    "a.project_id = %s AND a.version::text = %s AND features.project_id = %s "
                    "AND features.feature_id = %s",
                    (project_id, action.payload["analysis"], project_id, feature_id),
                )
            origin = await (
                await connection.execute(
                    "SELECT origin FROM features WHERE project_id = %s AND feature_id = %s",
                    (project_id, feature_id),
                )
            ).fetchone()
            selected = (origin or {}).get("origin")
            receipt = Receipt(
                "effective",
                f"started {feature_id}"
                + (
                    f", from behaviour {selected['selected']['behaviour']} of theory version "
                    f"{selected['selected']['version']}; its analysis read version(s) "
                    f"{', '.join(str(each) for each in selected['versions_read']) or 'none'}"
                    if selected
                    else ""
                ),
            )
            await _record(connection, action, receipt)
        return receipt

    async def publish_roadmap(
        self,
        principal: Principal,
        project_id: str,
        feature_id: str,
        entries: Sequence[Proposed],
        *,
        basis: int,
        revises: int | None = None,
        replaces: int | None = None,
        submitted_for: uuid.UUID | None = None,
    ) -> uuid.UUID:
        """The Analyst's proposal for a feature's roadmap: its first, or a revision of
        the one in force. `submitted_for` is the work that asked for it: with a
        counterpart reviewing roadmaps, a proposal is published for that work or not at
        all, and what is returned is the round owed until its gate opens. It names the decision basis it was written on, the revision
        it revises and the waiting proposal it replaces, each `None` if there is none;
        all three are compared under the lock. It is stored whole and changes nothing
        until a person approves it at the gate this opens."""
        async with self._pool.connection() as connection, connection.transaction():
            return await publish_roadmap_in(
                connection,
                principal,
                project_id,
                feature_id,
                entries,
                basis=basis,
                revises=revises,
                replaces=replaces,
                submitted_for=submitted_for,
            )

    async def seal(
        self,
        principal: Principal,
        project_id: str,
        story_id: str,
        *,
        story_revision: int,
        list_revision: int,
        basis: int,
    ) -> uuid.UUID:
        """The Verifier vouches that the behaviours of one named list revision, and no
        others, show the story's criteria, under the decisions of one named basis. A seal
        that arrives after the list or the decisions have moved on vouches for something
        that is no longer there, and is refused. Returns the seal's identity, which an
        assessment has to name."""
        async with self._pool.connection() as connection, connection.transaction():
            return await seal_in(
                connection,
                principal,
                project_id,
                story_id,
                story_revision=story_revision,
                list_revision=list_revision,
                basis=basis,
            )

    async def assess(
        self,
        principal: Principal,
        project_id: str,
        story_id: str,
        statement: str,
        *,
        story_revision: int,
        list_revision: int,
        basis: int,
        seal: uuid.UUID,
        verdict: str | None = None,
    ) -> None:
        """The Analyst says whether one named sealed list demonstrates the outcome. The
        statement is shown to the Product Owner as written, so it must be about the seal
        and the decisions the Analyst read, and is refused if either has moved on."""
        async with self._pool.connection() as connection, connection.transaction():
            return await assess_in(
                connection,
                principal,
                project_id,
                story_id,
                statement,
                story_revision=story_revision,
                list_revision=list_revision,
                basis=basis,
                seal=seal,
                verdict=verdict,
            )

    async def decide(self, action: HumanAction) -> Receipt:
        """Apply one thing a person asked for on one gate. However often the request
        arrives it is applied once, and what the caller is told is what happened to
        exactly that request."""
        require_human(action.principal)
        require_well_formed(action)
        try:
            gate_id = uuid.UUID(action.target)
        except ValueError:
            raise ActionRefused("no such gate") from None
        async with self._pool.connection() as connection, connection.transaction():
            located = await (
                await connection.execute(
                    "SELECT project_id, feature_id, kind, story_id FROM gates WHERE gate_id = %s",
                    (gate_id,),
                )
            ).fetchone()
            if located is None:
                raise ActionRefused("no such gate")
            if located["kind"] == "completion":
                if action.action not in ("retry", "request_changes"):
                    raise ActionRefused(
                        "a final check that failed is answered with retry or "
                        "request_changes, and nothing else"
                    )
            elif action.action == "retry":
                raise ActionRefused("'retry' is for a feature whose final check failed")
            project_id = located["project_id"]
            # A roadmap gate is decided under the exclusive gate lock, as its proposal
            # was published: approving it reads and rewrites other stories.
            await lock_gate(connection, project_id, exclusive=located["kind"] != "story")
            # Story, then project, then feature: the order every transition uses. The
            # project comes before any feature because releasing the next story, under
            # the project lock, may reach into a feature other than this one.
            story = (
                await _locked_story(connection, project_id, located["story_id"])
                if located["story_id"]
                else None
            )
            await _locked_project(connection, project_id)
            await _locked_feature(connection, project_id, located["feature_id"])
            if (seen := answer_again(action, await _recorded(connection, action))) is not None:
                return seen
            gate = await (
                await connection.execute(
                    "SELECT * FROM gates WHERE gate_id = %s FOR UPDATE", (gate_id,)
                )
            ).fetchone()
            assert gate is not None
            stopped = await closure_of_feature(
                connection, project_id, located["feature_id"], located["story_id"]
            )
            if gate["state"] == "open" and stopped is not None and stopped != CANCELLED:
                # Nothing is decided while the feature is paused or a question covers
                # the gate, and nothing is recorded: the gate is still there to be
                # decided afterwards. A gate that is no longer open is another matter:
                # it will never be decided, and saying it waits would be untrue.
                raise ActionRefused(f"the feature is {stopped}: its gates wait")
            if gate["kind"] == "supersession":
                from relay.application import supersessions  # it imports this module

                current = await supersessions.basis_of_gate(connection, gate)
                gate = await (
                    await connection.execute("SELECT * FROM gates WHERE gate_id = %s", (gate_id,))
                ).fetchone()
                assert gate is not None
            elif gate["kind"] == "completion":
                # Nothing changes what this gate was opened on while it is open: no
                # roadmap is proposed meanwhile, and a decision over the feature
                # supersedes the gate in its own transaction.
                current = gate["basis"]
            else:
                current = await _basis_now(connection, gate, story)
            if gate["state"] != "open" or gate["basis"] != current:
                if gate["state"] == "open":
                    # What this gate showed is no longer what there is to decide on.
                    await _close_gate(connection, gate, "superseded", "superseded")
                receipt = Receipt("stale", "nothing changed: this gate is no longer open")
                await _record(connection, action, receipt)
                return receipt
            if gate["kind"] == "roadmap" and await _reviewed_material_moved(connection, gate):
                # S4-3.2: what the gate was opened on is not what would be shown now: a
                # model's assumption, say, recorded while it waited. Approving it would
                # approve something nobody reviewed. It is put again, as it now is.
                await _close_gate(connection, gate, "superseded", "superseded")
                await reopen_roadmap_gate(connection, project_id, gate["feature_id"])
                receipt = Receipt(
                    "stale", "nothing changed: what this gate showed has changed since it opened"
                )
                await _record(connection, action, receipt)
                return receipt
            if gate["kind"] != "story" and action.action == "reject":
                raise ActionRefused(
                    "'reject' is not something that can be done here: a roadmap is sent "
                    "back with request_changes"
                )
            outcome = {"approve": "approved", "reject": "rejected", "retry": "retried"}.get(
                action.action, "changes_requested"
            )
            moved_on = (
                await _settle_roadmap(
                    connection, gate, outcome, str(action.payload.get("reason", ""))
                )
                if gate["kind"] == "roadmap"
                else ""
            )
            if moved_on:
                # What this proposal is about has changed since it was written. It is
                # not approved as it stands; the Analyst proposes again.
                # And it is over: left waiting, it would stand in the way of the very
                # work that is owed to replace it.
                await _end_proposal(
                    connection,
                    project_id,
                    located["feature_id"],
                    gate["basis"]["roadmap_revision"],
                    "sent_back",
                )
                await _owe_roadmap_work_again(
                    connection,
                    project_id,
                    located["feature_id"],
                    f"your proposal could not be approved as it stood: {moved_on}",
                )
                receipt = Receipt("stale", f"nothing changed: {moved_on}")
                await _record(connection, action, receipt)
                return receipt
            await _close_gate(connection, gate, "decided", outcome)
            reviewed = (
                await exchanges.of_gate(connection, gate["gate_id"])
                if gate["kind"] == "roadmap" and outcome == "approved"
                else None
            )
            if gate["kind"] == "story":
                assert story is not None
                await _settle_story(connection, story, outcome)
            elif gate["kind"] == "supersession":
                await supersessions.settle_gate(connection, gate, outcome)
            elif gate["kind"] == "completion":
                await settle_completion_gate(connection, gate, outcome)
            await append_event(
                connection,
                project_id,
                f"gate.{outcome}",
                subject_id=located["story_id"] or located["feature_id"],
                payload={
                    "gate_id": str(gate_id),
                    "kind": gate["kind"],
                    "by": action.principal.identity,
                    "request_id": action.request_id,
                    "manifest_digest": gate["manifest_digest"],
                    # What the person said, kept apart from what Relay records about it.
                    "said": dict(action.payload),
                },
            )
            await release_next(connection, project_id)
            await evaluate_completion(connection, project_id, located["feature_id"])
            # An approval of a reviewed roadmap names the material it approved, as the
            # gate showed it; its replay names it too (S4-S2-2.9).
            receipt = Receipt("effective", outcome, reviewed["gate_material"] if reviewed else None)
            await _record(connection, action, receipt)
            return receipt

    async def inbox(self, project_id: str) -> list[InboxItem]:
        """What is waiting for the Product Owner, read from the durable record."""
        async with self._pool.connection() as connection:
            rows = await (
                await connection.execute(
                    "SELECT g.gate_id, g.kind, g.story_id, g.manifest, g.manifest_digest "
                    "FROM inbox_items i JOIN gates g USING (gate_id) "
                    "WHERE i.project_id = %s AND i.state = 'open' ORDER BY i.opened_at",
                    (project_id,),
                )
            ).fetchall()
        return [InboxItem(**row) for row in rows]

    async def decide_review(self, project_id: str, action: HumanAction) -> Receipt:
        """The Product Owner on a review waiting for a counterpart that cannot be had:
        `retry` wants the counterpart's work again, and buys nothing by itself; `waive`
        goes on without it, and its gate opens as it stands. Held to the review as it was
        shown; answered once however often the request is sent."""
        require_human(action.principal)
        require_well_formed(action, ON_A_REVIEW)
        try:
            exchange_id = uuid.UUID(action.target)
        except ValueError:
            raise ActionRefused("there is no such review") from None
        async with self._pool.connection() as connection, connection.transaction():
            await lock_gate(connection, project_id, exclusive=True)
            if (seen := answer_again(action, await _recorded(connection, action))) is not None:
                return seen
            exchange = await (
                await connection.execute(
                    "SELECT * FROM exchanges WHERE exchange_id = %s AND project_id = %s FOR UPDATE",
                    (exchange_id, project_id),
                )
            ).fetchone()
            shown = await review_evidence(connection, exchange_id) if exchange else None
            if exchange is None or shown is None:
                receipt = Receipt("stale", "nothing changed: this review is not waiting for you")
            elif action.payload["as_seen"] != review_basis(exchange_id, shown):
                receipt = Receipt(
                    "stale", "nothing changed: this review has changed since it was shown"
                )
            elif action.action == "retry":
                receipt = await review_wanted_again(connection, dict(exchange))
            else:
                done = await _gate_without_more_review(connection, dict(exchange), waived=True)
                receipt = (
                    Receipt("effective", f"waived: its gate is open, {done['outcome']}")
                    if done["next"] == "gate"
                    else Receipt("stale", f"nothing changed: {done['next']}")
                )
            if receipt.disposition == "effective":
                assert exchange is not None
                await append_event(
                    connection,
                    project_id,
                    f"exchange.{action.action}",
                    subject_id=str(exchange_id),
                    payload={"by": action.principal.identity, "request_id": action.request_id},
                )
                await exchanges.end_work_overtaken(connection, project_id, exchange["feature_id"])
            await _record(connection, action, receipt)
            return receipt

    async def extend_review(self, project_id: str, action: HumanAction) -> Receipt:
        """The Product Owner allows the live review of a feature a number more counterpart
        calls (S4-3.6). It adds capacity and authorises nothing: it launches nothing and
        retries nothing. Held to the allowance as it was shown; once per request."""
        require_human(action.principal)
        require_well_formed(action, ON_A_REVIEWS_ALLOWANCE)
        try:
            more = int(action.payload["calls"])
            shown = int(action.payload["allowance"])
        except ValueError:
            raise ActionRefused("an extension is a whole number of calls") from None
        if not 1 <= more <= MOST_CALLS_AT_ONCE:
            raise ActionRefused(
                f"an extension allows between 1 and {MOST_CALLS_AT_ONCE} more calls"
            )
        feature_id = action.target
        # Recorded, as a pause is, under its project and its feature named in full.
        action = replace(action, target=f"{project_id}/{feature_id}")
        async with self._pool.connection() as connection, connection.transaction():
            await lock_gate(connection, project_id, exclusive=True)
            if (seen := answer_again(action, await _recorded(connection, action))) is not None:
                return seen
            exchange = await live_review(connection, project_id, feature_id, lock=True)
            if exchange is None:
                receipt = Receipt(
                    "stale", f"nothing changed: no review of {feature_id} is under way"
                )
            elif exchange["allowance"] + more > 2**31 - 1:
                # More than a review can hold (S4-S3B-2.12).
                receipt = Receipt(
                    "stale", "nothing changed: that is more calls than a review holds"
                )
            elif (
                str(exchange["exchange_id"]) != action.payload["review"]
                or exchange["allowance"] != shown
            ):
                # Another review than the one shown (its proposal was replaced meanwhile),
                # or the same one with another allowance: neither is what was confirmed
                # (S4-S3B-1.1).
                receipt = Receipt(
                    "stale",
                    "nothing changed: the review's allowance has changed since it was shown",
                )
            else:
                await connection.execute(
                    "UPDATE exchanges SET allowance = allowance + %s WHERE exchange_id = %s",
                    (more, exchange["exchange_id"]),
                )
                receipt = Receipt(
                    "effective",
                    f"the review of {feature_id} is allowed {shown + more} call(s), "
                    f"{exchange['used']} used",
                )
                await append_event(
                    connection,
                    project_id,
                    "exchange.extended",
                    subject_id=str(exchange["exchange_id"]),
                    payload={"by": action.principal.identity, "calls": more,
                             "allowance": shown + more, "request_id": action.request_id},
                )  # fmt: skip
            await _record(connection, action, receipt)
            return receipt

    async def reject(self, project_id: str, action: HumanAction) -> Receipt:
        """The Product Owner sets aside a story that is being worked on, for instance
        because an answer has changed what it should do. The action names the story's
        revision and decision basis as the person saw them: if either has moved, or the
        story is no longer being worked on, nothing changes and the receipt says so."""
        require_human(action.principal)
        require_well_formed(action, ON_A_STORY_AS_SEEN if "state" in action.payload else ON_A_STORY)
        story_id = action.target
        try:
            revision, basis = int(action.payload["revision"]), int(action.payload["basis"])
        except ValueError:
            raise ActionRefused("reject names a revision and a basis, as numbers") from None
        # A story's name is its project's own: the receipt is for this project's story.
        action = replace(action, target=f"{project_id}/{story_id}")
        async with self._pool.connection() as connection, connection.transaction():
            await lock_gate(connection, project_id, exclusive=True)
            story = await _locked_story(connection, project_id, story_id)
            await _locked_project(connection, project_id)
            if (seen := answer_again(action, await _recorded(connection, action))) is not None:
                return seen
            as_seen = (revision, basis) == (
                story["revision"],
                await story_basis(connection, project_id, story_id),
            )
            # From a command: also the state the person was shown it in. A story that
            # was planned when a rejection was prepared, and has been released since at
            # the same revision, is not the story that was shown.
            as_seen = as_seen and action.payload.get("state", story["state"]) == story["state"]
            if not as_seen or not permits_behaviour_work(StoryState(story["state"])):
                receipt = Receipt(
                    "stale",
                    f"nothing changed: {story_id} is {story['state'].replace('_', ' ')} at "
                    f"revision {story['revision']}, not what this was about",
                )
                await _record(connection, action, receipt)
                return receipt
            await _reject(connection, story)
            await append_event(
                connection,
                project_id,
                "story.rejected",
                subject_id=story_id,
                payload={
                    "by": action.principal.identity,
                    "request_id": action.request_id,
                    "revision": revision,
                    "said": {"reason": action.payload["reason"]},
                },
            )
            await release_next(connection, project_id)
            receipt = Receipt("effective", "rejected")
            await _record(connection, action, receipt)
            return receipt

    async def roadmap_of(self, project_id: str, feature_id: str) -> Roadmap:
        """Where the feature's roadmap stands, as a role reads it before proposing a
        revision: what it reads here is what its proposal has to name."""
        async with self._pool.connection() as connection, connection.transaction():
            await lock_gate(connection, project_id)
            effective, proposed = await _revisions_of(connection, project_id, feature_id)
            members = await _members(connection, project_id, feature_id, effective)
        return Roadmap(effective, proposed, tuple(member.story_id for member in members))

    async def seal_of(self, project_id: str, story_id: str) -> uuid.UUID | None:
        """The story's current seal, which an assessment names."""
        async with self._pool.connection() as connection:
            row = await (
                await connection.execute(
                    "SELECT seal_id FROM stories WHERE project_id = %s AND story_id = %s",
                    (project_id, story_id),
                )
            ).fetchone()
        if row is None:
            raise LookupError(f"unknown story {story_id!r} in project {project_id!r}")
        seal: uuid.UUID | None = row["seal_id"]
        return seal

    async def revisions_of(self, project_id: str, story_id: str) -> tuple[int, int]:
        """The story revision and the list revision as they stand. A role reads these
        with what it is about to vouch for, and hands them back with its seal or its
        assessment."""
        async with self._pool.connection() as connection:
            row = await (
                await connection.execute(
                    "SELECT revision, list_revision FROM stories "
                    "WHERE project_id = %s AND story_id = %s",
                    (project_id, story_id),
                )
            ).fetchone()
        if row is None:
            raise LookupError(f"unknown story {story_id!r} in project {project_id!r}")
        return row["revision"], row["list_revision"]

    async def state_of(self, project_id: str, story_id: str) -> StoryState:
        async with self._pool.connection() as connection:
            row = await (
                await connection.execute(
                    "SELECT state FROM stories WHERE project_id = %s AND story_id = %s",
                    (project_id, story_id),
                )
            ).fetchone()
        if row is None:
            raise LookupError(f"unknown story {story_id!r} in project {project_id!r}")
        return StoryState(row["state"])


async def add_behaviour_to_story(
    connection: Connection,
    project_id: str,
    story_id: str,
    demonstrates: Sequence[str],
    basis: int,
    story_revision: int,
) -> int:
    """Make room for one more behaviour in a story that is being worked on, and return
    its position. Any change to the list makes a new list revision, which the Verifier
    has not vouched for until it is sealed again."""
    story = await _locked_story(connection, project_id, story_id)
    _require_at_work(story)
    await require_startable(connection, project_id, story_id)
    require_basis(basis, await story_basis(connection, project_id, story_id))
    if story_revision != story["revision"]:
        raise ActionRefused(
            f"{story_id} has moved on: this was proposed against revision {story_revision}, "
            f"and it is now at revision {story['revision']}"
        )
    if not demonstrates:
        # It could be built and integrated, and then no list containing it could ever
        # be sealed: the story would hold the project and never reach its gate.
        raise ActionRefused("a behaviour demonstrates at least one acceptance criterion")
    unknown = sorted(set(demonstrates) - set(story["criteria"]))
    if unknown:
        raise ActionRefused(f"{story_id} has no acceptance criteria {unknown}")
    listed = await _behaviours_of(connection, project_id, story_id)
    # The story's next behaviour is being said: whoever was owed the saying of it.
    await _step_made(connection, project_id, story_id, ["specify"])
    await connection.execute(
        "UPDATE stories SET list_revision = list_revision + 1 "
        "WHERE project_id = %s AND story_id = %s",
        (project_id, story_id),
    )
    return len(listed) + 1


async def require_story_at_work(
    connection: Connection,
    project_id: str,
    behaviour: Mapping[str, Any],
    *,
    entering_design: bool,
    on_its_contract: bool = False,
) -> None:
    """Refuse to start anything on a behaviour whose story is not being worked on. Called
    with the behaviour's row already locked; the story is locked after it, shared, so the
    story cannot reach its gate while this transaction is deciding."""
    story = await (
        await connection.execute(
            "SELECT * FROM stories WHERE project_id = %s AND story_id = %s FOR SHARE",
            (project_id, behaviour["story_id"]),
        )
    ).fetchone()
    assert story is not None
    _require_at_work(story)
    # Work that runs, reviews or integrates the behaviour relies on its contract and the
    # evidence gathered so far; work before that relies on the story alone.
    await require_startable(
        connection,
        project_id,
        behaviour["story_id"],
        behaviour["behaviour_id"] if on_its_contract else None,
    )
    if entering_design:
        earlier = await (
            await connection.execute(
                "SELECT behaviour_id FROM behaviours WHERE project_id = %s AND story_id = %s "
                "AND position < %s AND state NOT IN ('integrated', 'completed') "
                "ORDER BY position LIMIT 1",
                (project_id, behaviour["story_id"], behaviour["position"]),
            )
        ).fetchone()
        if earlier is not None:
            raise ActionRefused(
                f"{behaviour['behaviour_id']} waits for {earlier['behaviour_id']} to be integrated"
            )


async def evaluate_story_gate(connection: Connection, project_id: str, story_id: str) -> None:
    """Open the story's gate if it has everything it needs; if it has not, owe what it
    needs next."""
    await _evaluate_story_gate(connection, project_id, story_id)
    await owe_what_is_needed(connection, project_id)


async def _evaluate_story_gate(connection: Connection, project_id: str, story_id: str) -> None:
    """Open the story's gate if, and only if, everything it needs is on record: the
    latest list of behaviours is sealed, every one of them is integrated, and the Analyst
    has assessed that list. Run after each event that could complete the set, in that
    event's transaction, so the order in which they happen does not matter."""
    story = await _locked_story(connection, project_id, story_id)
    if not permits_behaviour_work(StoryState(story["state"])) or _is_unsealed(story):
        return
    if await closure_of_story(connection, project_id, story_id) is not None:
        return  # a closed feature opens no gate; resume looks again
    listed = await _behaviours_of(connection, project_id, story_id)
    assessment = await _assessment(connection, story)
    if assessment is None or any(row["state"] != "integrated" for row in listed):
        return
    # A seal is of the behaviours in force, and a retirement that changes them clears it:
    # an assessment found here was made on the mapping that still holds.
    await connection.execute(
        "UPDATE stories SET state = 'awaiting_approval' WHERE project_id = %s AND story_id = %s",
        (project_id, story_id),
    )
    manifest = await _story_review(connection, story, listed, assessment)
    # The story's account as it stands at this moment: what the person, or the policy,
    # decides on. Frozen with the gate; `relay costs --story` has it as it stands later
    # (S6-1.9).
    from relay.application.usage import story_account  # it imports this module's callers

    manifest["costs"] = {
        "as_of": "when this gate opened",
        **await story_account(connection, project_id, story["feature_id"], story_id),
    }
    basis = _story_basis(story, assessment, await story_basis(connection, project_id, story_id))
    # Story, then project, then feature, then the policy: the order a decision takes
    # them in, so that turning a policy off and approving under it are one after the
    # other, whichever is first (S6-1.7).
    # Taken only where there is a policy to decide under: a feature with none opens its
    # gate as it always did.
    policy = await autonomy.in_force(connection, project_id, story["feature_id"])
    if policy is not None:
        await _locked_project(connection, project_id)
        await _locked_feature(connection, project_id, story["feature_id"])
        policy = await autonomy.in_force(connection, project_id, story["feature_id"], lock=True)
    if policy is None:
        # A revision a limit ended hands its gates back, and the gate says which revision,
        # which limit, the count and what reached it: as the ledger does (S6-S2-1.7).
        last = await autonomy.latest(connection, project_id, story["feature_id"])
        if last is not None and last["state"] == "ended":
            manifest["autonomy"] = {
                "revision": last["revision"],
                "decides": False,
                "why_not": f"the policy ended: {last['ended_because']}",
                # With what it had consumed as it ended: a call admitted under it that
                # failed since is marked against it, and is not in this (S6-S2-2.6).
                "ended_by": await autonomy.how_it_ended(connection, last),
            }
    if policy is not None:
        approves, why_not = await autonomy.may_approve(connection, policy, assessment["verdict"])
        # What the policy stood at when the gate opened, and why it did not decide it,
        # if it did not: shown with the gate, whoever decides it.
        manifest["autonomy"] = {
            "revision": policy["revision"],
            "decides": approves,
            "why_not": why_not or None,
            "counted": await autonomy.counted(connection, policy),
        }
        if not approves:
            ended = await autonomy.latest(connection, project_id, story["feature_id"])
            if ended is not None and ended["state"] == "ended":
                manifest["autonomy"]["ended_by"] = await autonomy.how_it_ended(connection, ended)
        if approves:
            await _approve_under(connection, story, policy, basis, manifest)
            return
    await _open_gate(
        connection,
        project_id,
        story["feature_id"],
        kind="story",
        story_id=story_id,
        basis=basis,
        manifest=manifest,
    )


async def _approve_under(
    connection: Connection,
    story: Mapping[str, Any],
    policy: Mapping[str, Any],
    basis: dict[str, Any],
    manifest: dict[str, Any],
) -> None:
    """The story's gate, opened and decided in one transaction by the policy in force:
    kept and shown like any other, with the revision that decided it and its digest. It
    is never in the inbox, and nobody is told to look. The next story is released as it
    is after a person's approval."""
    project_id, feature_id, story_id = story["project_id"], story["feature_id"], story["story_id"]
    gate_id = await _open_gate(
        connection, project_id, feature_id, kind="story", story_id=story_id, basis=basis,
        manifest=manifest, for_a_person=False,
    )  # fmt: skip
    gate = await (
        await connection.execute("SELECT * FROM gates WHERE gate_id = %s", (gate_id,))
    ).fetchone()
    assert gate is not None
    await _close_gate(connection, gate, "decided", "approved")
    now = await autonomy.approved(connection, policy)
    await connection.execute(
        "UPDATE gates SET decided_under = %s, decided_by = %s, decided_at = clock_timestamp() "
        "WHERE gate_id = %s",
        (policy["policy_id"], autonomy.AUTONOMY, gate_id),
    )
    await _settle_story(connection, story, "approved")
    said = {
        "gate_id": str(gate_id),
        "kind": "story",
        "by": autonomy.AUTONOMY,
        "manifest_digest": gate["manifest_digest"],
        "policy_revision": policy["revision"],
        "policy_id": str(policy["policy_id"]),
        "stories_approved": now["stories_approved"],
        "of": policy["stories_limit"],
    }
    await append_event(
        connection, project_id, "autonomy.approved", subject_id=story_id, payload=said
    )
    await append_event(connection, project_id, "gate.approved", subject_id=story_id, payload=said)
    await autonomy.spent(connection, now, str(gate_id))
    await release_next(connection, project_id)
    await evaluate_completion(connection, project_id, feature_id)


async def _open_feature_in(
    connection: Connection, principal: Principal, project_id: str, feature_id: str, problem: str
) -> None:
    """Open a feature and owe its plan, in the caller's transaction."""
    await connection.execute(
        "INSERT INTO features (project_id, feature_id, problem) VALUES (%s, %s, %s)",
        (project_id, require_identifier("feature", feature_id), problem),
    )
    await append_event(
        connection,
        project_id,
        "feature.opened",
        subject_id=feature_id,
        payload={"problem": problem, "by": principal.identity},
    )
    await owe(
        connection,
        PLAN,
        Envelope(
            message_kind=MessageKind.COMMAND,
            event_type="roadmap.requested",
            project_id=project_id,
            sender=CONTROL_PLANE,
            recipient="analyst",
            idempotency_key=f"plan:{project_id}:{feature_id}",
            correlation_id=uuid.uuid7(),
            payload={"feature_id": feature_id},
        ),
        issued_on={"feature_id": feature_id},
        feature_id=feature_id,
    )


def standing_of(feature: Mapping[str, Any], transition: str | int | None) -> str:
    """How a feature stands, as one thing a decision can be held to: its state, whether
    it is closed, and how far it has come (`transition_in`). Paused and resumed since,
    or checked again and failed again, a feature may read as it did and is not as it
    was shown."""
    return f"{feature['state']}/{feature['closed_by'] or 'open'}/{transition or '-'}"


async def transition_in(connection: Connection, project_id: str, feature_id: str) -> str:
    """How far a feature has come: the place in the ledger of the last time it was
    paused, resumed or cancelled, and the last thing that was put to a person about it.
    A final check retried and failed again leaves the feature in the state it was in,
    with another gate: this is what tells the two apart."""
    return (await _progress(connection, project_id, feature_id))[0]


async def _progress(
    connection: Connection, project_id: str, feature_id: str
) -> tuple[str, list[str]]:
    """How far a feature has come, as this build says it, and as each earlier build that
    was pushed said it."""
    row = await (
        await connection.execute(
            "SELECT (SELECT max(sequence) FROM events WHERE project_id = %s AND subject_id = %s "
            "AND event_type IN ('feature.paused', 'feature.resumed', 'feature.cancelled')) "
            "AS closure, (SELECT gate_id FROM gates WHERE project_id = %s AND feature_id = %s "
            "ORDER BY opened_at DESC, gate_id DESC LIMIT 1) AS gate, "
            # Each time the feature became ready to be checked is a request of its own:
            # sent back to delivery by an answer and ready again, it is checking as it
            # was, with no new gate and no pause, under another request.
            "(SELECT request_id FROM completion_requests WHERE project_id = %s "
            "AND feature_id = %s ORDER BY created_at DESC, request_id DESC LIMIT 1) AS checking",
            (project_id, feature_id, project_id, feature_id, project_id, feature_id),
        )
    ).fetchone()
    assert row is not None
    closure, gate = row["closure"] or "-", row["gate"] or "-"
    paused_by = await closure_in(connection, project_id, feature_id)
    return (
        f"{closure}.{gate}.{row['checking'] or '-'}",
        # As pushed before: the pause alone; then the last pause, resume or
        # cancellation; then that and the last gate.
        [str(paused_by or "-"), str(closure), f"{closure}.{gate}"],
    )


async def standings_in(
    connection: Connection, project_id: str, feature_id: str, feature: Mapping[str, Any]
) -> tuple[str, tuple[str, ...]]:
    """How a feature stands, and the same in the words of each earlier build: an action
    prepared by one of those is held to the feature as that build described it, and is
    not stale merely because this build describes the same feature another way."""
    now, earlier = await _progress(connection, project_id, feature_id)
    return standing_of(feature, now), tuple(standing_of(feature, each) for each in earlier)


async def closure_in(connection: Connection, project_id: str, feature_id: str) -> int | None:
    """Which pause a paused feature is closed by: the place in the ledger of the event
    that paused it. None if it is not paused. Two pauses are two closures."""
    row = await (
        await connection.execute(
            "SELECT e.sequence FROM features f JOIN events e ON e.project_id = f.project_id "
            "AND e.subject_id = f.feature_id AND e.event_type = 'feature.paused' "
            "WHERE f.project_id = %s AND f.feature_id = %s AND f.closed_by = 'paused' "
            "ORDER BY e.sequence DESC LIMIT 1",
            (project_id, feature_id),
        )
    ).fetchone()
    return int(row["sequence"]) if row else None


async def close_feature(pool: Pool, project_id: str, action: HumanAction) -> Receipt:
    """Pause, resume or cancel the feature the action names: the transaction only. The
    entry point is `Features.close`, which also does what a resume leaves owed. The transaction holds
    the project's gate lock exclusively, so by the time it commits no transaction
    that authorises work is in flight, and every later one sees the closure."""
    require_human(action.principal)
    require_well_formed(
        action, ON_A_FEATURE_AS_SEEN if "as_seen" in action.payload else ON_A_FEATURE
    )
    feature_id = action.target
    # A feature's id is its project's own. The receipt is for this project's feature, so
    # the same request sent to another project is a different action, not a replay.
    action = replace(action, target=f"{project_id}/{feature_id}")
    async with pool.connection() as connection, connection.transaction():
        await lock_gate(connection, project_id, exclusive=True)
        await _locked_project(connection, project_id)
        feature = await _locked_feature(connection, project_id, feature_id)
        if (seen := answer_again(action, await _recorded(connection, action))) is not None:
            return seen
        closed_by = feature["closed_by"]
        if "as_seen" in action.payload:
            now = standing_of(feature, await transition_in(connection, project_id, feature_id))
            if now != action.payload["as_seen"]:
                # Decided on what a person was shown, which is no longer how it is:
                # paused, resumed, moved on or cancelled since.
                receipt = Receipt(
                    "stale",
                    "nothing changed: the feature is no longer as it was when this was shown",
                )
                await _record(connection, action, receipt)
                return receipt
        lifting = action.action == "lift"
        if lifting and closed_by == PAUSED:
            closure = await closure_in(connection, project_id, feature_id)
            if str(closure) != action.payload["closure"]:
                # Resumed and paused again since this was prepared or shown: that is
                # another pause, by someone who may have had another reason.
                receipt = Receipt(
                    "stale",
                    "nothing changed: the feature has been paused again since the pause this names",
                )
                await _record(connection, action, receipt)
                return receipt
        doing = "resume" if lifting else action.action
        pointless = (doing == "pause" and closed_by == PAUSED) or (
            doing == "resume" and closed_by != PAUSED
        )
        finished = feature["state"] == "completed"
        if closed_by == CANCELLED or finished or pointless:
            # Cancelled for good, or completed; or pausing what is paused; or resuming
            # what is not. A paused feature can still be cancelled.
            standing = "completed" if finished else closed_by or "open"
            receipt = Receipt("stale", f"nothing changed: the feature is {standing}")
            await _record(connection, action, receipt)
            return receipt
        if doing == "cancel":
            await _cancel(connection, project_id, feature_id)
            await retire_all_of_feature(connection, project_id, feature_id)
        if doing == "pause":
            await revoke_unstarted_grants(connection, project_id, feature_id)
        await connection.execute(
            "UPDATE features SET closed_by = %s, state = %s "
            "WHERE project_id = %s AND feature_id = %s",
            (
                {"pause": PAUSED, "cancel": CANCELLED, "resume": None}[doing],
                CANCELLED if doing == "cancel" else feature["state"],
                project_id,
                feature_id,
            ),
        )
        if doing == "cancel":
            await _end_replacements_that_lost_their_ground(connection, project_id)
            await end_completion_request(
                connection, project_id, feature_id, "abandoned", "the feature was cancelled"
            )
        outcome = {"pause": "paused", "cancel": "cancelled", "resume": "resumed"}[doing]
        await append_event(
            connection,
            project_id,
            f"feature.{outcome}",
            subject_id=feature_id,
            payload={
                "by": action.principal.identity,
                "request_id": action.request_id,
                "said": dict(action.payload),
            },
        )
        if doing == "resume":
            # Whatever became ready while the feature was closed is owed now, with
            # no event left to cause it.
            working = await (
                await connection.execute(
                    "SELECT story_id FROM stories WHERE project_id = %s AND feature_id = %s "
                    "AND state IN ('released', 'changes_requested') ORDER BY story_id",
                    (project_id, feature_id),
                )
            ).fetchall()
            for story in working:
                await evaluate_story_gate(connection, project_id, story["story_id"])
        await release_next(connection, project_id)
        receipt = Receipt("effective", outcome)
        await _record(connection, action, receipt)
        return receipt


async def reopen_roadmap_gate(connection: Connection, project_id: str, feature_id: str) -> None:
    """A roadmap still waiting for approval was reconfirmed after a decision: put it to
    the Product Owner again, exactly as it was proposed, with the decisions now in force."""
    _, proposed = await _revisions_of(connection, project_id, feature_id)
    if proposed is None:
        return  # approved already: the Product Owner has seen it and made the decision
    feature = await _locked_feature(connection, project_id, feature_id)
    await _open_roadmap_gate(
        connection,
        project_id,
        feature,
        proposed,
        await feature_basis(connection, project_id, feature_id),
    )


async def _open_roadmap_gate(
    connection: Connection,
    project_id: str,
    feature: Mapping[str, Any],
    revision: int,
    basis: int,
) -> uuid.UUID:
    opened = await _presented(connection, project_id, feature, revision, basis)
    # Whatever review work the exchange no longer asks for ends with it (slice 4 step 3).
    await exchanges.end_work_overtaken(connection, project_id, feature["feature_id"])
    return opened


async def _presented(
    connection: Connection,
    project_id: str,
    feature: Mapping[str, Any],
    revision: int,
    basis: int,
) -> uuid.UUID:
    """The one place a roadmap's gate opens, whoever asks: a first proposal, a revision,
    a correction, a reconfirmation. With a counterpart to review it, or anything carried
    on from an earlier review, the proposal goes to the exchange first (slice 4): the
    identity returned is then the round that is owed, until the gate opens."""
    material = await _roadmap_material(connection, project_id, feature, revision)
    row = await (
        await connection.execute(
            "SELECT submitted_for FROM roadmaps WHERE project_id = %s AND feature_id = %s "
            "AND revision = %s",
            (project_id, feature["feature_id"], revision),
        )
    ).fetchone()
    commission = row["submitted_for"] if row else None
    if commission is not None and await _awaiting_its_author(
        connection, project_id, feature["feature_id"], revision
    ):
        # S4-S2-2.3: a proposal whose basis moved is presented to nobody, counterpart or
        # person, until its author has reconfirmed it, which moves it onto the basis.
        under_review = await exchanges.exchange_of(
            connection, project_id, feature["feature_id"], commission
        )
        if under_review is not None:
            return uuid.UUID(str(under_review["exchange_id"]))
    held = await exchanges.present(
        connection, project_id, feature["feature_id"], revision, material, commission
    )
    if held is None:
        return await _open_gate(
            connection,
            project_id,
            feature["feature_id"],
            kind="roadmap",
            story_id=None,
            basis={"roadmap_revision": revision, "decisions": basis},
            manifest=material,
        )
    if "held" in held:
        return uuid.UUID(str(held["held"]))
    return await _gate_with_review(
        connection, project_id, feature, revision, basis, material, held["gate"]
    )


async def _gate_with_review(
    connection: Connection,
    project_id: str,
    feature: Mapping[str, Any],
    revision: int,
    basis: int,
    material: Mapping[str, Any],
    review: Mapping[str, Any],
) -> uuid.UUID:
    """The gate on a reviewed proposal: the material as it was reviewed, and beside it
    what the review was and how it ended."""
    gate_id = await _open_gate(
        connection,
        project_id,
        feature["feature_id"],
        kind="roadmap",
        story_id=None,
        basis={"roadmap_revision": revision, "decisions": basis},
        manifest={**material, "review": dict(review)},
    )
    await exchanges.gated(
        connection,
        uuid.UUID(str(review["exchange_id"])),
        gate_id,
        str(review["outcome"]),
        exchanges.digest_of(material),
    )
    return gate_id


async def _reviewed_material_moved(connection: Connection, gate: Mapping[str, Any]) -> bool:
    """Whether a reviewed roadmap's gate shows other material than would be shown now.
    A gate with no review is held to its basis alone, as it always was."""
    exchange = await exchanges.of_gate(connection, gate["gate_id"])
    if exchange is None or exchange["gate_material"] is None:
        return False
    feature = await _locked_feature(connection, gate["project_id"], gate["feature_id"])
    now = await _roadmap_material(
        connection, gate["project_id"], feature, gate["basis"]["roadmap_revision"]
    )
    return bool(exchanges.digest_of(now) != exchange["gate_material"])


async def _counterpart_replied(
    connection: Connection, round_id: uuid.UUID, reply: Mapping[str, Any]
) -> dict[str, Any]:
    """A counterpart's reply to a round, and what follows from it in this transaction:
    an Analyst's response owed, the next round, or the gate, as what it is."""
    located = await (
        await connection.execute(
            "SELECT e.project_id, e.feature_id, r.roadmap_revision FROM exchange_rounds r "
            "JOIN exchanges e USING (exchange_id) WHERE r.round_id = %s",
            (round_id,),
        )
    ).fetchone()
    if located is None:
        raise ActionRefused(f"there is no round {round_id}")
    project_id, feature_id = located["project_id"], located["feature_id"]
    await lock_gate(connection, project_id, exclusive=True)
    _, waiting = await _revisions_of(connection, project_id, feature_id)
    if waiting is None or await _awaiting_its_author(connection, project_id, feature_id, waiting):
        # S4-S2-3.2: no proposal is waiting (it was withdrawn, say), or the one waiting
        # is on a basis that has moved. Either way what the reply says is kept, and it
        # disposes of nothing: what was open is carried to whatever comes next.
        # S4-S2-2.2: written about material on a basis that has moved since. What it
        # says is kept, of what it reviewed, and none of it disposes of anything: not a
        # finding, not a request. The round is spent.
        await exchanges.keep_as_evidence(connection, round_id, reply)
        return {
            "applied": False,
            "next": "nothing yet: the proposal waits for its author to reconfirm it",
        }
    done = await exchanges.record_reply(connection, round_id, reply)
    if not done.get("applied") or done["next"] == "analyst":
        return done
    _, proposed = await _revisions_of(connection, project_id, feature_id)
    if proposed is None:
        return {**done, "next": "nothing: the proposal is no longer waiting"}
    feature = await _locked_feature(connection, project_id, feature_id)
    basis = await feature_basis(connection, project_id, feature_id)
    material = await _roadmap_material(connection, project_id, feature, proposed)
    exchange = await (
        await connection.execute(
            "SELECT e.* FROM exchanges e JOIN exchange_rounds r USING (exchange_id) "
            "WHERE r.round_id = %s FOR UPDATE OF e",
            (round_id,),
        )
    ).fetchone()
    assert exchange is not None
    if done["next"] == "compare" and exchanges.digest_of(material) == done["accepted"]:
        review = await exchanges._review(connection, exchange, done["accepted"], agreed=True)
        gate_id = await _gate_with_review(
            connection, project_id, feature, proposed, basis, material, review
        )
        return {**done, "gate": gate_id, "outcome": "agreed"}
    # Accepted other material than would be shown now, or no round left: the next
    # round of the material as it is, if there is one; otherwise the gate, not agreed.
    held = await exchanges._next(connection, dict(exchange), proposed, material)
    if "held" in held:
        return {**done, "held": held["held"]}
    gate_id = await _gate_with_review(
        connection, project_id, feature, proposed, basis, material, held["gate"]
    )
    return {**done, "gate": gate_id, "outcome": held["gate"]["outcome"]}


async def _analyst_responded(
    connection: Connection, round_id: uuid.UUID, response: Mapping[str, Any], *, restate: bool
) -> dict[str, Any]:
    """The Analyst's response. With `restate`, the proposal is put to the counterpart
    again as it now stands; otherwise a revised proposal follows, and is the next round."""
    located = await (
        await connection.execute(
            "SELECT e.project_id, e.feature_id FROM exchange_rounds r JOIN exchanges e "
            "USING (exchange_id) WHERE r.round_id = %s",
            (round_id,),
        )
    ).fetchone()
    if located is None:
        raise ActionRefused(f"there is no round {round_id}")
    await lock_gate(connection, located["project_id"], exclusive=True)
    await exchanges.record_response(connection, round_id, response, restate=restate)
    if restate:
        await reopen_roadmap_gate(connection, located["project_id"], located["feature_id"])
    return {"responded": round_id}


async def _counterpart_unavailable(
    connection: Connection, round_id: uuid.UUID, because: str = "counterpart"
) -> dict[str, Any]:
    """The counterpart could not be had for the work owed in this round (S4-1.1): waiting
    under `required`; the gate, as not agreed or not reviewed, under `best_effort`."""
    exchange = await (
        await connection.execute(
            "SELECT e.* FROM exchanges e JOIN exchange_rounds r USING (exchange_id) "
            "WHERE r.round_id = %s",
            (round_id,),
        )
    ).fetchone()
    if exchange is None:
        raise ActionRefused(f"there is no round {round_id}")
    await lock_gate(connection, exchange["project_id"], exclusive=True)
    done = await exchanges.unavailable(connection, round_id, because)
    if done["next"] != "gate":
        return done
    return await _gate_without_more_review(connection, dict(exchange))


async def _gate_without_more_review(
    connection: Connection, exchange: dict[str, Any], *, waived: bool = False
) -> dict[str, Any]:
    """The gate of a review that goes no further: as not agreed, or as not reviewed,
    with whatever was said in it beside the material. `waived`: because the Product
    Owner went on without the counterpart a required review was waiting for."""
    _, proposed = await _revisions_of(connection, exchange["project_id"], exchange["feature_id"])
    if proposed is None:
        return {"next": "nothing: the proposal is no longer waiting"}
    if await _awaiting_its_author(
        connection, exchange["project_id"], exchange["feature_id"], proposed
    ):
        return {"next": "nothing yet: the proposal waits for its author to reconfirm it"}
    feature = await _locked_feature(connection, exchange["project_id"], exchange["feature_id"])
    basis = await feature_basis(connection, exchange["project_id"], exchange["feature_id"])
    material = await _roadmap_material(connection, exchange["project_id"], feature, proposed)
    review = await exchanges._review(
        connection, exchange, exchanges.digest_of(material), material=material
    )
    if waived:
        review = {**review, "waived_by_the_product_owner": True}
    gate_id = await _gate_with_review(
        connection, exchange["project_id"], feature, proposed, basis, material, review
    )
    return {"next": "gate", "gate": gate_id, "outcome": review["outcome"]}


async def _require_commission(
    connection: Connection, project_id: str, feature_id: str, work: uuid.UUID
) -> None:
    """The work a proposal is published for is this feature's own roadmap work, or the
    response owed in this feature's review; nothing else (S4-S2-1.5)."""
    row = await (
        await connection.execute(
            "SELECT 1 FROM assignments a WHERE a.assignment_id = %s AND a.project_id = %s "
            # Not spent: no proposal it was published for has been approved or sent back.
            # Sent back, what was open is the successor work's to answer (S4-S2-2.1).
            "AND NOT EXISTS (SELECT 1 FROM roadmaps r WHERE r.submitted_for = a.assignment_id "
            # Approved and later superseded by another roadmap is still spent (S4-S2-3.4).
            "AND r.state IN ('approved', 'sent_back', 'superseded')) "
            "AND a.feature_id = %s AND (a.kind = ANY(%s) OR EXISTS (SELECT 1 FROM "
            "exchange_rounds r JOIN exchanges e USING (exchange_id) WHERE r.response_by = "
            "a.assignment_id AND e.project_id = a.project_id AND e.feature_id = a.feature_id))",
            (work, project_id, feature_id, [PLAN, REVISE, CORRECT]),
        )
    ).fetchone()
    if row is None:
        raise ActionRefused(
            f"{work} is not work of {feature_id} that a roadmap is published for now: its own "
            "plan, revision or correction, or the response owed in its review, and not work "
            "whose proposal was already approved or sent back"
        )


async def _awaiting_its_author(
    connection: Connection, project_id: str, feature_id: str, revision: int
) -> bool:
    """A proposal written on a decision basis that has moved since, and not reconfirmed:
    it is presented to nobody on the new basis until its author says it stands, or
    replaces it (S4-S2-1.2)."""
    row = await (
        await connection.execute(
            "SELECT current_on FROM roadmaps WHERE project_id = %s AND feature_id = %s "
            "AND revision = %s",
            (project_id, feature_id, revision),
        )
    ).fetchone()
    return row is not None and row["current_on"] != await feature_basis(
        connection, project_id, feature_id
    )


async def _roadmap_material(
    connection: Connection, project_id: str, feature: Mapping[str, Any], revision: int
) -> dict[str, Any]:
    """What a person is shown of a stored proposal at its gate, and a counterpart in its
    review: the resulting stories in order, what changes against the roadmap in force,
    and every decision in force, a model's assumptions among them."""
    feature_id = feature["feature_id"]
    entries = await _entries(connection, project_id, feature_id, revision)
    live = {
        row["story_id"]: row
        for row in await (
            await connection.execute(
                "SELECT story_id, title, outcome, criteria, corrects FROM stories "
                "WHERE project_id = %s AND story_id = ANY(%s)",
                (project_id, [entry["story_id"] for entry in entries]),
            )
        ).fetchall()
    }

    def text(source: Mapping[str, Any]) -> dict[str, Any]:
        return {key: source[key] for key in ("title", "outcome", "criteria")}

    stories = []
    for entry in entries:
        if entry["kind"] == "dropped":
            continue
        shown = {"story_id": entry["story_id"]} | text(
            live[entry["story_id"]] if entry["kind"] == "kept" else entry
        )
        # A correction keeps saying what it corrects, in every later revision.
        # A new story corrects what its proposal says, and nothing else: a story of the
        # same name may meanwhile have been created by another feature.
        corrects = (
            entry["corrects"]
            if entry["kind"] == "new"
            else live.get(entry["story_id"], {}).get("corrects")
        )
        if corrects is not None:
            shown["corrects"] = corrects
        stories.append(shown)
    effective, _ = await _revisions_of(connection, project_id, feature_id)
    was_at = {
        member.story_id: place
        for place, member in enumerate(
            await _members(connection, project_id, feature_id, effective), start=1
        )
    }
    manifest = {
        "feature_id": feature_id,
        "problem": feature["problem"],
        "roadmap_revision": revision,
        "revises": effective,
        "decisions": as_shown(await decisions_in_force(connection, project_id, feature_id)),
        "stories": stories,
        "changes": {
            "kept": [e["story_id"] for e in entries if e["kind"] == "kept"],
            "reworded": [
                {"story_id": e["story_id"], "from": text(live[e["story_id"]]), "to": text(e)}
                for e in entries
                if e["kind"] == "reworded"
            ],
            "dropped": [e["story_id"] for e in entries if e["kind"] == "dropped"],
            "added": [e["story_id"] for e in entries if e["kind"] == "new"],
            # A reorder changes nothing else, and would otherwise show as nothing at all.
            "moved": [
                {"story_id": e["story_id"], "from": was_at[e["story_id"]], "to": e["position"]}
                for e in entries
                if e["kind"] in ("kept", "reworded") and was_at[e["story_id"]] != e["position"]
            ],
        },
    }
    return manifest


async def _revisions_of(
    connection: Connection, project_id: str, feature_id: str
) -> tuple[int | None, int | None]:
    """The revision in force and the proposal waiting, either of which may be absent."""
    rows = await (
        await connection.execute(
            "SELECT revision, state FROM roadmaps WHERE project_id = %s AND feature_id = %s "
            "AND state IN ('approved', 'proposed')",
            (project_id, feature_id),
        )
    ).fetchall()
    by_state = {row["state"]: row["revision"] for row in rows}
    return by_state.get("approved"), by_state.get("proposed")


async def _entries(
    connection: Connection, project_id: str, feature_id: str, revision: int
) -> list[dict[str, Any]]:
    return await (
        await connection.execute(
            "SELECT * FROM roadmap_entries WHERE project_id = %s AND feature_id = %s "
            "AND revision = %s ORDER BY position NULLS LAST, story_id",
            (project_id, feature_id, revision),
        )
    ).fetchall()


async def _members(
    connection: Connection, project_id: str, feature_id: str, revision: int | None
) -> list[Member]:
    """The stories of a revision in its order, as they stand now."""
    if revision is None:
        return []
    rows = await (
        await connection.execute(
            "SELECT s.story_id, s.state, s.corrects FROM roadmap_entries e "
            "JOIN stories s ON s.project_id = e.project_id AND s.story_id = e.story_id "
            "WHERE e.project_id = %s AND e.feature_id = %s AND e.revision = %s "
            "AND e.kind <> 'dropped' ORDER BY e.position",
            (project_id, feature_id, revision),
        )
    ).fetchall()
    return [Member(row["story_id"], StoryState(row["state"]), row["corrects"]) for row in rows]


def _as_entry(proposed: Proposed) -> Entry:
    if isinstance(proposed, StoryDraft):
        return Entry(proposed.story_id, "new", proposed.corrects)
    kind = {Kept: "kept", Reworded: "reworded", Dropped: "dropped"}[type(proposed)]
    return Entry(proposed.story_id, kind)


def _as_row(proposed: Proposed, position: int) -> dict[str, Any]:
    row: dict[str, Any] = {
        "story_id": proposed.story_id,
        "kind": _as_entry(proposed).kind,
        "position": None if isinstance(proposed, Dropped) else position,
        "title": None,
        "outcome": None,
        "criteria": None,
        "corrects": None,
        "story_revision": None,
        "story_basis": None,
    }
    if isinstance(proposed, StoryDraft | Reworded):
        row |= {
            "title": proposed.title,
            "outcome": proposed.outcome,
            "criteria": dict(proposed.criteria),
        }
    if isinstance(proposed, StoryDraft):
        row["corrects"] = proposed.corrects
    if isinstance(proposed, Reworded | Dropped):
        row |= {"story_revision": proposed.story_revision, "story_basis": proposed.story_basis}
    return row


async def _why_an_edit_is_out_of_date(
    connection: Connection, project_id: str, entries: Sequence[Mapping[str, Any]]
) -> str:
    """An edit is of one story at one revision under one set of decisions. Why any of
    these is no longer that, or an empty string."""
    for entry in entries:
        if entry["kind"] not in ("reworded", "dropped"):
            continue
        story = await (
            await connection.execute(
                "SELECT revision, story_basis(project_id, story_id) AS basis, "
                "standing(project_id, feature_id, story_id) AS standing FROM stories "
                "WHERE project_id = %s AND story_id = %s FOR UPDATE",
                (project_id, entry["story_id"]),
            )
        ).fetchone()
        assert story is not None
        if (story["revision"], story["basis"]) != (entry["story_revision"], entry["story_basis"]):
            return (
                f"{entry['story_id']} has moved on: this change was written against revision "
                f"{entry['story_revision']} on decision basis {entry['story_basis']}"
            )
        if story["standing"] is not None:
            return f"{entry['story_id']} cannot be changed while the feature is {story['standing']}"
    return ""


async def _require_unused(connection: Connection, project_id: str, story_ids: list[str]) -> None:
    if why := await _why_a_name_is_taken(connection, project_id, story_ids):
        raise ActionRefused(why)


async def _why_a_name_is_taken(
    connection: Connection, project_id: str, story_ids: list[str]
) -> str:
    taken = await (
        await connection.execute(
            "SELECT story_id FROM stories WHERE project_id = %s AND story_id = ANY(%s) "
            "ORDER BY story_id LIMIT 1",
            (project_id, story_ids),
        )
    ).fetchone()
    if taken is None:
        return ""
    return f"{taken['story_id']} is already the name of a story of this project"


async def _end_proposal(
    connection: Connection, project_id: str, feature_id: str, revision: int, state: str
) -> None:
    """A proposal that will not be approved: sent back at its gate, or replaced. Whatever
    gate is open on it closes with it."""
    await connection.execute(
        "UPDATE roadmaps SET state = %s WHERE project_id = %s AND feature_id = %s "
        "AND revision = %s",
        (state, project_id, feature_id, revision),
    )
    gates = await (
        await connection.execute(
            "SELECT * FROM gates WHERE project_id = %s AND feature_id = %s AND kind = 'roadmap' "
            "AND state = 'open' FOR UPDATE",
            (project_id, feature_id),
        )
    ).fetchall()
    for gate in gates:
        await _close_gate(connection, gate, "superseded", "superseded")
    await retire_what_a_roadmap_answers(connection, project_id, feature_id, revisions=[revision])


async def why_a_proposal_cannot_stand(
    connection: Connection, project_id: str, feature_id: str, revision: int
) -> str:
    """Why a waiting proposal cannot simply be reconfirmed after a decision, or an empty
    string: one of its edits was written about a story on a basis that has since moved."""
    return await _why_an_edit_is_out_of_date(
        connection, project_id, await _entries(connection, project_id, feature_id, revision)
    )


async def revisions_of_roadmap(
    connection: Connection, project_id: str, feature_id: str
) -> tuple[int | None, int | None]:
    return await _revisions_of(connection, project_id, feature_id)


async def release_next(connection: Connection, project_id: str) -> None:
    """Start the story that may start now, if there is one, and owe whatever the
    stories being worked on need next and are not owed already."""
    await _release_next(connection, project_id)
    await owe_what_is_needed(connection, project_id)


async def _release_next(connection: Connection, project_id: str) -> None:
    """Start the one story of this project that may start now, if there is one. Run in
    the transaction of every event that can free the project's place or add a story to
    choose from, so a feature that had to wait is looked at again without a restart."""
    await _locked_project(connection, project_id)
    # The place is counted across every feature of the project, a paused one included,
    # before any feature is left out of the choice.
    holding = await (
        await connection.execute(
            "SELECT 1 FROM stories WHERE project_id = %s AND state = ANY(%s) LIMIT 1",
            (project_id, [state.value for state in HOLDING_THE_SLOT]),
        )
    ).fetchone()
    rows = await (
        await connection.execute(
            "SELECT s.feature_id, s.story_id, s.state, s.corrects, "
            "(standing(s.project_id, s.feature_id, s.story_id) IS NOT NULL "
            "OR r.current_on <> feature_basis(s.project_id, s.feature_id) "
            "OR not_current(s.project_id, s.story_id, NULL) IS NOT NULL) AS stopped "
            "FROM roadmaps r JOIN roadmap_entries e USING (project_id, feature_id, revision) "
            "JOIN stories s ON s.project_id = e.project_id AND s.story_id = e.story_id "
            "JOIN features f ON f.project_id = r.project_id AND f.feature_id = r.feature_id "
            "WHERE r.project_id = %s AND r.state = 'approved' AND e.kind <> 'dropped' "
            "AND f.state NOT IN ('completed', 'cancelled') "
            "ORDER BY f.opened, e.position",
            (project_id,),
        )
    ).fetchall()
    features: dict[str, list[Candidate]] = {}
    for row in rows:
        features.setdefault(row["feature_id"], []).append(
            Candidate(
                row["feature_id"],
                row["story_id"],
                StoryState(row["state"]),
                row["stopped"],
                row["corrects"],
            )
        )
    chosen = next_story_to_release(list(features.values()), slot_taken=holding is not None)
    if chosen is None:
        return
    await connection.execute(
        "UPDATE stories SET state = 'released' WHERE project_id = %s AND story_id = %s",
        (project_id, chosen.story_id),
    )
    await connection.execute(
        "UPDATE features SET state = 'delivering' WHERE project_id = %s AND feature_id = %s",
        (project_id, chosen.feature_id),
    )
    await append_event(connection, project_id, "story.released", subject_id=chosen.story_id)


async def _cancel(connection: Connection, project_id: str, feature_id: str) -> None:
    """Free the project's place and withdraw everything still waiting for a person."""
    # Nothing of a review is owed for a cancelled feature, and nothing a counterpart
    # says afterwards opens a gate (S4-S2-1.1).
    await exchanges.retire(connection, project_id, feature_id)
    await exchanges.end_work_overtaken(connection, project_id, feature_id)
    # Nothing of it is left to resume: what its budgets were asking a person is withdrawn.
    await budgets.retire_for_cancelled(connection, project_id, feature_id)
    # And its policy: there is nothing left for it to approve, and nothing a late result
    # of the feature's says is said of a policy still in force (S6-S3-1.1).
    await autonomy.retire_for_cancelled(connection, project_id, feature_id)
    await connection.execute(
        "UPDATE stories SET state = 'cancelled' WHERE project_id = %s AND feature_id = %s "
        "AND state NOT IN ('approved', 'rejected', 'withdrawn')",
        (project_id, feature_id),
    )
    open_gates = await (
        await connection.execute(
            "SELECT * FROM gates WHERE project_id = %s AND feature_id = %s AND state = 'open' "
            "FOR UPDATE",
            (project_id, feature_id),
        )
    ).fetchall()
    for gate in open_gates:
        await _close_gate(connection, gate, "superseded", "superseded")
    # Nobody is left to answer for: the questions go, with their place in the inbox.
    await connection.execute(
        "UPDATE inbox_items SET state = 'closed' WHERE state = 'open' AND question_id IN "
        "(SELECT question_id FROM questions WHERE project_id = %s AND feature_id = %s "
        "AND state = 'open')",
        (project_id, feature_id),
    )
    await connection.execute(
        "UPDATE questions SET state = 'withdrawn' WHERE project_id = %s AND feature_id = %s "
        "AND state = 'open'",
        (project_id, feature_id),
    )
    # Checks a pause was holding, or that were waiting to be run again, never will be
    # now. A request that asks about them is told so, not that they are still waiting.
    await connection.execute(
        "UPDATE check_batches k SET state = 'abandoned', "
        "reason = 'the feature was cancelled before these checks could be run again' "
        "WHERE k.project_id = %s AND (k.state = 'held' OR (k.state = 'interrupted' AND EXISTS "
        "(SELECT 1 FROM assignments a WHERE a.kind = 'integrate' AND a.state = 'wanted' "
        "AND a.issued_on->>'batch_id' = k.batch_id::text))) AND k.behaviour_id IN "
        "(SELECT b.behaviour_id FROM behaviours b JOIN stories s USING (project_id, story_id) "
        "WHERE b.project_id = %s AND s.feature_id = %s)",
        (project_id, project_id, feature_id),
    )


async def _require_all_startable(
    connection: Connection, project_id: str, story_id: str, listed: Sequence[Mapping[str, Any]]
) -> None:
    """A seal and an assessment vouch for the story and for every behaviour in its list.
    Refused once, with every reason: the closure, the story, each stale contract."""
    stopped = await closure_of_story(connection, project_id, story_id)
    if stopped == CANCELLED:
        require_open(stopped)
    reasons = [f"the feature is {stopped}"] if stopped else []
    for behaviour in listed or [{"behaviour_id": None}]:
        row = await (
            await connection.execute(
                "SELECT not_current(%s, %s, %s) AS why",
                (project_id, story_id, behaviour["behaviour_id"]),
            )
        ).fetchone()
        assert row is not None
        for why in (row["why"] or "").split("; and "):
            if why and why not in reasons:
                reasons.append(why)
    if reasons:
        raise ActionRefused(
            "; and ".join(reasons) + ": nothing is vouched for until each is cleared"
        )


def _require_role(principal: Principal, role: str) -> None:
    if principal.kind is not PrincipalKind.WORKER or principal.role != role:
        raise ActionRefused(f"this is for the {role} to do")


def _require_at_work(story: Mapping[str, Any]) -> None:
    if not permits_behaviour_work(StoryState(story["state"])):
        raise ActionRefused(
            f"{story['story_id']} is {story['state'].replace('_', ' ')}, not being worked on"
        )


def _require_revisions(
    story: Mapping[str, Any], story_revision: int, list_revision: int, current_list: int
) -> None:
    if (story_revision, list_revision) != (story["revision"], current_list):
        raise ActionRefused(
            f"{story['story_id']} has moved on: this was about story revision "
            f"{story_revision}, list {list_revision}"
        )


def _is_unsealed(story: Mapping[str, Any]) -> bool:
    return story["seal_id"] is None or story["sealed_revision"] != story["list_revision"]


def _story_basis(
    story: Mapping[str, Any], assessment: Mapping[str, Any], decisions: int
) -> dict[str, Any]:
    return {
        "story_revision": story["revision"],
        "list_revision": story["sealed_revision"],
        "assessment_id": str(assessment["assessment_id"]),
        # A decision of the Product Owner's over the story makes the gate stale.
        "decisions": decisions,
    }


async def _basis_now(
    connection: Connection, gate: Mapping[str, Any], story: Mapping[str, Any] | None
) -> dict[str, Any] | None:
    """What a gate of this kind would be opened on if it were opened now."""
    if story is None:
        roadmap = await (
            await connection.execute(
                "SELECT revision FROM roadmaps WHERE project_id = %s AND feature_id = %s "
                "AND state = 'proposed' ORDER BY revision DESC LIMIT 1",
                (gate["project_id"], gate["feature_id"]),
            )
        ).fetchone()
        if roadmap is None:
            return None
        return {
            "roadmap_revision": roadmap["revision"],
            "decisions": await feature_basis(connection, gate["project_id"], gate["feature_id"]),
        }
    assessment = await _assessment(connection, story)
    if assessment is None or _is_unsealed(story):
        return None
    return _story_basis(
        story, assessment, await story_basis(connection, story["project_id"], story["story_id"])
    )


async def _owe_roadmap_work_again(
    connection: Connection, project_id: str, feature_id: str, reason: str | None
) -> None:
    """A proposal has been decided, or has ended some other way. Work of the Analyst's
    that it answered and that is still owed is owed again, as a successor that says
    why: its call was made and applied, and nothing more would come of that occasion.
    Work that waited while the proposal did is announced again."""
    owed = await (
        await connection.execute(
            # Read from what the proposal's own transaction wrote. Whether the call that
            # made it has been marked applied yet is another transaction's business.
            "SELECT a.assignment_id, EXISTS (SELECT 1 FROM roadmaps r WHERE "
            "r.submitted_for = a.assignment_id) AS answered "
            "FROM assignments a WHERE a.project_id = %s AND a.feature_id = %s "
            "AND a.kind = ANY(%s) AND a.state IN ('wanted', 'granted') "
            "ORDER BY a.assignment_id FOR UPDATE",
            (project_id, feature_id, list(ROADMAP_WORK)),
        )
    ).fetchall()
    for each in owed:
        if each["answered"] and reason is not None:
            await owe_again(connection, each["assignment_id"], state="done", reason=reason)
    await connection.execute(
        "UPDATE outbox SET published_at = NULL WHERE message_id IN "
        "(SELECT command_message_id FROM assignments WHERE project_id = %s AND feature_id = %s "
        "AND kind = ANY(%s) AND state = 'wanted' AND parked IS NULL)",
        (project_id, feature_id, list(ROADMAP_WORK)),
    )


async def _settle_roadmap(
    connection: Connection, gate: Mapping[str, Any], outcome: str, reason: str = ""
) -> str:
    """Apply the person's decision on a proposal. Sent back, it ends. Approved, it
    replaces the roadmap in force, all at once: but only if it is still a valid change
    to what is there now, and each of its edits is still of the story it was written
    against. Returns why not, having changed nothing, if it is not; otherwise an
    empty string."""
    project_id, feature_id = gate["project_id"], gate["feature_id"]
    revision: int = gate["basis"]["roadmap_revision"]
    if outcome != "approved":
        await connection.execute(
            "UPDATE roadmaps SET state = 'sent_back' WHERE project_id = %s AND feature_id = %s "
            "AND revision = %s",
            (project_id, feature_id, revision),
        )
        # Nothing is owed for it to be reconfirmed: a proposal waiting for that has no
        # open gate to be sent back at. What it was the answer to is owed again.
        await _owe_roadmap_work_again(
            connection, project_id, feature_id, f"your proposal was sent back: {reason}"
        )
        return ""
    effective, _ = await _revisions_of(connection, project_id, feature_id)
    entries = await _entries(connection, project_id, feature_id, revision)
    why = (
        why_not_a_revision(
            await _members(connection, project_id, feature_id, effective),
            [Entry(entry["story_id"], entry["kind"], entry["corrects"]) for entry in entries],
        )
        or await _why_an_edit_is_out_of_date(connection, project_id, entries)
        # Another feature may have been given one of these names since publication.
        or await _why_a_name_is_taken(
            connection, project_id, [e["story_id"] for e in entries if e["kind"] == "new"]
        )
    )
    if why:
        return why
    if effective is not None:
        await connection.execute(
            "UPDATE roadmaps SET state = 'superseded' WHERE project_id = %s "
            "AND feature_id = %s AND revision = %s",
            (project_id, feature_id, effective),
        )
    await connection.execute(
        "UPDATE roadmaps SET state = 'approved' WHERE project_id = %s AND feature_id = %s "
        "AND revision = %s",
        (project_id, feature_id, revision),
    )
    basis = await feature_basis(connection, project_id, feature_id)
    for entry in entries:
        if entry["kind"] == "new":
            await connection.execute(
                "INSERT INTO stories (project_id, story_id, feature_id, roadmap_revision, "
                "position, title, outcome, criteria, current_on, corrects) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    project_id,
                    entry["story_id"],
                    feature_id,
                    revision,
                    entry["position"],
                    entry["title"],
                    entry["outcome"],
                    Jsonb(entry["criteria"]),
                    basis,
                    entry["corrects"],
                ),
            )
        elif entry["kind"] == "reworded":
            await connection.execute(
                "UPDATE stories SET title = %s, outcome = %s, criteria = %s, "
                "revision = revision + 1, current_on = story_basis(project_id, story_id) "
                "WHERE project_id = %s AND story_id = %s",
                (
                    entry["title"],
                    entry["outcome"],
                    Jsonb(entry["criteria"]),
                    project_id,
                    entry["story_id"],
                ),
            )
        elif entry["kind"] == "dropped":
            await connection.execute(
                "UPDATE stories SET state = 'withdrawn' WHERE project_id = %s AND story_id = %s",
                (project_id, entry["story_id"]),
            )
            await retire_all_of_story(connection, project_id, entry["story_id"])
    await retire_what_a_roadmap_answers(
        connection,
        project_id,
        feature_id,
        revisions=[revision, *([effective] if effective is not None else [])],
        stories=[e["story_id"] for e in entries if e["kind"] in ("reworded", "dropped")],
    )
    await roadmap_changed(connection, project_id, feature_id)
    # The Analyst owed a correction for each rejection this revision now answers.
    await connection.execute(
        "UPDATE assignments SET state = 'done', grant_id = NULL, granted_to = NULL "
        "WHERE project_id = %s AND feature_id = %s AND kind = 'correct' "
        "AND state IN ('wanted', 'granted') AND issued_on->>'story_id' = ANY(%s)",
        (project_id, feature_id, [e["corrects"] for e in entries if e["corrects"] is not None]),
    )
    # The feature has a roadmap in force: the plan that was owed for it has been made.
    await connection.execute(
        "UPDATE assignments SET state = 'done' WHERE project_id = %s AND feature_id = %s "
        "AND kind = 'plan' AND state IN ('wanted', 'granted')",
        (project_id, feature_id),
    )
    # A correction this revision did not make is still owed, and waited for this.
    await _owe_roadmap_work_again(connection, project_id, feature_id, None)
    return ""


async def _settle_story(connection: Connection, story: Mapping[str, Any], outcome: str) -> None:
    if outcome == "approved":
        await connection.execute(
            "UPDATE stories SET state = 'approved' WHERE project_id = %s AND story_id = %s",
            (story["project_id"], story["story_id"]),
        )
        return
    if outcome == "rejected":
        await _reject(connection, story)
        return
    # A new revision of the same story: what was integrated and what was reviewed stay.
    await connection.execute(
        # The seal belonged to the revision that was reviewed; the new one has none.
        "UPDATE stories SET state = 'changes_requested', revision = revision + 1, "
        "sealed_revision = NULL "
        "WHERE project_id = %s AND story_id = %s",
        (story["project_id"], story["story_id"]),
    )


async def _end_replacements_that_lost_their_ground(connection: Connection, project_id: str) -> None:
    """A story or feature has just ended. A proposal that one of its behaviours replace
    something ends with it, here, with its gate and its place in the inbox, and says
    why: it is not left for a person to decide or for its author to withdraw."""
    from relay.application import supersessions  # it imports this module

    await supersessions.void_what_no_longer_stands(connection, project_id)


async def _reject(connection: Connection, story: Mapping[str, Any]) -> None:
    """Set a story aside for good. What it put on trunk stays there, and stays something
    every later candidate must still satisfy. For its own unfinished work this is what
    cancelling a feature is: nothing of it starts, what is on its way is kept as
    evidence and moves nothing, and a push already authorised runs to its end. The
    Analyst is owed a correction."""
    project_id, story_id = story["project_id"], story["story_id"]
    await connection.execute(
        "UPDATE stories SET state = 'rejected', seal_id = NULL, sealed_revision = NULL "
        "WHERE project_id = %s AND story_id = %s",
        (project_id, story_id),
    )
    await connection.execute(
        "UPDATE inbox_items SET state = 'closed' WHERE state = 'open' AND question_id IN "
        "(SELECT question_id FROM questions WHERE project_id = %s AND scope_story = %s "
        "AND state = 'open')",
        (project_id, story_id),
    )
    await connection.execute(
        "UPDATE questions SET state = 'withdrawn' WHERE project_id = %s AND scope_story = %s "
        "AND state = 'open'",
        (project_id, story_id),
    )
    await connection.execute(
        "UPDATE check_batches k SET state = 'abandoned', "
        "reason = 'the story was rejected before these checks could be run again' "
        "WHERE k.project_id = %s AND (k.state = 'held' OR (k.state = 'interrupted' AND EXISTS "
        "(SELECT 1 FROM assignments a WHERE a.kind = 'integrate' AND a.state = 'wanted' "
        "AND a.issued_on->>'batch_id' = k.batch_id::text))) AND k.behaviour_id IN "
        "(SELECT behaviour_id FROM behaviours WHERE project_id = %s AND story_id = %s)",
        (project_id, project_id, story_id),
    )
    # After the checks above were found by the assignments that wanted them.
    await retire_all_of_story(connection, project_id, story_id)
    await _end_replacements_that_lost_their_ground(connection, project_id)
    await owe(
        connection,
        CORRECT,
        Envelope(
            message_kind=MessageKind.COMMAND,
            event_type="correction.requested",
            project_id=project_id,
            sender=CONTROL_PLANE,
            recipient="analyst",
            idempotency_key=f"correct:{project_id}:{story_id}",
            correlation_id=uuid.uuid7(),
            payload={"story_id": story_id, "feature_id": story["feature_id"]},
        ),
        issued_on={"story_id": story_id},
        feature_id=story["feature_id"],
    )


async def _open_gate(
    connection: Connection,
    project_id: str,
    feature_id: str,
    *,
    kind: str,
    story_id: str | None,
    basis: dict[str, Any],
    manifest: dict[str, Any],
    for_a_person: bool = True,
) -> uuid.UUID:
    """The gate, its place in the inbox and the notice that it is there, together. The
    notice only says "look": the inbox is the table, and survives the notice being lost.
    A gate a policy decides as it opens is in no inbox, and nobody is told to look."""
    gate_id = uuid.uuid7()
    digest = _digest(manifest)
    await connection.execute(
        "INSERT INTO gates (gate_id, project_id, feature_id, kind, story_id, basis, manifest, "
        "manifest_digest) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
        (gate_id, project_id, feature_id, kind, story_id, Jsonb(basis), Jsonb(manifest), digest),
    )
    if for_a_person:
        await connection.execute(
            "INSERT INTO inbox_items (item_id, project_id, kind, gate_id) "
            "VALUES (%s, %s, 'gate', %s)",
            (uuid.uuid7(), project_id, gate_id),
        )
    opened = await append_event(
        connection,
        project_id,
        f"{kind}.gate_opened",
        subject_id=story_id or feature_id,
        payload={"gate_id": str(gate_id), "manifest_digest": digest, "basis": basis},
    )
    if not for_a_person:
        return gate_id
    await enqueue(
        connection,
        f"relay:{project_id}:inbox:product-owner",
        Envelope(
            message_kind=MessageKind.EVENT,
            event_type="approval.requested",
            project_id=project_id,
            story_id=story_id,
            sender=CONTROL_PLANE,
            recipient="product-owner",
            idempotency_key=f"gate:{gate_id}",
            correlation_id=uuid.uuid7(),
            causation_id=opened.event_id,
            payload={"gate_id": str(gate_id), "kind": kind},
        ),
    )
    return gate_id


async def _close_gate(
    connection: Connection, gate: Mapping[str, Any], state: str, outcome: str
) -> None:
    await connection.execute(
        "UPDATE gates SET state = %s, outcome = %s WHERE gate_id = %s",
        (state, outcome, gate["gate_id"]),
    )
    if gate["kind"] == "roadmap" and state == "decided":
        # S4-1.1: approved, what was outstanding is disposed of as shown; sent back, it is
        # carried into the proposal that answers. Closed with no decision, the exchange is
        # the proposal's still, and the next presentation of it carries it on (S4-3.1).
        await exchanges.decided(connection, gate["gate_id"], outcome)
        await exchanges.end_work_overtaken(connection, gate["project_id"], gate["feature_id"])
    await connection.execute(
        "UPDATE inbox_items SET state = 'closed' WHERE gate_id = %s", (gate["gate_id"],)
    )


def _in_force(listed: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """The behaviours of a story that still stand. One that was replaced on trunk stays
    in the list as history."""
    return [row for row in listed if row["superseded_by"] is None]


async def _story_review(
    connection: Connection,
    story: Mapping[str, Any],
    listed: Sequence[Mapping[str, Any]],
    assessment: Mapping[str, Any],
) -> dict[str, Any]:
    """Everything the Product Owner is shown, taken from records and nowhere else."""
    project_id = story["project_id"]
    behaviours = []
    for row in listed:
        evidence = await (
            await connection.execute(
                "SELECT i.candidate_revision, c.red_execution_id::text, c.blocking_from, "
                "c.green_execution_id::text, i.batch_id, i.cycle_id FROM integration_intents i "
                "JOIN review_cycles c USING (cycle_id) WHERE i.project_id = %s "
                "AND i.behaviour_id = %s AND i.state = 'integrated' "
                "ORDER BY i.created_at DESC LIMIT 1",
                (project_id, row["behaviour_id"]),
            )
        ).fetchone()
        assert evidence is not None
        checks = await (
            await connection.execute(
                "SELECT contract_id, execution_id::text FROM check_runs WHERE batch_id = %s "
                "ORDER BY contract_id",
                (evidence["batch_id"],),
            )
        ).fetchall()
        findings = await (
            await connection.execute(
                "SELECT f.finding_id, f.role, f.severity, f.status, f.claim, f.dispute, "
                "f.withdrawal_reason, (v.finding_id IS NOT NULL) AS verified_fixed "
                "FROM findings f LEFT JOIN finding_verifications v "
                "ON v.finding_id = f.finding_id AND v.cycle_id = %s "
                "WHERE f.project_id = %s AND f.behaviour_id = %s ORDER BY f.finding_id",
                (evidence["cycle_id"], project_id, row["behaviour_id"]),
            )
        ).fetchall()
        for finding in findings:
            finding["settled"] = _how_settled(finding, evidence["blocking_from"])
        behaviours.append(
            {
                "behaviour_id": row["behaviour_id"],
                "summary": row["summary"],
                "demonstrates": list(row["demonstrates"]),
                # Set if this behaviour was replaced on trunk: it is shown as history.
                "superseded_by": row["superseded_by"],
                "contract": row["contract"],
                "contract_digest": ProcessContract.from_dict(row["contract"]).digest,
                "integrated_revision": evidence["candidate_revision"],
                "red_execution_id": evidence["red_execution_id"],
                "green_execution_id": evidence["green_execution_id"],
                "checks": checks,
                "findings": findings,
            }
        )
    return {
        "story_id": story["story_id"],
        "story_revision": story["revision"],
        "roadmap_revision": story["roadmap_revision"],
        "title": story["title"],
        "outcome": story["outcome"],
        "criteria": story["criteria"],
        "list_revision": story["sealed_revision"],
        "behaviours": behaviours,
        # What shows each criterion now: the behaviours in force, and no others.
        "demonstrated_by": {
            criterion: [
                row["behaviour_id"] for row in _in_force(listed) if criterion in row["demonstrates"]
            ]
            for criterion in story["criteria"]
        },
        "assessment": {
            "assessment_id": str(assessment["assessment_id"]),
            "statement": assessment["statement"],
            # The Analyst's word: met, not_met or inconclusive; none for an assessment
            # made before there was one.
            "verdict": assessment["verdict"],
        },
        # The decisions in force over this story when the gate opened: the Product
        # Owner's answers and what a model assumed, told apart. A snapshot; the gate
        # decisions themselves are in the ledger, not here.
        "decisions": as_shown(
            await decisions_in_force(
                connection, story["project_id"], story["feature_id"], story["story_id"]
            )
        ),
    }


def _how_settled(finding: Mapping[str, Any], blocking_from: int) -> str:
    """Why this finding did not stop the candidate that is now on trunk."""
    if finding["status"] == "withdrawn":
        return f"withdrawn by {finding['role']}: {finding['withdrawal_reason']}"
    if finding["verified_fixed"]:
        return f"{finding['role']} verified the fix on the integrated candidate"
    if finding["severity"] < blocking_from:
        return "below the severity that blocks; left open"
    return "NOT SETTLED: a blocking finding with no verification on the integrated candidate"


def _digest(manifest: dict[str, Any]) -> str:
    canonical = json.dumps(manifest, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(canonical.encode()).hexdigest()


async def _recorded(connection: Connection, action: HumanAction) -> tuple[str, Receipt] | None:
    row = await (
        await connection.execute(
            "SELECT digest, disposition, outcome, material FROM human_actions "
            "WHERE principal = %s AND request_id = %s",
            (action.principal.identity, action.request_id),
        )
    ).fetchone()
    return (
        (row["digest"], Receipt(row["disposition"], row["outcome"], row["material"]))
        if row
        else None
    )


async def _record(connection: Connection, action: HumanAction, receipt: Receipt) -> None:
    """Store the receipt. The key decides: if the same principal and request id were
    recorded meanwhile, by a request in another project say, this one is refused and
    everything it did is undone with it."""
    stored = await (
        await connection.execute(
            "INSERT INTO human_actions (principal, request_id, target, action, payload, digest, "
            "disposition, outcome, confirmed, material) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
            "ON CONFLICT (principal, request_id) DO NOTHING RETURNING request_id",
            (
                action.principal.identity,
                action.request_id,
                action.target,
                action.action,
                Jsonb(dict(action.payload)),
                action.digest,
                receipt.disposition,
                receipt.outcome,
                # How the person was known to be the Product Owner, read here, in the
                # transaction that decides: it refuses a passphrase changed since.
                Jsonb(confirmed) if (confirmed := await confirmation_in(connection)) else None,
                receipt.material,
            ),
        )
    ).fetchone()
    if stored is None:
        raise ActionRefused(
            f"request id {action.request_id!r} was already used for a different action"
        )


async def lock_story(connection: Connection, project_id: str, story_id: str) -> None:
    await _locked_story(connection, project_id, story_id)


async def _locked_story(connection: Connection, project_id: str, story_id: str) -> dict[str, Any]:
    row = await (
        await connection.execute(
            "SELECT * FROM stories WHERE project_id = %s AND story_id = %s FOR UPDATE",
            (project_id, story_id),
        )
    ).fetchone()
    if row is None:
        raise LookupError(f"unknown story {story_id!r} in project {project_id!r}")
    return row


async def _locked_feature(
    connection: Connection, project_id: str, feature_id: str
) -> dict[str, Any]:
    row = await (
        await connection.execute(
            "SELECT * FROM features WHERE project_id = %s AND feature_id = %s FOR UPDATE",
            (project_id, feature_id),
        )
    ).fetchone()
    if row is None:
        raise LookupError(f"unknown feature {feature_id!r} in project {project_id!r}")
    return row


async def _locked_project(connection: Connection, project_id: str) -> None:
    await connection.execute(
        "SELECT 1 FROM projects WHERE project_id = %s FOR NO KEY UPDATE", (project_id,)
    )


async def _behaviours_of(
    connection: Connection, project_id: str, story_id: str
) -> list[dict[str, Any]]:
    return await (
        await connection.execute(
            "SELECT behaviour_id, summary, state, contract, demonstrates, superseded_by "
            "FROM behaviours "
            "WHERE project_id = %s AND story_id = %s ORDER BY position",
            (project_id, story_id),
        )
    ).fetchall()


async def _assessment(connection: Connection, story: Mapping[str, Any]) -> dict[str, Any] | None:
    return await (
        await connection.execute(
            "SELECT assessment_id, statement, basis, verdict FROM story_assessments "
            "WHERE seal_id = %s",
            (story["seal_id"],),
        )
    ).fetchone()


async def publish_roadmap_in(
    connection: Connection,
    principal: Principal,
    project_id: str,
    feature_id: str,
    entries: Sequence[Proposed],
    *,
    basis: int,
    revises: int | None = None,
    replaces: int | None = None,
    submitted_for: uuid.UUID | None = None,
) -> uuid.UUID:
    """`Stories.publish_roadmap`, in the caller's transaction. `submitted_for` is the
    work this proposal is the reply to."""
    _require_role(principal, "analyst")
    # Read once, before anything is awaited. What is stored and what is shown are
    # both made from this, so they cannot differ.
    entries = tuple(entries)
    if not entries:
        raise ValueError("a roadmap needs at least one story")
    # Exclusively: a proposal inspects, and its approval changes, stories that
    # other transactions lock in their own order under the shared gate lock.
    await lock_gate(connection, project_id, exclusive=True)
    await _locked_project(connection, project_id)
    feature = await _locked_feature(connection, project_id, feature_id)
    require_open(await closure_of_feature(connection, project_id, feature_id))
    if feature["state"] == "completed":
        raise ActionRefused("the feature is completed: a new feature is opened instead")
    if feature["state"] in ("checking", "needs_decision"):
        # A revision and a completion could otherwise be decided against each
        # other. The Product Owner sends the feature back from its gate first.
        raise ActionRefused(
            "the feature is at its final check: its roadmap is not proposed again "
            "until that is decided"
        )
    require_basis(basis, await feature_basis(connection, project_id, feature_id))
    if submitted_for is not None:
        await _require_commission(connection, project_id, feature_id, submitted_for)
        # S4-S2-3.3: an amendment that answers a counterpart's reply comes with the
        # Analyst's response to it, or not at all.
        under_review = await exchanges.exchange_of(
            connection, project_id, feature_id, submitted_for
        )
        if (
            under_review is not None
            and await (
                await connection.execute(
                    "SELECT 1 FROM exchange_rounds WHERE exchange_id = %s AND state = 'replied'",
                    (under_review["exchange_id"],),
                )
            ).fetchone()
        ):
            raise ActionRefused(
                "the counterpart's reply in this review has not been answered: the Analyst's "
                "response to each finding and request comes before a revision is published"
            )
    if submitted_for is None and await exchanges.needs_a_commission(
        connection, project_id, feature_id
    ):
        # S4-3.5: refused before anything is written. A review belongs to the work that
        # asked for the proposal, and so does what an earlier review left open.
        raise ActionRefused(
            "a roadmap of this feature is published for the work that asked for it: a "
            "counterpart reviews roadmaps here, or an earlier review left something open"
        )
    effective, proposed = await _revisions_of(connection, project_id, feature_id)
    if revises != effective:
        raise ActionRefused(
            f"this was written against roadmap revision {revises or 'none'}; "
            f"the one in force is {effective or 'none'}: read it again"
        )
    if replaces != proposed:
        raise ActionRefused(
            f"proposal {proposed} is waiting: a new one has to say it replaces it"
            if proposed is not None
            else f"there is no proposal {replaces} waiting to be replaced"
        )
    why = why_not_a_revision(
        await _members(connection, project_id, feature_id, effective),
        [_as_entry(entry) for entry in entries],
    ) or await _why_an_edit_is_out_of_date(
        connection, project_id, [_as_row(entry, 0) for entry in entries]
    )
    if why:
        raise ActionRefused(why)
    await _require_unused(
        connection, project_id, [e.story_id for e in entries if isinstance(e, StoryDraft)]
    )
    if proposed is not None:
        await _end_proposal(connection, project_id, feature_id, proposed, "replaced")
    row = await (
        await connection.execute(
            "SELECT coalesce(max(revision), 0) + 1 AS next FROM roadmaps "
            "WHERE project_id = %s AND feature_id = %s",
            (project_id, feature_id),
        )
    ).fetchone()
    assert row is not None
    revision: int = row["next"]
    await connection.execute(
        "INSERT INTO roadmaps (project_id, feature_id, revision, current_on, submitted_for) "
        "VALUES (%s, %s, %s, %s, %s)",
        (project_id, feature_id, revision, basis, submitted_for),
    )
    position = 0
    for entry in entries:
        position += 0 if isinstance(entry, Dropped) else 1
        stored = _as_row(entry, position)
        await connection.execute(
            "INSERT INTO roadmap_entries (project_id, feature_id, revision, story_id, "
            "position, kind, title, outcome, criteria, corrects, story_revision, "
            "story_basis) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (
                project_id,
                feature_id,
                revision,
                stored["story_id"],
                stored["position"],
                stored["kind"],
                stored["title"],
                stored["outcome"],
                Jsonb(stored["criteria"]) if stored["criteria"] is not None else None,
                stored["corrects"],
                stored["story_revision"],
                stored["story_basis"],
            ),
        )
    return await _open_roadmap_gate(connection, project_id, feature, revision, basis)


async def seal_in(
    connection: Connection,
    principal: Principal,
    project_id: str,
    story_id: str,
    *,
    story_revision: int,
    list_revision: int,
    basis: int,
) -> uuid.UUID:
    """`Stories.seal`, in the caller's transaction."""
    _require_role(principal, "verifier")
    await lock_gate(connection, project_id)
    story = await _locked_story(connection, project_id, story_id)
    _require_at_work(story)
    listed = await _behaviours_of(connection, project_id, story_id)
    await _require_all_startable(connection, project_id, story_id, listed)
    _require_revisions(story, story_revision, list_revision, story["list_revision"])
    require_basis(basis, await story_basis(connection, project_id, story_id))
    require_sealable(
        story["criteria"].keys(),
        # A behaviour that was replaced on trunk demonstrates nothing now.
        {row["behaviour_id"]: row["demonstrates"] for row in _in_force(listed)},
    )
    seal_id = uuid.uuid7()
    await connection.execute(
        "UPDATE stories SET sealed_revision = list_revision, seal_id = %s "
        "WHERE project_id = %s AND story_id = %s",
        (seal_id, project_id, story_id),
    )
    await append_event(
        connection,
        project_id,
        "story.behaviours_sealed",
        subject_id=story_id,
        payload={
            "seal_id": str(seal_id),
            "list_revision": story["list_revision"],
            "behaviours": [row["behaviour_id"] for row in listed],
        },
    )
    await _step_made(connection, project_id, story_id, ["specify", "seal"])
    await evaluate_story_gate(connection, project_id, story_id)
    return seal_id


async def assess_in(
    connection: Connection,
    principal: Principal,
    project_id: str,
    story_id: str,
    statement: str,
    *,
    story_revision: int,
    list_revision: int,
    basis: int,
    seal: uuid.UUID,
    verdict: str | None = None,
) -> None:
    """`Stories.assess`, in the caller's transaction. `verdict`: whether the outcome is
    `met`, `not_met` or `inconclusive`, bound to the seal as the statement is. None is an
    assessment in prose alone, under which no policy approves (S6-1.6)."""
    _require_role(principal, "analyst")
    if not statement.strip():
        raise ValueError("an assessment says something")
    if verdict not in (None, *VERDICTS):
        raise ValueError(f"a verdict is one of {', '.join(VERDICTS)}")
    await lock_gate(connection, project_id)
    story = await _locked_story(connection, project_id, story_id)
    _require_at_work(story)
    await _require_all_startable(
        connection,
        project_id,
        story_id,
        await _behaviours_of(connection, project_id, story_id),
    )
    if _is_unsealed(story):
        raise ActionRefused("only a sealed list of behaviours can be assessed")
    _require_revisions(story, story_revision, list_revision, story["sealed_revision"])
    require_basis(basis, await story_basis(connection, project_id, story_id))
    if seal != story["seal_id"]:
        raise ActionRefused("this assessment is of a seal that is no longer the story's")
    if await _assessment(connection, story) is not None:
        raise ActionRefused("this sealed list has already been assessed")
    await connection.execute(
        "INSERT INTO story_assessments (assessment_id, project_id, story_id, "
        "story_revision, list_revision, statement, seal_id, basis, verdict) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
        (
            uuid.uuid7(),
            project_id,
            story_id,
            story["revision"],
            story["sealed_revision"],
            statement,
            seal,
            basis,
            verdict,
        ),
    )
    await append_event(
        connection,
        project_id,
        "story.assessed",
        subject_id=story_id,
        payload={"list_revision": story["sealed_revision"], "verdict": verdict},
    )
    await _step_made(connection, project_id, story_id, ["assess"])
    await evaluate_story_gate(connection, project_id, story_id)


async def _step_made(
    connection: Connection, project_id: str, story_id: str, kinds: Sequence[str]
) -> None:
    """A step of the story is on record: the work that was owed for it is finished,
    whoever made it. A result still to come for that work finds it finished by other
    means, and is overtaken."""
    await connection.execute(
        "UPDATE assignments SET state = 'done' WHERE project_id = %s AND story_id = %s "
        "AND behaviour_id IS NULL AND kind = ANY(%s) AND state IN ('wanted', 'granted')",
        (project_id, story_id, list(kinds)),
    )


async def say_demonstrated(
    connection: Connection,
    principal: Principal,
    project_id: str,
    story_id: str,
    *,
    story_revision: int,
    list_revision: int,
    basis: int,
) -> None:
    """The Verifier says the story needs no further behaviour: what is on trunk shows
    its criteria, as the story now stands. That is a statement about this revision,
    this list and these decisions, and about no later ones. The seal is then owed."""
    _require_role(principal, "verifier")
    await lock_gate(connection, project_id)
    story = await _locked_story(connection, project_id, story_id)
    _require_at_work(story)
    _require_revisions(story, story_revision, list_revision, story["list_revision"])
    require_basis(basis, await story_basis(connection, project_id, story_id))
    listed = await _behaviours_of(connection, project_id, story_id)
    try:
        # The rule a seal is held to, held to here: a story is not demonstrated by
        # behaviours that leave a criterion with nothing to show it, and saying so
        # would owe a seal that no reply could make.
        require_sealable(
            story["criteria"].keys(),
            {row["behaviour_id"]: row["demonstrates"] for row in _in_force(listed)},
        )
    except SealRefused as refused:
        raise ActionRefused(
            f"{story_id} is not demonstrated yet: {refused}. Specify the behaviour that shows it"
        ) from None
    await connection.execute(
        "UPDATE stories SET demonstrated = %s WHERE project_id = %s AND story_id = %s",
        (
            Jsonb(
                {
                    "story_revision": story_revision,
                    "list_revision": list_revision,
                    "basis": basis,
                }
            ),
            project_id,
            story_id,
        ),
    )
    await append_event(
        connection,
        project_id,
        "story.said_demonstrated",
        subject_id=story_id,
        payload={"list_revision": list_revision, "by": principal.identity},
    )
    await owe_what_is_needed(connection, project_id)


async def give_up_proposal(
    connection: Connection, project_id: str, feature_id: str, revision: int, reason: str
) -> None:
    """A proposal that is waiting will not be put to the Product Owner again: its author
    says it no longer stands, or it cannot. It ends, with whatever was owed for it, and
    the work it was the reply to is owed again with why."""
    _, proposed = await _revisions_of(connection, project_id, feature_id)
    if revision != proposed:
        raise ActionRefused(f"revision {revision} is not a proposal that is waiting")
    await _end_proposal(connection, project_id, feature_id, revision, "sent_back")
    await _owe_roadmap_work_again(connection, project_id, feature_id, reason)


async def owe_a_revision(
    connection: Connection, project_id: str, feature_id: str, reason: str
) -> None:
    """The Analyst is owed a revision of the roadmap in force, because its author has
    said it no longer stands. One at a time: a revision already owed is this one."""
    owed = await (
        await connection.execute(
            "SELECT 1 FROM assignments WHERE project_id = %s AND feature_id = %s "
            "AND kind = 'revise' AND state IN ('wanted', 'granted')",
            (project_id, feature_id),
        )
    ).fetchone()
    if owed is not None:
        return
    await owe(
        connection,
        REVISE,
        Envelope(
            message_kind=MessageKind.COMMAND,
            event_type="roadmap.revision_requested",
            project_id=project_id,
            sender=CONTROL_PLANE,
            recipient="analyst",
            idempotency_key=f"revise:{uuid.uuid7()}",
            correlation_id=uuid.uuid7(),
            payload={"feature_id": feature_id, "reason": reason},
        ),
        issued_on={"reason": reason},
        feature_id=feature_id,
    )


async def _feature_of_round(connection: Connection, round_id: uuid.UUID) -> tuple[str, str] | None:
    row = await (
        await connection.execute(
            "SELECT e.project_id, e.feature_id FROM exchange_rounds r JOIN exchanges e "
            "USING (exchange_id) WHERE r.round_id = %s",
            (round_id,),
        )
    ).fetchone()
    return (row["project_id"], row["feature_id"]) if row else None


async def counterpart_replied(
    connection: Connection, round_id: uuid.UUID, reply: Mapping[str, Any]
) -> dict[str, Any]:
    """A counterpart's reply to a round, and what follows from it in this transaction:
    an Analyst's response owed, as work; the next round, owed to the counterpart as work;
    or the gate, as what it is. Work the exchange no longer asks for ends."""
    done = await _counterpart_replied(connection, round_id, reply)
    if done.get("applied") and done.get("next") == "analyst":
        done = {**done, "response_by": await exchanges.owe_response(connection, round_id)}
    if (located := await _feature_of_round(connection, round_id)) is not None:
        await exchanges.end_work_overtaken(connection, *located)
    return done


async def analyst_responded(
    connection: Connection, round_id: uuid.UUID, response: Mapping[str, Any], *, restate: bool
) -> dict[str, Any]:
    """The Analyst's response. With `restate`, the proposal is put to the counterpart
    again as it now stands; otherwise a revised proposal follows, and is the next round."""
    done = await _analyst_responded(connection, round_id, response, restate=restate)
    if (located := await _feature_of_round(connection, round_id)) is not None:
        await exchanges.end_work_overtaken(connection, *located)
    return done


async def counterpart_unavailable(
    connection: Connection, round_id: uuid.UUID, because: str = "counterpart"
) -> dict[str, Any]:
    """The counterpart could not be had for the work owed in this round (S4-1.1): waiting
    under `required`; the gate, as not agreed or not reviewed, under `best_effort`.
    `because`: for want of a counterpart, the allowance used, or a call set aside."""
    done = await _counterpart_unavailable(connection, round_id, because)
    if (located := await _feature_of_round(connection, round_id)) is not None:
        await exchanges.end_work_overtaken(connection, *located)
    return done


# The most calls one extension may allow: a typing slip is not a thousand paid calls.
MOST_CALLS_AT_ONCE = 50
ON_A_REVIEW = {"retry": frozenset({"as_seen"}), "waive": frozenset({"as_seen"})}
ON_A_REVIEWS_ALLOWANCE = {"extend": frozenset({"calls", "allowance", "review"})}
# A budget's limits, each a number or "none", and the revision of the budget as it was
# shown: 0 for a scope that had none.
# With them, the exhaustion it answers, if it answers one (`none` otherwise): a raise
# confirmed after that exhaustion has closed, by a cancel say, is of something that is no
# longer there (S6-3.3). And the limits as the person typed them, by which a request sent
# again is known for the same request.
# What an assessment may conclude (S6-1.6).
VERDICTS = ("met", "not_met", "inconclusive")

ON_A_BUDGET = {
    "budget": frozenset({"calls", "cost_usd", "tokens", "revision", "occasion", "asked", "as"})
}


async def set_budget(pool: Pool, project_id: str, action: HumanAction) -> Receipt:
    """The Product Owner sets a scope's budget, or changes its limits. The action's target
    is the scope, with its type: `project`, `feature:F1` or `story:S1` (S6-2.7). Held to
    the budget's revision as it was shown, and answered once per request (S6-1.1).

    Under the project's gate lock, exclusively: a limit at or below what is used stops the
    scope in this transaction, and one that lifts the last stop does here what a resume
    does, so that a gate which became due meanwhile opens (S6-3.1, S6-3.2)."""
    require_human(action.principal)
    require_well_formed(action, ON_A_BUDGET)
    scope, _, scope_id = action.target.partition(":")
    try:
        said = action.payload
        limits = budgets.Limits(
            int(said["calls"]),
            None if said["cost_usd"] == "none" else Decimal(said["cost_usd"]),
            None if said["tokens"] == "none" else int(said["tokens"]),
        )
        shown = int(said["revision"])
    except ValueError, ArithmeticError:
        raise ActionRefused(
            "a budget's limits are numbers: calls always, and a cost and tokens or `none`"
        ) from None
    action = replace(action, target=f"{project_id}/{action.target}")
    async with pool.connection() as connection, connection.transaction():
        await lock_gate(connection, project_id, exclusive=True)
        if (seen := answer_again(action, await _recorded(connection, action))) is not None:
            return seen
        current = await (
            await connection.execute(
                "SELECT revision, occasion_id FROM budgets WHERE project_id = %s AND scope = %s "
                "AND scope_id = %s FOR UPDATE",
                (project_id, scope, scope_id),
            )
        ).fetchone()
        answering = None if said["occasion"] == "none" else said["occasion"]
        open_now = (
            None
            if current is None or current["occasion_id"] is None
            else str(current["occasion_id"])
        )
        if (current["revision"] if current else 0) != shown:
            receipt = Receipt(
                "stale", "nothing changed: this budget has changed since it was shown"
            )
        elif answering != open_now:
            # Shown used up, and that has since ended (its feature was cancelled, say), or
            # shown available and since used up: not what was confirmed.
            receipt = Receipt(
                "stale",
                "nothing changed: whether this budget is used up has changed since it was shown",
            )
        elif said["as"] == "raise" and not await budgets.raises(
            connection, project_id, scope, scope_id, limits
        ):
            raise ActionRefused(
                "a raise allows more of at least one of calls, cost and tokens, and less of none"
            )
        else:
            try:
                now = await budgets.set_limits(
                    connection, project_id, scope, scope_id, limits, action.principal.identity
                )
            except budgets.BudgetRefused as refused:
                raise ActionRefused(str(refused)) from None
            if current is not None and current["occasion_id"] is not None and not now["exhausted"]:
                await _after_a_stop_lifts(connection, project_id)
            receipt = Receipt(
                "effective",
                f"the budget of {'the project' if scope == 'project' else scope + ' ' + scope_id}"
                f" allows {limits.calls} call(s), {now['used']['calls']} used"
                + (
                    f"; it is used up ({', '.join(now['reached'])}), and its work is stopped"
                    if now["exhausted"]
                    else ""
                ),
            )
        await _record(connection, action, receipt)
        return receipt


# What the Product Owner sets a policy with: its limits as strings, `none` for one it has
# not, and the revision in force as shown (nought for none), so that one prepared against
# another is stale.
ON_AUTONOMY = {
    "autonomy_on": frozenset({"stories", "hours", "cost_usd", "retries", "findings", "revision"}),
    "autonomy_off": frozenset({"revision"}),
}


async def set_autonomy(pool: Pool, project_id: str, action: HumanAction) -> Receipt:
    """Turn a feature's policy on, with its limits, or off. A request sent again is
    answered as before and renews nothing: the revision, its deadline and what it has
    approved are as they were (S6-3.5). A fresh request on a feature that has a policy is
    a new revision."""
    require_human(action.principal)
    require_well_formed(action, ON_AUTONOMY)
    feature_id, said = action.target, action.payload
    try:
        shown = str(said["revision"])
        bounds = (
            autonomy.Bounds(
                int(said["stories"]),
                None if said["hours"] == "none" else Decimal(said["hours"]),
                None if said["cost_usd"] == "none" else Decimal(said["cost_usd"]),
                None if said["retries"] == "none" else int(said["retries"]),
                None if said["findings"] == "none" else int(said["findings"]),
            )
            if action.action == "autonomy_on"
            else None
        )
    except ValueError, ArithmeticError:
        raise ActionRefused("a policy's limits are numbers, or `none`") from None
    action = replace(action, target=f"{project_id}/{feature_id}")
    async with pool.connection() as connection, connection.transaction():
        await lock_gate(connection, project_id)
        await _locked_project(connection, project_id)
        try:
            feature = await _locked_feature(connection, project_id, feature_id)
        except LookupError:
            raise ActionRefused(f"there is no feature {feature_id} in {project_id}") from None
        if (seen := answer_again(action, await _recorded(connection, action))) is not None:
            return seen
        await autonomy.in_force(connection, project_id, feature_id, lock=True)
        last = await autonomy.latest(connection, project_id, feature_id)
        # Held to the latest revision there has been and how it stands, in force or not:
        # "none in force" shown before a policy was set, and since turned off, is not
        # what is there now (S6-S2-1.3).
        if (f"{last['revision']}:{last['state']}" if last else "0") != shown:
            receipt = Receipt(
                "stale", "nothing changed: this feature's policy has changed since it was shown"
            )
        elif bounds is None:
            off = await autonomy.turn_off(
                connection, project_id, feature_id, action.principal.identity
            )
            receipt = Receipt(
                "effective" if off else "stale",
                f"autonomy is off for {feature_id}: its story gates wait for you"
                if off
                else "nothing changed: no policy was in force",
            )
        elif feature["closed_by"] == CANCELLED:
            raise ActionRefused(
                f"{feature_id} is cancelled: there is nothing for a policy to approve"
            )
        else:
            try:
                policy = await autonomy.turn_on(
                    connection, project_id, feature_id, bounds, action.principal.identity
                )
            except autonomy.AutonomyRefused as refused:
                raise ActionRefused(str(refused)) from None
            receipt = Receipt(
                "effective",
                f"autonomy is on for {feature_id}, revision {policy['revision']}: Relay will "
                f"approve up to {bounds.stories} story(ies) without you",
            )
        await _record(connection, action, receipt)
        return receipt


# What the Product Owner turns a tail on or off with: its level and how long, as strings,
# and the latest session as shown, by its revision and how it stood (S8-2.7).
ON_LOGS = {
    "logs_on": frozenset({"level", "minutes", "as_shown"}),
    "logs_off": frozenset({"as_shown"}),
}


async def set_logs(pool: Pool, project_id: str, action: HumanAction) -> Receipt:
    """Enable a capture session for the project's log tail, or turn the active one off.
    Held to the latest session as it was shown. A request sent again is answered as before
    and extends nothing (D-26)."""
    from relay.application import tail  # it imports nothing of this module

    require_human(action.principal)
    require_well_formed(action, ON_LOGS)
    said = action.payload
    try:
        minutes = int(said["minutes"]) if action.action == "logs_on" else 0
    except ValueError:
        raise ActionRefused("a tail is enabled for a whole number of minutes") from None
    action = replace(action, target=f"{project_id}/logs")
    async with pool.connection() as connection, connection.transaction():
        await lock_gate(connection, project_id)
        await _locked_project(connection, project_id)
        if (seen := answer_again(action, await _recorded(connection, action))) is not None:
            return seen
        now = await tail.latest(connection, project_id, lock=True)
        if tail.as_shown(now) != said["as_shown"]:
            receipt = Receipt(
                "stale", "nothing changed: this project's tail has changed since it was shown"
            )
        elif action.action == "logs_off":
            off = await tail.disable(connection, project_id, action.principal.identity)
            receipt = (
                Receipt("effective", "the tail is off: a read that begins from now is given "
                        "none of its lines, though one authorised just before may still "
                        "arrive; workers stop collecting within ten seconds; lines already "
                        "delivered stay delivered; and a Redis the installation no longer "
                        "uses keeps what it had until the session's original end")
                if off
                else Receipt("stale", "nothing changed: no tail was on")
            )  # fmt: skip
        else:
            try:
                on = await tail.enable(
                    connection, project_id, said["level"], minutes, action.principal.identity
                )
            except tail.TailRefused as refused:
                raise ActionRefused(str(refused)) from None
            receipt = Receipt(
                "effective",
                f"the tail is on at the {on['level']} level, as session {on['revision']}, "
                f"until {on['ends_at']:%Y-%m-%d %H:%M:%S %Z}",
            )
        await _record(connection, action, receipt)
        return receipt


ON_INGEST = {
    "ingest_allow": frozenset({"asked", "provider", "days", "uncommitted", "as_shown"}),
    "ingest_disallow": frozenset({"asked", "provider", "as_shown"}),
    "ingest_limit": frozenset({"asked", "run", "calls", "cost_usd", "as_shown"}),
    "ingest_verify_allow": frozenset(
        {"asked", "proposal", "timeout", "runs", "days", "export", "image", "as_shown"}
    ),
    "ingest_verify_disallow": frozenset({"asked", "proposal", "as_shown"}),
    "ingest_answer": frozenset(
        {"asked", "question", "kind", "text", "intended", "accepts", "as_shown"}
    ),
    "ingest_challenge": frozenset({"asked", "claim", "run", "body", "as_shown"}),
    "ingest_challenge_resolve": frozenset({"asked", "challenge", "kind", "text", "as_shown"}),
    "ingest_release": frozenset({"asked", "call", "as_shown"}),
}


async def set_ingest(pool: Pool, project_id: str, action: HumanAction) -> Receipt:
    """Approve a provider for the project's source, withdraw that, or set a run's
    allowance. Held to what stood as it was shown. A request sent again is answered as
    before: it gives no access and extends nothing (D-34, I-3-R2.6)."""
    from relay.ingest import approvals  # it imports nothing of this module

    require_human(action.principal)
    require_well_formed(action, ON_INGEST)
    said = action.payload
    action = replace(action, target=f"{project_id}/ingest")
    async with pool.connection() as connection, connection.transaction():
        await lock_gate(connection, project_id)
        await _locked_project(connection, project_id)
        if (seen := answer_again(action, await _recorded(connection, action))) is not None:
            return seen
        try:
            if action.action == "ingest_release":
                from relay.ingest import calls as ingest_calls
                from relay.ingest.runs import Refused as CannotRelease

                released = await ingest_calls.release(
                    connection, project_id, said["call"], said["as_shown"],
                    action.principal.identity, action.request_id,
                )  # fmt: skip
                if released is None:
                    try:
                        await ingest_calls.releasable(connection, project_id, said["call"])
                        why = "the call has changed since it was shown"
                    except CannotRelease as refused:
                        why = str(refused)
                    receipt = Receipt("stale", f"nothing changed: {why}")
                else:
                    receipt = Receipt(
                        "effective",
                        f"call {said['call']} of run {released['run_id']} is released: the run may "
                        "admit its next call. Its provider's end is not observed, and is still "
                        "looked for on the host it was made on",
                    )
            elif action.action == "ingest_limit":
                found = await approvals.allowance(connection, project_id, said["run"], lock=True)
                if found is None:
                    raise ActionRefused(f"{project_id} has no ingestion run {said['run']}")
                if approvals.allowance_as_shown(found) != said["as_shown"]:
                    receipt = Receipt(
                        "stale",
                        "nothing changed: this run's allowance has been set since it was shown",
                    )
                else:
                    now = await approvals.set_limit(
                        connection, project_id, said["run"], said["calls"], said["cost_usd"],
                        action.principal.identity,
                    )  # fmt: skip
                    cost = now["cost_limit_usd"]
                    receipt = Receipt(
                        "effective",
                        f"run {now['run_id']} may make {now['call_limit']} ingestion call(s) in "
                        f"all, {now['calls_admitted']} admitted so far"
                        + ("" if cost is None else f"; and spend at most ${cost} at API prices"),
                    )
            elif action.action in ("ingest_challenge", "ingest_challenge_resolve"):
                import json as _json

                from relay.ingest import challenges
                from relay.ingest.runs import Refused as CannotChallenge
                from relay.ingest.runs import _lock as lock_ingest

                await lock_ingest(connection, project_id)
                try:
                    if action.action == "ingest_challenge":
                        body = _json.loads(said["body"])
                        claimed = await (
                            await connection.execute(
                                "SELECT lifecycle FROM ingest_claims WHERE claim_id::text = %s",
                                (said["claim"],),
                            )
                        ).fetchone()
                        if (
                            claimed is None
                            or f"{said['claim']}:{claimed['lifecycle']}" != said["as_shown"]
                        ):
                            receipt = Receipt(
                                "stale", "nothing changed: the claim has changed since it was shown"
                            )
                        else:
                            opened = await challenges.make(
                                connection, project_id, {**body, "run": said["run"]},
                                action.principal.identity, action.request_id,
                            )  # fmt: skip
                            receipt = Receipt(
                                "effective",
                                f"challenge {opened['challenge']} of claim {opened['claim']} is open"
                                + ("; its investigation is owed" if opened["investigation"]["state"] == "owed"
                                   else "") + ". It is not evidence of what the code does",
                            )  # fmt: skip
                    else:
                        done = await challenges.resolve(
                            connection, project_id, said["challenge"], said["kind"],
                            None if said["text"] == "(none)" else said["text"],
                            said["as_shown"], action.principal.identity,
                        )  # fmt: skip
                        receipt = (
                            Receipt("stale", "nothing changed: this challenge has changed since it was shown")
                            if done is None
                            else Receipt("effective", f"challenge {said['challenge']} is {done['state']}, "
                                                      f"as revision {done['revision']}")
                        )  # fmt: skip
                except CannotChallenge as refused:
                    raise ActionRefused(str(refused)) from None
            elif action.action == "ingest_answer":
                from relay.ingest import claims, questions
                from relay.ingest.runs import Refused as CannotAnswer
                from relay.ingest.runs import _lock as lock_ingest

                about = await (
                    await connection.execute(
                        "SELECT run_id FROM ingest_questions WHERE question_id::text = %s "
                        "AND project_id = %s",
                        (said["question"], project_id),
                    )
                ).fetchone()
                if about is None:
                    raise ActionRefused(f"{project_id} has no question {said['question']}")
                # Under the lock every change of what a run's readers see takes.
                await lock_ingest(connection, project_id)
                of_run = await claims._read(connection, about["run_id"])
                try:
                    made = await questions.answer(
                        connection, of_run, said["question"], kind=said["kind"],
                        text=None if said["text"] == "(none)" else said["text"],
                        intended=None if said["intended"] == "(none)" else said["intended"],
                        held_to=said["as_shown"], by=action.principal.identity,
                        accepts_limitation=said["accepts"] == "yes",
                    )  # fmt: skip
                except CannotAnswer as refused:
                    raise ActionRefused(str(refused)) from None
                receipt = (
                    Receipt(
                        "stale",
                        "nothing changed: this question has been decided since it was shown",
                    )
                    if made is None
                    else Receipt(
                        "effective",
                        f"question {said['question']} is {made['kind'].replace('_', ' ')}, as "
                        f"decision revision {made['revision']}"
                        + (f"; intended: claim {made['intended_claim']}"
                           if made["intended_claim"] else "")
                        + ". It is not evidence of what the code does",
                    )
                )  # fmt: skip
            elif action.action.startswith("ingest_verify_"):
                from relay.ingest import verify
                from relay.ingest.runs import Refused as IngestRefused

                proposal = await verify.proposal_of(connection, project_id, said["proposal"])
                if proposal is None:
                    raise ActionRefused(
                        f"{project_id} has no verification command {said['proposal']}"
                    )
                granted = await verify.grant_of(connection, proposal["proposal_id"], lock=True)
                if verify.as_shown(granted) != said["as_shown"]:
                    receipt = Receipt(
                        "stale",
                        "nothing changed: the grant of this command has changed, or been "
                        "used, since it was shown",
                    )
                elif action.action == "ingest_verify_disallow":
                    gone = await verify.disallow(connection, proposal, action.principal.identity)
                    receipt = (
                        Receipt("stale", "nothing changed: no grant was in force")
                        if gone is None
                        else Receipt(
                            "effective",
                            f"command {said['proposal']} may no longer be run: no new "
                            "execution is admitted. One admitted before this runs to its "
                            "end or its limit",
                        )
                    )
                else:
                    try:
                        given = await verify.allow(
                            connection, proposal, timeout=int(said["timeout"]),
                            uses=int(said["runs"]), days=int(said["days"]),
                            export_identity=said["export"], image=said["image"],
                            by=action.principal.identity,
                        )  # fmt: skip
                    except IngestRefused as refused:
                        raise ActionRefused(str(refused)) from None
                    receipt = Receipt(
                        "effective",
                        f"command {said['proposal']} may be run {given['uses']} time(s), each "
                        f"for at most {given['timeout_seconds']} second(s), with no network, "
                        f"until {given['until']:%Y-%m-%d %H:%M:%S %Z}, as revision "
                        f"{given['revision']}",
                    )
            else:
                stands = await approvals.latest(connection, project_id, said["provider"], lock=True)
                if approvals.as_shown(stands) != said["as_shown"]:
                    receipt = Receipt(
                        "stale",
                        f"nothing changed: the approval of {said['provider']} for this "
                        "project's source has changed since it was shown",
                    )
                elif action.action == "ingest_disallow":
                    gone = await approvals.disallow(
                        connection, project_id, said["provider"], action.principal.identity
                    )
                    receipt = (
                        Receipt("stale", "nothing changed: no approval was in force")
                        if gone is None
                        else Receipt(
                            "effective",
                            f"the source of {project_id} is no longer approved for "
                            f"{said['provider']}: no new call is admitted. A call admitted "
                            "before this may still send what it was admitted to send",
                        )
                    )
                else:
                    given = await approvals.allow(
                        connection, project_id, said["provider"], int(said["days"]),
                        said["uncommitted"] == "yes", action.principal.identity,
                    )  # fmt: skip
                    receipt = Receipt(
                        "effective",
                        f"the source of {project_id} may be given to {said['provider']} until "
                        f"{given['until']:%Y-%m-%d %H:%M:%S %Z}, as revision {given['revision']}: "
                        + (
                            "committed source, and uncommitted source a run kept"
                            if given["with_uncommitted"]
                            else "committed source only"
                        ),
                    )
        except approvals.Refused as refused:
            raise ActionRefused(str(refused)) from None
        except ValueError:
            raise ActionRefused("an approval is for a whole number of days") from None
        await _record(connection, action, receipt)
        return receipt


async def _after_a_stop_lifts(connection: Connection, project_id: str) -> None:
    """What a resume does, for every feature of the project that is being worked on:
    whatever became ready while a budget stopped it is owed now, with no event left to
    cause it. A feature still stopped by something else is passed over by each of these,
    as it is at any time."""
    working = await (
        await connection.execute(
            "SELECT story_id FROM stories WHERE project_id = %s "
            "AND state IN ('released', 'changes_requested') ORDER BY story_id",
            (project_id,),
        )
    ).fetchall()
    for story in working:
        await evaluate_story_gate(connection, project_id, story["story_id"])
    await release_next(connection, project_id)


async def live_review(
    connection: Connection, project_id: str, feature_id: str, *, lock: bool = False
) -> dict[str, Any] | None:
    """The review of a feature's roadmap that is under way: open, or waiting."""
    row = await (
        await connection.execute(
            "SELECT * FROM exchanges WHERE project_id = %s AND feature_id = %s "
            "AND state IN ('open', 'waiting') ORDER BY started_at DESC LIMIT 1"
            + (" FOR UPDATE" if lock else ""),
            (project_id, feature_id),
        )
    ).fetchone()
    return dict(row) if row else None


async def review_wanted_again(connection: Connection, exchange: dict[str, Any]) -> Receipt:
    """The counterpart's work, wanted again for a review that was waiting for one. It buys
    nothing by itself: with no slot left, it is refused, saying to extend first. The round
    the counterpart could not be had for is owed again if the proposal is still what it
    was; otherwise the proposal as it now stands is presented again."""
    if exchange["used"] >= exchange["allowance"]:
        return Receipt(
            "stale",
            f"nothing changed: the review's allowance of {exchange['allowance']} call(s) is "
            f"used. Extend it (`relay extend {exchange['feature_id']} <calls>`), then retry",
        )
    project_id, feature_id = exchange["project_id"], exchange["feature_id"]
    _, proposed = await _revisions_of(connection, project_id, feature_id)
    if proposed is None or await _awaiting_its_author(connection, project_id, feature_id, proposed):
        return Receipt("stale", "nothing changed: the proposal waits for its author")
    feature = await _locked_feature(connection, project_id, feature_id)
    material = await _roadmap_material(connection, project_id, feature, proposed)
    last = await (
        await connection.execute(
            "SELECT round_id, digest, state FROM exchange_rounds WHERE exchange_id = %s "
            "AND number >= 1 ORDER BY number DESC LIMIT 1",
            (exchange["exchange_id"],),
        )
    ).fetchone()
    if (
        last is not None
        and last["state"] == "owed"
        and last["digest"] == exchanges.digest_of(material)
    ):
        # Already offered to a counterpart that appeared, and owed: wanted, and nothing more
        # is owed or charged for it (S4-S3B-3.4).
        await connection.execute(
            "UPDATE exchanges SET state = 'open', waiting_for = NULL, waiting_since = NULL "
            "WHERE exchange_id = %s",
            (exchange["exchange_id"],),
        )
        return Receipt("effective", "the counterpart's review is wanted again")
    revive = (
        last is not None
        and last["state"] == "abandoned"
        and last["digest"] == exchanges.digest_of(material)
    )
    rounds = await exchanges._rounds(connection, exchange["exchange_id"])
    if (
        not revive
        and len(exchanges._issued(rounds)) >= exchange["cap"]
        and not await exchanges._ever_replied(connection, exchange)
    ):
        # Nothing a retry could buy: no round is left, and nothing was ever said to take
        # to a gate. The review waits as it was (S4-S3B-1.4).
        return Receipt(
            "stale",
            "nothing changed: no round of this review is left, and nothing was said in it. "
            "Waive it to go on without",
        )
    await connection.execute(
        "UPDATE exchanges SET state = 'open', waiting_for = NULL, waiting_since = NULL "
        "WHERE exchange_id = %s",
        (exchange["exchange_id"],),
    )
    if revive:
        assert last is not None
        await connection.execute(
            "UPDATE exchange_rounds SET state = 'owed', issued_at = clock_timestamp() "
            "WHERE round_id = %s",
            (last["round_id"],),
        )
        await exchanges.owe_review_again(connection, exchange, last["round_id"])
        return Receipt("effective", "the counterpart's review is wanted again")
    held = await exchanges._next(connection, {**exchange, "state": "open"}, proposed, material)
    if "gate" in held:
        # No round left: what was said goes to the gate, as the dispute it is (S4-S3B-1.4).
        basis = await feature_basis(connection, project_id, feature_id)
        await _gate_with_review(
            connection, project_id, feature, proposed, basis, material, held["gate"]
        )
        return Receipt(
            "effective",
            f"no round of this review is left: its gate is open, {held['gate']['outcome']}",
        )
    return Receipt("effective", "the counterpart's review is wanted again")


async def offer_to_a_counterpart(connection: Connection, exchange: dict[str, Any]) -> bool:
    """A review that waits for want of a counterpart, offered to one that has appeared: its
    round, if the proposal is still exactly what it was of, is owed again, as work. The
    review still waits, and its item stays the person's to decide, until a worker is
    granted the work (S4-2.5, S4-S3B-2.4). False if there is nothing to offer."""
    project_id, feature_id = exchange["project_id"], exchange["feature_id"]
    if await closure_of_feature(connection, project_id, feature_id) is not None:
        return False  # paused: nobody could take it
    _, proposed = await _revisions_of(connection, project_id, feature_id)
    if proposed is None or await _awaiting_its_author(connection, project_id, feature_id, proposed):
        return False
    feature = await _locked_feature(connection, project_id, feature_id)
    material = await _roadmap_material(connection, project_id, feature, proposed)
    last = await (
        await connection.execute(
            "SELECT round_id, digest, state FROM exchange_rounds WHERE exchange_id = %s "
            "AND number >= 1 ORDER BY number DESC LIMIT 1",
            (exchange["exchange_id"],),
        )
    ).fetchone()
    if (
        last is not None
        and last["state"] == "abandoned"
        and last["digest"] == (exchanges.digest_of(material))
    ):
        await connection.execute(
            "UPDATE exchange_rounds SET state = 'owed', issued_at = clock_timestamp() "
            "WHERE round_id = %s",
            (last["round_id"],),
        )
        await exchanges.owe_review_again(connection, exchange, last["round_id"])
        return True
    rounds = await exchanges._rounds(connection, exchange["exchange_id"])
    if (
        (last is not None and last["state"] == "owed")
        or len(exchanges._issued(rounds)) >= exchange["cap"]
        or exchange.get("no_more_rounds")
    ):
        return False
    # The proposal has changed since its last round: a round of it as it now stands, if one
    # is left, offered as the last would have been (S4-S3B-3.2). The review still waits.
    await exchanges.issue_round(connection, exchange, rounds, proposed, material)
    await connection.execute(
        "UPDATE exchanges SET state = 'waiting' WHERE exchange_id = %s", (exchange["exchange_id"],)
    )
    return True


async def proposal_material_digest(
    connection: Connection, project_id: str, feature_id: str
) -> str | None:
    """The digest of a feature's pending proposal as its gate would show it now: what a
    waiver of its review opens the gate on (S4-S3B-2.3). None if nothing is proposed."""
    _, proposed = await _revisions_of(connection, project_id, feature_id)
    if proposed is None:
        return None
    feature = await (
        await connection.execute(
            "SELECT * FROM features WHERE project_id = %s AND feature_id = %s",
            (project_id, feature_id),
        )
    ).fetchone()
    assert feature is not None
    return exchanges.digest_of(await _roadmap_material(connection, project_id, feature, proposed))
