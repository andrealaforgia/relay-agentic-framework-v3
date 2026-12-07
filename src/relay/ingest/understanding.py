"""What the Problem Interpreter is given of a project's accepted theory (slice I-7).

One rule for every field, in the briefing and from the tool: a text is given only if
everything it may have drawn on may be given to Claude now, and it has passed the
redactor. A path or a component is named only where a file it names may be given. A
reviewer's words and the Product Owner's are never given: a question is its identity,
its kind and its state. What is left out is counted, by reason.

A turn reads one version of the theory: the one accepted at its first read. Every supply
is recorded against its conversation, and what the Interpreter writes afterwards is
recorded as drawing on it: so that when Relay gives such a text again, it is held to the
approval as it is then."""

from __future__ import annotations

import json
import os
import uuid
from typing import Any

from psycopg.types.json import Jsonb

from relay.application.redaction import Unclassifiable, known_secrets, redact_text
from relay.ingest import approvals, inventory, package, theory
from relay.persistence.database import Connection, Pool

BRIEFING, PAGE = 16 * 1024, 64 * 1024
SECTIONS = ("readiness", "blockers", "claims", "behaviours", "baseline")
LEVELS = ("discovered", "verified", "maintenance_ready")
PROVIDER = "claude"
WITHHELD = (
    "withheld: it drew on knowledge of the project that may not be given now, under the "
    "approval as it stands"
)
A_PERSONS = "a person handed it in, and a person's text is not given"
NOT_NOW = "something it drew on may not be given now"
UNREDACTABLE = "it could not be passed through redaction"


class Refused(Exception):
    """The Interpreter asked for something that is not there to give."""


class Rule:
    """What may be given to Claude now of one run, under the approval as it stands."""

    def __init__(
        self, approval: dict[str, Any] | None, rows: list[dict[str, Any]],
        origins: dict[str, Any], scopes: dict[Any, list[Any]], secrets: tuple[str, ...],
    ) -> None:  # fmt: skip
        self.approval = approval if approval and approval["in_force"] else None
        self._rows = {each["path"]: each for each in rows}
        self._origins, self._scopes, self._secrets = origins, scopes, secrets
        # The files at the root: a directory's name is not one of them (I-7-B2.8).
        self._at_root = {path for path in self._rows if "/" not in path}
        # The components an explanation may read: nothing outside them is named, a
        # citation of a claim inside them included (I-9-B1.4). Empty for every one.
        self.within: list[str] = []

    def in_scope(self, path: str) -> bool:
        return not self.within or any(self.inside(path, each) for each in self.within)

    def inside(self, scope: str, component: str) -> bool:
        """Whether a scope is in a component, as readiness has it: the root (`.`) holds
        `.` and the files at the root, and nothing in a directory."""
        if component == ".":
            return scope == "." or scope in self._at_root
        return _in(scope, component)

    def nameable(self, scope: str) -> bool:
        """Whether a scope may be named: `.`, a file that may be given, or a directory
        with one in it (I-7-B2.3)."""
        return scope == "." and self.component(".") or self.file(scope) or self.component(scope)

    def file(self, path: str, version: str | None = None) -> bool:
        row = self._rows.get(path)
        if self.approval is None or row is None or package._why_not(row) is not None:
            return False
        if (version or row["version"]) == inventory.WORKING and not self.approval[
            "with_uncommitted"
        ]:
            return False
        return self.text(path) == path

    def text(self, said: str) -> str | None:
        try:
            return redact_text(said, self._secrets)
        except Unclassifiable:
            return None

    def component(self, name: str) -> bool:
        """A component is named only where a file in it may be given. `.` is the whole
        checkout: named where any file may be (I-7-B1.8, I-7-B2.8)."""
        return any((name == "." or _in(path, name)) and self.file(path) for path in self._rows)

    def drawn_on(self, origin: Any, cited: list[dict[str, Any]]) -> list[list[str]] | str:
        """The files a model's text may have drawn on, or why it is not given."""
        if origin is None:
            return A_PERSONS
        files = [[each["path"], each["version"]] for each in cited]
        for given in self._scopes.get(origin, []):
            # As supplied: a path with the version that call was given, or (from a run
            # that recorded only paths) the version this run has.
            path, version = (given, "") if isinstance(given, str) else given
            files.append(
                [path, version or (self._rows[path]["version"] if path in self._rows else "")]
            )
        if not all(self.file(path, version or None) for path, version in files):
            return NOT_NOW
        return files

    def claim(
        self, claim: dict[str, Any], standing: list[dict[str, Any]] | None = None
    ) -> tuple[dict[str, Any], list[list[str]]]:
        """A claim as it may be given, with what that rests on; or its identity and why not."""
        files = self.drawn_on(self._origins.get(claim["claim"]), claim["citations"])
        statement = None if isinstance(files, str) else self.text(claim["statement"])
        if not isinstance(files, str) and not self.nameable(claim["scope"]):
            files = NOT_NOW  # its scope names what may not be given
        if isinstance(files, str) or statement is None:
            why = files if isinstance(files, str) else UNREDACTABLE
            return {"claim": claim["claim"], "kind": claim["kind"], "withheld": why}, []
        return {
            "claim": claim["claim"], "kind": claim["kind"], "scope": claim["scope"],
            "statement": statement, "asserted_status": claim["asserted_status"],
            "disputed": claim["disputed"],
            # Whether it still holds, and since which snapshot it has been in doubt; never
            # the causes, which name paths (I-8-B3.8).
            "lifecycle": claim.get("lifecycle", "current"),
            **({"impact": {"state": claim["impact"]["state"], "since": claim["impact"].get("since")}}
               if claim.get("impact") else {}),
            # Where each review left it, and whose: never a reviewer's words (I-7-B1.14);
            # and, for one of an earlier snapshot, which (I-8-B3.8).
            "review_standing": [
                {"review": each["review"], "standing": each["standing"], "by": each["by"],
                 # A challenge of the Product Owner's: its identity and state, never its words.
                 **({"challenge": each["challenge"]} if each.get("challenge") else {}),
                 **({"historical": each["historical"]} if each.get("historical") else {})}
                for each in standing or []
            ],
            "citations": [
                {"path": each["path"], "lines": each["lines"], "version": each["version"],
                 "content": each["content"], "relationship": each["relationship"],
                 "file_kind": each["file_kind"],
                 # History: why it no longer holds, and the snapshot it was checked at.
                 **({"stale": each["stale"], "checked_at": {"run": each.get("run"), "commit": each.get("commit")}}
                    if each.get("stale") else {})}
                for each in claim["citations"] if self.in_scope(each["path"])
            ],
            **({"citations_outside_the_scope": outside} if (outside := len(
                [each for each in claim["citations"] if not self.in_scope(each["path"])]
            )) else {}),
        }, files  # fmt: skip


async def rule_of(
    connection: Connection, accepted: dict[str, Any], secrets: tuple[str, ...],
    provider: str = PROVIDER,
) -> Rule:  # fmt: skip
    run = accepted["run_id"]
    rows = await (
        await connection.execute("SELECT * FROM ingest_inventory WHERE run_id = %s", (run,))
    ).fetchall()
    origins = {
        str(each["claim_id"]): each["origin_call"]
        for each in await (
            await connection.execute(
                # A carried claim's author is its own origin, through every refresh (I-8-R1.3).
                "SELECT c.claim_id, coalesce(c.origin_call, p.origin_call) AS origin_call "
                "FROM ingest_claims c JOIN ingest_proposals p USING (proposal_id) WHERE c.run_id = %s",
                (run,),
            )
        ).fetchall()
    }
    # What each authoring call was supplied, at the version of the run it was made on:
    # a call at an earlier snapshot is checked as what it was given then (I-8-R1.3).
    scopes: dict[Any, list[list[str]]] = {}
    calls = sorted({str(each) for each in origins.values() if each is not None})
    for each in await (
        await connection.execute(
            "SELECT f.call_id, f.path, coalesce(i.version, '') AS version FROM ingest_call_files f "
            "JOIN ingest_calls c USING (call_id) LEFT JOIN ingest_inventory i "
            "ON i.run_id = c.run_id AND i.path = f.path WHERE f.given AND f.call_id::text = ANY(%s)",
            (calls,),
        )
    ).fetchall():
        scopes.setdefault(each["call_id"], []).append([each["path"], each["version"]])
    # A call that resolved a refresh's targets drew on what those targets rested on: the
    # files their authors were supplied are its too (I-8-R3.2).
    from relay.ingest import resolutions

    for call in list(scopes) + [uuid.UUID(each) for each in calls if uuid.UUID(each) not in scopes]:
        inherited = [
            each
            for each in await resolutions._origins_of(connection, {str(call)})
            if each != str(call)
        ]
        if not inherited:
            continue
        if resolutions.UNESTABLISHED in inherited:
            # What it rests on cannot be told: no file is given for it, so nothing that
            # rests on it is (I-8-B3.1).
            scopes.setdefault(call, []).append(["", ""])
        for each in await (
            await connection.execute(
                "SELECT f.path, coalesce(i.version, '') AS version FROM ingest_call_files f "
                "JOIN ingest_calls c USING (call_id) LEFT JOIN ingest_inventory i "
                "ON i.run_id = c.run_id AND i.path = f.path WHERE f.given AND f.call_id::text = ANY(%s)",
                (inherited,),
            )
        ).fetchall():
            scopes.setdefault(call, []).append([each["path"], each["version"]])
    approval = await approvals.latest(connection, accepted["project_id"], provider)
    return Rule(approval, [dict(each) for each in rows], origins, scopes, secrets)


def _in(scope: str, component: str) -> bool:
    return scope == component or scope.startswith(component + "/")


def _size(said: Any) -> int:
    """Bytes as given: indented as the tool and the briefing give it, one level down, as
    it is in the context it is part of (I-7-B1.13)."""
    return len(json.dumps({"understanding": said}, indent=2, default=str).encode())


def _summary(each: dict[str, Any]) -> dict[str, Any]:
    return {
        "component": each["component"],
        **{level: each[level]["holds"] for level in LEVELS},
        "requires_human_decision": each["capabilities"]["requires_human_decision"],
        "as": "assessed: see `does_that_still_apply`",
    }


def _behaviour(rule: Rule, behaviour: dict[str, Any], given: dict[str, list[list[str]]]) -> tuple[dict[str, Any], list[list[str]]]:  # fmt: skip
    """A behaviour as it may be given: its parts' words only where every claim under it
    is given and what its author was given may be."""
    under = {claim["claim"] for part in behaviour["parts"] for claim in part["claims"]}
    origin = uuid.UUID(behaviour["call"]) if behaviour["call"] else None
    files = rule.drawn_on(origin, [])
    if not isinstance(files, str) and not rule.nameable(behaviour["component"]):
        files = NOT_NOW
    # Positions start again for each kind: a part is its kind and its position (I-7-B1.7).
    words = {
        (part["kind"], part["position"]): rule.text(part["text"])
        for part in behaviour["parts"] if part.get("text")
    }  # fmt: skip
    why = (
        files if isinstance(files, str)
        else NOT_NOW if not under <= set(given)
        else UNREDACTABLE if None in words.values() else None
    )  # fmt: skip
    said: dict[str, Any] = {
        "behaviour": behaviour["behaviour"], "component": behaviour["component"],
        "parts": [
            {"kind": part["kind"], "position": part["position"], "state": part["state"],
             "claims": [claim["claim"] for claim in part["claims"]],
             "for_investigation": bool(part["differs_from_a_confirmed_rule"]),
             # A decision is its identity and the claim it names: never its words.
             "intended": None if not part.get("intent") else
             {"decision": part["intent"]["decision"], "claim": part["intent"]["claim"]},
             **({} if why else {"text": words.get((part["kind"], part["position"]))})}
            for part in behaviour["parts"]
        ],
        "observed": "nothing: no execution is related to a behaviour",
    }  # fmt: skip
    if why:
        if not rule.nameable(behaviour["component"]):
            said["component"] = None  # its name is what may not be given (I-7-B3.3)
        return {**said, "words_withheld": why}, []
    return said, [*files, *(pair for claim in under for pair in given[claim])]


def _of_component(rule: Rule, content: dict[str, Any], component: dict[str, Any], section: str) -> tuple[list[tuple[Any, list[list[str]]]], dict[str, Any]]:  # fmt: skip
    """The records of one section of a component, each with what it rests on; and what
    the component's first page says of the whole."""
    name = component["component"]
    standing = content.get("review_standing", {})
    claims = [
        rule.claim(each, standing.get(each["claim"])) for each in content["claims"]
        if rule.inside(each["scope"], name)
    ]  # fmt: skip
    # A behaviour may rest on claims scoped elsewhere: each is held to the same rule.
    everywhere = [rule.claim(each) for each in content["claims"]]
    given = {said["claim"]: files for said, files in everywhere if "withheld" not in said}
    behaviours = [
        _behaviour(rule, each, given)
        for each in content["behaviours"]
        if rule.inside(each["component"], name)
    ]
    gates = [
        {"level": level, "gate": gate["gate"],
         # Why a listing gate does not hold names directories: the operator's to read.
         "why_not": "see `relay ingest readiness`" if gate["gate"].startswith("the run listed")
         else rule.text(gate["why_not"] or "")}
        for level in LEVELS for gate in component[level]["gates"] if not gate["holds"]
    ]  # fmt: skip
    blockers: list[dict[str, Any]] = [
        # A question is its identity, what it is about and its state: nobody's words.
        {"blocker": "question", "question": each["question"], "about": each["about"], "state": each["state"]}
        for each in component["held_up_by"]
    ]  # fmt: skip
    blockers += [
        {"blocker": "for investigation", "behaviour": said["behaviour"], "part": f"{part['kind']} {part['position']}"}
        for said, _ in behaviours for part in said["parts"] if part["for_investigation"]
    ]  # fmt: skip
    blockers += [{"blocker": "gate", **each} for each in gates]
    baseline = component["baseline"]
    withheld: dict[str, int] = {}
    for said, _ in claims:
        if "withheld" in said:
            withheld[said["withheld"]] = withheld.get(said["withheld"], 0) + 1
    for said, _ in behaviours:
        if "words_withheld" in said:
            withheld[said["words_withheld"]] = withheld.get(said["words_withheld"], 0) + 1
    by_kind: dict[str, int] = {}
    for each in blockers:
        by_kind[each["blocker"]] = by_kind.get(each["blocker"], 0) + 1
    whole = {
        **_summary(component),
        "capabilities": component["capabilities"],
        "blockers": by_kind,
        "claims": len(claims), "behaviours": len(behaviours),
        "withheld": withheld,
        "contrary_results": len(component["contrary_results"]),
        "sections": list(SECTIONS[1:]),
    }  # fmt: skip
    by_section: dict[str, list[tuple[Any, list[list[str]]]]] = {
        "readiness": [(whole, [])],
        "blockers": [(each, []) for each in blockers],
        "claims": claims,
        "behaviours": behaviours,
        "baseline": [] if baseline is None else [(
            # A command is its identity and what its runner counted: its words are not given.
            {"command": baseline["command"], "failing": baseline["failing"],
             "report": baseline["report"], "executions": baseline["executions"],
             "did_not_qualify": baseline["did_not_qualify"]}, [],
        )],
    }  # fmt: skip
    return by_section[section], whole


async def _bound(connection: Connection, project: str, conversation: uuid.UUID) -> tuple[uuid.UUID | None, dict[str, Any] | None]:  # fmt: skip
    """The conversation's turn under way, and the theory version it reads: the one
    accepted at its first read, whatever is accepted since (I-7-R2.7)."""
    turn = await (
        await connection.execute(
            "SELECT turn_id, theory_id FROM conversation_turns WHERE conversation_id = %s "
            "AND state = 'intended' ORDER BY number DESC LIMIT 1 FOR UPDATE",
            (conversation,),
        )
    ).fetchone()
    if turn is not None and turn["theory_id"] is None:
        # A bound conversation's first turn reads the version it was bound to; an
        # explanation's every turn does (I-9, C-5, C-7).
        bound = await binding_of(connection, conversation)
        number = await (
            await connection.execute(
                "SELECT number FROM conversation_turns WHERE turn_id = %s", (turn["turn_id"],)
            )
        ).fetchone()
        if bound is not None and (bound["kind"] == "explain" or (number and number["number"] == 1)):
            await connection.execute(
                "UPDATE conversation_turns SET theory_id = %s WHERE turn_id = %s",
                (bound["theory_id"], turn["turn_id"]),
            )
            turn = {**dict(turn), "theory_id": bound["theory_id"]}
    if turn is not None and turn["theory_id"] is not None:
        row = await (
            await connection.execute(
                "SELECT * FROM ingest_theories WHERE theory_id = %s", (turn["theory_id"],)
            )
        ).fetchone()
        return turn["turn_id"], dict(row) if row else None
    accepted = await theory.accepted_of(connection, project)
    if turn is not None and accepted is not None:
        await connection.execute(
            "UPDATE conversation_turns SET theory_id = %s WHERE turn_id = %s",
            (accepted["theory_id"], turn["turn_id"]),
        )
    return (None if turn is None else turn["turn_id"]), accepted


async def binding_of(connection: Connection, conversation: uuid.UUID) -> dict[str, Any] | None:
    row = await (
        await connection.execute(
            "SELECT * FROM conversation_bindings WHERE conversation_id = %s", (conversation,)
        )
    ).fetchone()
    return dict(row) if row else None


async def bind_behaviour(pool: Pool, conversation: uuid.UUID, subject: dict[str, Any]) -> None:
    """Bind a conversation, as it is opened, to a behaviour of a selected version."""
    async with pool.connection() as connection:
        await connection.execute(
            "INSERT INTO conversation_bindings (conversation_id, project_id, kind, theory_id, "
            "version, subject) VALUES (%s, %s, 'behaviour', %s, %s, %s)",
            (conversation, subject["project"], subject["theory_id"], subject["version"],
             Jsonb({name: subject[name] for name in ("project", "version", "behaviour")})),
        )  # fmt: skip


async def subject_now(connection: Connection, conversation: uuid.UUID) -> dict[str, Any]:
    """For a session opened for a behaviour (I-9, C-7): which, of which version, and how
    it stands in the version the turn under way reads: the same version, unchanged,
    revised or absent, by its identity in that version's content. The turn is bound to
    its version here, as its first page would bind it, so that what it is told and what
    it reads are of one version (I-9-B2.14). Nothing where the session was not."""
    bound = await binding_of(connection, conversation)
    if bound is None or bound["kind"] != "behaviour":
        return {}
    selected = bound["subject"]
    _, now = await _bound(connection, bound["project_id"], conversation)
    chosen = await (
        await connection.execute(
            "SELECT content FROM ingest_theories WHERE theory_id = %s", (bound["theory_id"],)
        )
    ).fetchone()
    assert chosen is not None

    def parts(content: dict[str, Any] | None) -> Any:
        return next(
            (each["parts"] for each in (content or {}).get("behaviours", [])
             if each["behaviour"] == selected["behaviour"]), None,
        )  # fmt: skip

    if now is None:
        standing = "no theory is accepted now"
    elif now["theory_id"] == bound["theory_id"]:
        standing = "the version selected is the one this turn reads"
    elif parts(now["content"]) is None:
        standing = f"absent from version {now['version']}, which this turn reads"
    elif parts(now["content"]) == parts(chosen["content"]):
        standing = f"unchanged in version {now['version']}, which this turn reads"
    else:
        standing = f"revised in version {now['version']}, which this turn reads"
    return {"started_from_behaviour": {**selected, "now": standing,
            "note": "the first turn reads the version selected; each later turn, the one "
                    "accepted when it begins"}}  # fmt: skip


async def _observed(connection: Connection, turn: uuid.UUID | None, accepted: dict[str, Any]) -> dict[str, Any]:  # fmt: skip
    """Where the trunk is, as this turn observed it at its first read, and stored: every
    later page of the turn compares against that, whatever the trunk does meanwhile."""
    if turn is not None:
        row = await (
            await connection.execute(
                "SELECT observed FROM conversation_turns WHERE turn_id = %s", (turn,)
            )
        ).fetchone()
        if row is not None and row["observed"] is not None:
            return dict(row["observed"])
    project = await (
        await connection.execute(
            "SELECT * FROM projects WHERE project_id = %s", (accepted["project_id"],)
        )
    ).fetchone()
    run = await (
        await connection.execute(
            "SELECT root FROM ingestion_runs WHERE run_id = %s", (accepted["run_id"],)
        )
    ).fetchone()
    assert project is not None and run is not None
    observed = await theory.observe_trunk(dict(project), str(run["root"]))
    if turn is not None:
        await connection.execute(
            "UPDATE conversation_turns SET observed = %s WHERE turn_id = %s",
            (Jsonb(observed), turn),
        )
    return observed


async def supply(
    pool: Pool, project: str, conversation: uuid.UUID, *, component: str | None = None,
    section: str = "readiness", after: int = 0, version: int | None = None,
    limit: int = PAGE, secrets: tuple[str, ...] | None = None,
) -> dict[str, Any]:  # fmt: skip
    """One page of the accepted theory, as it may be given now, recorded as supplied."""
    secrets = known_secrets(os.environ) if secrets is None else secrets
    if section not in SECTIONS:
        raise Refused(f"a section is one of {', '.join(SECTIONS)}")
    async with pool.connection() as connection, connection.transaction():
        turn, accepted = await _bound(connection, project, conversation)
        if accepted is None:
            return {"theory": None, "note": "no theory of this project is accepted: nothing "
                                            "was ingested and published"}  # fmt: skip
        if version is not None and version != accepted["version"]:
            raise Refused(
                f"that continues a reading of version {version}, and this turn reads version "
                f"{accepted['version']}: begin again, without `after`"
            )
        rule = await rule_of(connection, accepted, secrets)
        content = accepted["content"]
        bound = await binding_of(connection, conversation)
        # An explanation reads its components and nothing else: every part of what is
        # sent is held to them (I-9, C-5).
        scope = (
            list((bound or {}).get("components") or [])
            if (bound or {}).get("kind") == "explain"
            else []
        )

        rule.within = scope
        in_scope = rule.in_scope

        observed = await _observed(connection, turn, accepted)
        # As assessed, and whether that still applies: what can be told without asking the
        # remote or the installation is told; the rest is said to be not known here.
        now = await theory.applies_now(
            pool, accepted, observed={"commit": None, "why": "not read for the Interpreter"},
            configuration=None, worker_route_now=None,
        )  # fmt: skip
        head = {
            "theory_version": accepted["version"],
            "readiness_as_assessed_at": content["readiness"]["assessed_at"],
            "does_that_still_apply": {
                **{name: value for name, value in now.items() if name not in ("remote_trunk",)},
                "note": "`maintenance_ready` is as assessed. Whether the trunk, the configuration "
                        "and the worker route are as they were is not read here: `relay ingest "
                        "readiness` reads them",
            },
            "from": {"run": content["run"], "commit": content["snapshot"]["commit"],
                     "generated_at": content["generated_at"]},
            "note": "What Relay holds, with what it rests on. Nothing in it was observed by "
                    "running a behaviour, a reviewer's acceptance verifies nothing, and "
                    "readiness is by component: never of the repository.",
        }  # fmt: skip
        if rule.approval is None:
            # The version, and nothing of what it is of (I-7-B2.3).
            return {"theory_version": accepted["version"],
                    "withheld": "everything: no approval to give this project's source "
                                f"to {PROVIDER} is in force (`relay ingest allow {PROVIDER}`)"}  # fmt: skip
        # Since the theory: from its snapshot to the trunk this turn observed, with a
        # changed path named only where it may be given (I-8-R1.8, I-8-R2.7).
        from relay.ingest import refresh

        live = await refresh.live(connection, accepted, observed.get("commit"), observed.get("why"))
        restricted = set(live.get("restricted_at_head") or [])

        def nameable(path: str, how: str) -> bool:
            # Both ends: the path as the theory's snapshot has it, and where a rename took
            # it, which must not be sensitive at the head (I-8-B1.5).
            if not rule.file(path):
                return False
            names = [path]
            if how.startswith("renamed to "):
                destination = how.removeprefix("renamed to ")
                if destination in restricted:
                    return False
                names.append(destination)
            # A name is text too: one holding what is known to be secret, or one that
            # cannot be classified, is not given (I-8-B2.2).
            return all(rule.text(name) == name for name in names) and path not in restricted

        overlay: dict[str, Any] = {
            "observed_head": live["observed_head"], "state": live["state"], "why": live.get("why"),
            "claims_stale": len(live.get("stale", [])), "claims_of_unknown_impact": len(live.get("unknown", [])),
            "changed": {}, "changed_not_named": 0, "changed_not_shown_for_size": 0,
        }  # fmt: skip
        if scope:
            # Counted within the scope only: what is outside it is one figure.
            in_it = {each["claim"] for each in content["claims"] if in_scope(each["scope"])}
            overlay["claims_stale"] = len([c for c in live.get("stale", []) if c in in_it])
            overlay["claims_of_unknown_impact"] = len(
                [c for c in live.get("unknown", []) if c in in_it]
            )
        for path, how in sorted((live.get("changed") or {}).items()):
            # Both ends of a rename are held to the scope (I-9-B1.4).
            ends = [
                path,
                *([how.removeprefix("renamed to ")] if how.startswith("renamed to ") else []),
            ]
            if (scope and not all(in_scope(end) for end in ends)) or not nameable(path, how):
                overlay["changed_not_named"] += 1
            elif _size({**overlay, "changed": {**overlay["changed"], path: how}}) > limit // 4:
                # The overlay takes at most a quarter of a page: what it cannot name is
                # counted, and the records have the rest (I-8-B1.5).
                overlay["changed_not_shown_for_size"] += 1
            else:
                overlay["changed"][path] = how
        head["since_accepted"] = overlay
        every = content["readiness"]["components"]
        named = [
            each for each in every
            if rule.component(each["component"]) and (not scope or each["component"] in scope)
        ]  # fmt: skip
        files: list[list[str]] = []
        records: list[tuple[Any, list[list[str]]]]
        if component is None:
            records = [(_summary(each), []) for each in named]
            inside_scope = [each for each in content["claims"] if in_scope(each["scope"])]
            head |= {
                "counts": {"components": len(every) if not scope else len(named),
                           "claims": len(inside_scope),
                           "behaviours": len([b for b in content["behaviours"] if in_scope(b["component"])]),
                           "questions": len(content["questions"]) if not scope else None},
                **({"outside_the_scope": len(content["claims"]) - len(inside_scope)} if scope else {}),
                "components_not_named": len(every) - len(named),
                "ask": "`understanding` with `component` for one of them, and then with a "
                       f"`section`: {', '.join(SECTIONS[1:])}",
            }  # fmt: skip
        else:
            if scope and component not in scope:
                raise Refused(f"{component!r} is outside what this explanation may read")
            found = [each for each in named if each["component"] == component]
            if not found:
                raise Refused(f"the theory has no component {component!r} that can be named")
            records, _ = _of_component(rule, content, found[0], section)
            head |= {"component": component, "section": section}
        page: list[Any] = []
        position = after
        for said, rests_on in records[after:]:
            # Too large only where it cannot be given on a page of its own (I-7-B3.9).
            alone = {**head, "records": [said], "more": len(records),
                     "next": {"after": len(records), "version": accepted["version"],
                              "component": component, "section": section}}  # fmt: skip
            if _size(alone) > limit:
                said = {
                    name: said[name] for name in ("claim", "behaviour", "component") if name in said
                }
                said["too_large"] = "this record alone is too large to give"
                rests_on = []
            # With the continuation it would carry, at its largest.
            ending = {
                "more": len(records),
                "next": {
                    "after": len(records),
                    "version": accepted["version"],
                    "component": component,
                    "section": section,
                },
            }
            if page and _size({**head, "records": [*page, said], **ending}) > limit:
                break
            page.append(said)
            files += rests_on
            position += 1
        more = len(records) - position
        whole = {
            **head, "records": page, "more": more,
            "next": None if not more else {"after": position, "version": accepted["version"],
                                           **({} if component is None else {"component": component, "section": section})},
        }  # fmt: skip
        unique = sorted({(path, version or "") for path, version in files})
        components = sorted({component} if component else {each["component"] for each in page})
        await connection.execute(
            "INSERT INTO conversation_theory_supplies (supply_id, conversation_id, turn_id, "
            "project_id, theory_id, version, components, files, approval_revision, observed) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (uuid.uuid7(), conversation, turn, project, accepted["theory_id"], accepted["version"],
             Jsonb(components), Jsonb([list(each) for each in unique]), rule.approval["revision"], Jsonb(observed)),
        )  # fmt: skip
        # What this response includes: each claim whose complete record is in it (I-9, C-5).
        await connection.execute(
            "INSERT INTO conversation_inclusions (inclusion_id, conversation_id, turn_id, what, "
            "claims) VALUES (%s, %s, %s, 'page', %s)",
            (uuid.uuid7(), conversation, turn,
             Jsonb(sorted({each["claim"] for each in page
                           if isinstance(each, dict) and "claim" in each and "statement" in each}))),
        )  # fmt: skip
    return whole


async def drawn_on(connection: Connection, conversation: uuid.UUID, components: list[str] | None = None) -> dict[str, Any] | None:  # fmt: skip
    """What a text written now in a conversation drew on: the version its turn reads,
    and everything the conversation has been supplied, in whichever turn (I-7-R3.7).
    None where it has been supplied nothing."""
    supplies = await (
        await connection.execute(
            "SELECT supply_id, version, components FROM conversation_theory_supplies "
            "WHERE conversation_id = %s ORDER BY supplied_at",
            (conversation,),
        )
    ).fetchall()
    if not supplies:
        return None
    turn = await (
        await connection.execute(
            "SELECT t.theory_id, i.version FROM conversation_turns t JOIN ingest_theories i "
            "USING (theory_id) WHERE t.conversation_id = %s AND t.state = 'intended' "
            "ORDER BY t.number DESC LIMIT 1",
            (conversation,),
        )
    ).fetchone()
    return {
        "this_turn_read": None if turn is None else {"theory": str(turn["theory_id"]), "version": turn["version"]},
        "versions": sorted({each["version"] for each in supplies}),
        "components": components or sorted({name for each in supplies for name in each["components"]}),
        "supplies": [str(each["supply_id"]) for each in supplies],
    }  # fmt: skip


async def may_be_given(
    connection: Connection, supplies: list[str], secrets: tuple[str, ...] | None = None,
    rules: dict[Any, Rule] | None = None,
) -> bool:  # fmt: skip
    """Whether everything these supplies gave may be given now: an approval is in force,
    each component they named can still be named, and each file their words rested on
    may still be given."""
    secrets = known_secrets(os.environ) if secrets is None else secrets
    rows = await (
        await connection.execute(
            "SELECT t.*, s.components AS named, s.files AS rested_on FROM conversation_theory_supplies s "
            "JOIN ingest_theories t USING (theory_id) WHERE s.supply_id::text = ANY(%s)",
            (list(supplies),),
        )
    ).fetchall()
    if len(rows) != len(set(supplies)):
        return False  # a supply that is not on record establishes nothing
    rules = {} if rules is None else rules
    for row in rows:
        if row["theory_id"] not in rules:
            rules[row["theory_id"]] = await rule_of(connection, dict(row), secrets)
        rule = rules[row["theory_id"]]
        if rule.approval is None:
            return False
        if not all(rule.component(each) for each in row["named"]):
            return False
        if not all(rule.file(path, version or None) for path, version in row["rested_on"]):
            return False
    return True


async def inherit(connection: Connection, conversation: uuid.UUID, supplies: list[str]) -> None:
    """A conversation given a text that drew on theory has, by that, been supplied what
    the text drew on: recorded as its own supplies, to be held to the approval as its
    own are, whenever it is (I-7-B1.2)."""
    turn = await (
        await connection.execute(
            "SELECT turn_id FROM conversation_turns WHERE conversation_id = %s "
            "AND state = 'intended' ORDER BY number DESC LIMIT 1",
            (conversation,),
        )
    ).fetchone()
    await connection.execute(
        "INSERT INTO conversation_theory_supplies (supply_id, conversation_id, turn_id, project_id, "
        "theory_id, version, components, files, approval_revision) "
        "SELECT gen_random_uuid(), %s, %s, s.project_id, s.theory_id, s.version, s.components, "
        "s.files, s.approval_revision FROM conversation_theory_supplies s "
        "WHERE s.supply_id::text = ANY(%s) AND NOT EXISTS (SELECT 1 FROM "
        "conversation_theory_supplies c WHERE c.conversation_id = %s AND c.theory_id = s.theory_id "
        "AND c.components = s.components AND c.files = s.files)",
        (conversation, None if turn is None else turn["turn_id"], list(supplies), conversation),
    )


async def of_conversation(connection: Connection, conversation: uuid.UUID) -> list[dict[str, Any]]:
    rows = await (
        await connection.execute(
            "SELECT s.supply_id, t.number FROM conversation_theory_supplies s "
            "LEFT JOIN conversation_turns t USING (turn_id) WHERE s.conversation_id = %s",
            (conversation,),
        )
    ).fetchall()
    return [{"supply": str(each["supply_id"]), "turn": each["number"] or 0} for each in rows]
