"""The Product Owner's conversation with Relay (PO-3), as Relay records it.

A conversation is Relay's, not the provider's. Each turn is a paid call with an identity
of its own, recorded with the person's words before it is made and settled once (3C-3.6).
What the Interpreter works out is kept as versions of an analysis and as notes of
questions it means to ask (3C-2.9); the person's own words are kept against the note
they answered (3C-3.7). None of it decides anything. A session that is closed, or whose
provider session is lost, leaves all of it: `context` is what a new one is given (3C-3.8).
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from psycopg.types.json import Jsonb

from relay.application import budgets
from relay.application.closure import lock_gate
from relay.application.exchanges import reviews_under_way
from relay.application.inbox import items_in
from relay.persistence.database import Pool

ROLE = "interpreter"
WRITTEN_BY = "written by a model, not by the Product Owner"


class TurnRefused(Exception):
    """No turn is made now, and why: nothing was recorded or called."""


class NotThisConversation(LookupError):
    """What was named is not there, or is another project's."""


@dataclass(frozen=True)
class Turn:
    turn_id: uuid.UUID
    number: int


async def open_conversation(pool: Pool, project_id: str) -> uuid.UUID:
    conversation = uuid.uuid7()
    async with pool.connection() as connection:
        await connection.execute(
            "INSERT INTO conversations (conversation_id, project_id) VALUES (%s, %s)",
            (conversation, project_id),
        )
    return conversation


async def close_conversation(pool: Pool, conversation: uuid.UUID) -> None:
    async with pool.connection() as connection:
        await connection.execute(
            "UPDATE conversations SET closed_at = clock_timestamp() "
            "WHERE conversation_id = %s AND closed_at IS NULL",
            (conversation,),
        )


async def provider_session_of(pool: Pool, conversation: uuid.UUID) -> uuid.UUID | None:
    async with pool.connection() as connection:
        row = await (
            await connection.execute(
                "SELECT provider_session FROM conversations WHERE conversation_id = %s",
                (conversation,),
            )
        ).fetchone()
    if row is None:
        raise NotThisConversation(f"there is no conversation {conversation}")
    return row["provider_session"]  # type: ignore[no-any-return]


async def begin_turn(
    pool: Pool, conversation: uuid.UUID, said: str, model: str, gives_up_after: float = 1860.0
) -> Turn:
    """Record a turn before its call is made: the person's words, as typed, and the call's
    own fresh identity. Whatever happens to the call, what the person said is on record.
    `gives_up_after` is how long, in seconds, its host allows the call and its settling:
    past that, a turn still open is one nobody knows the end of."""
    turn = uuid.uuid7()
    async with pool.connection() as connection, connection.transaction():
        known = await (
            await connection.execute(
                "SELECT project_id FROM conversations WHERE conversation_id = %s",
                (conversation,),
            )
        ).fetchone()
        if known is None:
            raise NotThisConversation(f"there is no conversation {conversation}")
        # A turn is a call, and draws on the project's budget as a worker's does: under
        # the project's gate lock, taken first, so that the turn that uses the last of
        # it and a story's release are in one order (S6-1.4, S6-2.1).
        await lock_gate(connection, known["project_id"], exclusive=True)
        of = await (
            await connection.execute(
                "SELECT project_id FROM conversations WHERE conversation_id = %s FOR UPDATE",
                (conversation,),
            )
        ).fetchone()
        assert of is not None
        explaining = await (
            await connection.execute(
                "SELECT approval_revision FROM conversation_bindings WHERE conversation_id = %s "
                "AND kind = 'explain'",
                (conversation,),
            )
        ).fetchone()
        if explaining is not None:
            # An explanation's briefing was prepared under one revision of the approval
            # for Claude: its turn is admitted only while that one is in force (I-9-B2.3).
            standing = await (
                await connection.execute(
                    "SELECT revision, standing = 'in_force' AND until > clock_timestamp() "
                    "AS in_force FROM ingest_source_approvals WHERE project_id = %s AND "
                    "provider = 'claude' ORDER BY revision DESC LIMIT 1 FOR SHARE",
                    (of["project_id"],),
                )
            ).fetchone()
            if (
                standing is None
                or not standing["in_force"]
                or standing["revision"] != explaining["approval_revision"]
            ):
                raise TurnRefused(
                    "the approval for claude has changed since this explanation was prepared: "
                    "nothing was sent"
                )
        used_up = await budgets.exhausted_for(connection, of["project_id"], None, None)
        if used_up is not None:
            raise TurnRefused(
                f"{used_up}: no turn is made until it is raised (`relay inbox`, then "
                "`relay budget raise <item> --calls N`, or `relay budget set --whole-project "
                "--calls N`: limits not named stay as they are)"
            )
        row = await (
            await connection.execute(
                "INSERT INTO conversation_turns (turn_id, conversation_id, project_id, number, "
                "said, model, gives_up_at) SELECT %s, %s, %s, coalesce(max(number), 0) + 1, "
                "%s, %s, clock_timestamp() + make_interval(secs => %s) "
                "FROM conversation_turns WHERE conversation_id = %s RETURNING number",
                (turn, conversation, of["project_id"], said, model, gives_up_after, conversation),
            )
        ).fetchone()
        assert row is not None
        await budgets.draw(connection, of["project_id"], None, None, turn)
    return Turn(turn, int(row["number"]))


async def settle_turn(
    pool: Pool,
    turn: uuid.UUID,
    state: str,
    *,
    reply: str | None = None,
    reason: str | None = None,
    continued: bool | None = None,
    provider_session: uuid.UUID | None = None,
    usage: Sequence[dict[str, Any]] | None = None,
    provider_cost_usd: Decimal | None = None,
    estimated_cost_usd: Decimal | None = None,
    price_table: str | None = None,
    envelope: dict[str, Any] | None = None,
) -> bool:
    """Settle a turn, once: a turn that is settled already is left as it was settled.
    A turn whose result named its provider session leaves that with the conversation for
    the next turn to continue, however the turn went: a session that turns out not to be
    there is found out when it is next asked for, and a new one made."""
    async with pool.connection() as connection, connection.transaction():
        whose = await (
            await connection.execute(
                "SELECT project_id FROM conversation_turns WHERE turn_id = %s", (turn,)
            )
        ).fetchone()
        if whose is not None:
            # Its use may take the project's budget to a limit: established in the
            # order every stop is (S6-2.1).
            await lock_gate(connection, whose["project_id"], exclusive=True)
        settled = await (
            await connection.execute(
                "UPDATE conversation_turns SET state = %s, reply = %s, reason = %s, "
                "continued = %s, provider_session = %s, usage = %s, provider_cost_usd = %s, "
                "estimated_cost_usd = %s, price_table = %s, envelope = %s, "
                "ended_at = clock_timestamp() WHERE turn_id = %s AND (state = 'intended' "
                # Given up on, and now known after all: a definite result that arrives
                # late replaces "nobody knows". Nothing replaces a definite result.
                "OR (state = 'uncertain' AND reason = %s "
                # That it was never launched is as definite as that it ended.
                "AND %s IN ('applied', 'errored', 'not_started'))) "
                "RETURNING conversation_id",
                (
                    state,
                    reply,
                    reason,
                    continued,
                    provider_session,
                    Jsonb(list(usage)) if usage is not None else None,
                    provider_cost_usd,
                    estimated_cost_usd,
                    price_table,
                    Jsonb(envelope) if envelope is not None else None,
                    turn,
                    LEFT_OPEN,
                    state,
                ),
            )
        ).fetchone()
        if settled is None:
            return False
        if state != "uncertain":
            # What the turn used, added once to the budget it drew on when it began. A
            # turn already admitted finishes whatever this stops: the stop refuses the
            # next (S6-2.4).
            await budgets.settle(
                connection,
                turn,
                budgets.use_of(
                    usage,
                    provider_cost_usd,
                    estimated_cost_usd,
                    never_started=state == "not_started",
                ),
            )
        if provider_session is not None:
            await connection.execute(
                "UPDATE conversations SET provider_session = %s WHERE conversation_id = %s",
                (provider_session, settled["conversation_id"]),
            )
    return True


LEFT_OPEN = "the session ended before this turn was settled"

# A turn as it stands now, for whoever reads it: one still open past its own deadline is
# one nobody knows the end of, whether or not anything has written that down yet.
STATE_NOW = (
    "CASE WHEN state = 'intended' AND gives_up_at IS NOT NULL "
    "AND gives_up_at < clock_timestamp() THEN 'uncertain' ELSE state END"
)


async def give_up_on_turns_left_open(pool: Pool, project_id: str) -> int:
    """Write down what a reader already sees: a turn still open past its own deadline was
    left by a host that died, and nobody knows how its call ended."""
    async with pool.connection() as connection:
        swept = await connection.execute(
            "UPDATE conversation_turns SET state = 'uncertain', ended_at = clock_timestamp(), "
            "reason = %s WHERE project_id = %s AND state = 'intended' "
            "AND gives_up_at < clock_timestamp()",
            (LEFT_OPEN, project_id),
        )
    return swept.rowcount


async def _feature_of(connection: Any, project_id: str, feature_id: str | None) -> None:
    if feature_id is None:
        return
    there = await (
        await connection.execute(
            "SELECT 1 FROM features WHERE project_id = %s AND feature_id = %s",
            (project_id, feature_id),
        )
    ).fetchone()
    if there is None:
        raise NotThisConversation(f"there is no feature {feature_id!r} in {project_id}")


async def record_analysis(
    pool: Pool,
    conversation: uuid.UUID,
    text: str,
    feature_id: str | None = None,
    components: list[str] | None = None,
) -> int:
    """A new version of the Interpreter's analysis. It decides nothing. Recorded with
    what its conversation had been supplied of the project's theory by then, and the
    components it says it is about (I-7-R2.7, I-7-R3.7)."""
    from relay.ingest import understanding

    if not text.strip():
        raise ValueError("an analysis says something")
    async with pool.connection() as connection, connection.transaction():
        of = await _project_of(connection, conversation)
        # One at a time for a project: two sessions recording at once are each given a
        # version of their own, and neither is refused the other's.
        await connection.execute("SELECT 1 FROM projects WHERE project_id = %s FOR UPDATE", (of,))
        await _feature_of(connection, of, feature_id)
        # The behaviour the session was opened for, whatever was supplied of it (I-9, C-7).
        bound = await understanding.binding_of(connection, conversation)
        subject = (bound or {}).get("subject") if (bound or {}).get("kind") == "behaviour" else None
        row = await (
            await connection.execute(
                "INSERT INTO analyses (project_id, version, feature_id, text, conversation_id, "
                "drew_on, subject) SELECT %s, coalesce(max(version), 0) + 1, %s, %s, %s, %s, %s "
                "FROM analyses WHERE project_id = %s RETURNING version",
                (
                    of,
                    feature_id,
                    text.strip(),
                    conversation,
                    _json(await understanding.drawn_on(connection, conversation, components)),
                    _json(subject),
                    of,
                ),
            )
        ).fetchone()
    assert row is not None
    return int(row["version"])


async def analysis_of(pool: Pool, project_id: str, version: int) -> dict[str, Any] | None:
    async with pool.connection() as connection:
        row = await (
            await connection.execute(
                "SELECT version, feature_id, text, recorded_at, drew_on, subject FROM analyses "
                "WHERE project_id = %s AND version = %s",
                (project_id, version),
            )
        ).fetchone()
    return dict(row) if row else None


async def note_question(
    pool: Pool, conversation: uuid.UUID, text: str, feature_id: str | None = None
) -> uuid.UUID:
    """A question the Interpreter means to put to the person. Not a workflow question."""
    from relay.ingest import understanding

    if not text.strip():
        raise ValueError("a note of a question has the question in it")
    note = uuid.uuid7()
    async with pool.connection() as connection, connection.transaction():
        of = await _project_of(connection, conversation)
        await _feature_of(connection, of, feature_id)
        await connection.execute(
            "INSERT INTO notes (note_id, project_id, feature_id, text, conversation_id, drew_on) "
            "VALUES (%s, %s, %s, %s, %s, %s)",
            (
                note,
                of,
                feature_id,
                text.strip(),
                conversation,
                _json(await understanding.drawn_on(connection, conversation)),
            ),
        )
    return note


_IDENTITY = re.compile(r"[0-9a-f]{8}(-[0-9a-f-]{0,27})?")


def _named(given: str, what: str) -> str:
    """An identity, or the start of one: its first eight characters at the least, and
    nothing that is not part of an identity. Nothing is chosen by an empty name, or by
    one that is a pattern."""
    name = given.strip().lower()
    if not _IDENTITY.fullmatch(name):
        raise NotThisConversation(
            f"{given!r} does not name a {what}: give its identity as `context` lists it, "
            "or at least its first eight characters"
        )
    return name


async def note_answered(
    pool: Pool, conversation: uuid.UUID, note: str, said_in: str | None = None
) -> str:
    """The Interpreter says which note the person answered, and in which turn: the turn
    being made, unless it names an earlier one that `context` listed beside the note.
    What is recorded against the note is what the person typed in that turn, as typed:
    the model names the note and the turn, and has no say in the words. Returns them."""
    note, said_in = _named(note, "note"), None if said_in is None else _named(said_in, "turn")
    async with pool.connection() as connection, connection.transaction():
        of = await _project_of(connection, conversation)
        found = await (
            await connection.execute(
                "SELECT note_id, answered_in, noted_at FROM notes WHERE project_id = %s "
                "AND note_id::text LIKE %s || '%%' FOR UPDATE",
                (of, note),
            )
        ).fetchall()
        if len(found) != 1:
            raise NotThisConversation(
                f"no one note of {of} is {note!r}: `context` lists them with their identities"
            )
        if found[0]["answered_in"] is not None:
            raise NotThisConversation(f"the note {note!r} has its answer already")
        if said_in is None:
            turns = await (
                await connection.execute(
                    "SELECT turn_id, said, started_at FROM conversation_turns "
                    "WHERE conversation_id = %s ORDER BY number DESC LIMIT 1",
                    (conversation,),
                )
            ).fetchall()
            if not turns:
                raise NotThisConversation("nothing has been said in this conversation yet")
        else:
            # A turn of this project, typed after the note was made: one of those
            # `context` lists beside it, in this conversation or an earlier one.
            turns = await (
                await connection.execute(
                    "SELECT turn_id, said, started_at FROM conversation_turns "
                    "WHERE project_id = %s AND turn_id::text LIKE %s || '%%'",
                    (of, said_in),
                )
            ).fetchall()
            if len(turns) != 1:
                raise NotThisConversation(
                    f"no one turn of {of} is {said_in!r}: `context` lists what the "
                    "person has said since each open note, with the turn it was said in"
                )
        [turn] = turns
        if turn["started_at"] <= found[0]["noted_at"]:
            # By either route: what was typed before the question was thought of is
            # what prompted it, and answers nothing. The note stays open until the
            # person says something more.
            raise NotThisConversation(
                "the person has said nothing since that note was made: it is answered by "
                "something they say after it"
            )
        await connection.execute(
            "UPDATE notes SET answered_in = %s, answer = %s, answered_at = clock_timestamp() "
            "WHERE note_id = %s",
            (turn["turn_id"], turn["said"], found[0]["note_id"]),
        )
    return str(turn["said"])


def _json(value: Any) -> Any:
    from psycopg.types.json import Jsonb

    return None if value is None else Jsonb(value)


async def held(pool: Pool, project_id: str, conversation: uuid.UUID, value: Any) -> Any:
    """Whatever the Interpreter is about to be given, held to the approval as it is now,
    by the record each field is of, never by its words (I-7-B2.2, I-7-B3.4):

    - a feature's `problem`, by that feature's own record, named beside it (`feature`,
      `feature_id`, or an event's subject);
    - what a confirmation carried (`said`, beside its `request_id`), by the record of the
      action the Interpreter prepared and the Product Owner confirmed (I-7-B3.1). One
      prepared before such records were kept is withheld (I-7-B3.2).

    Each is withheld where what it drew on may no longer be given, and recorded as given
    to this conversation where it may (I-7-B1.1, I-7-B1.2). Analyses, notes and actions
    still waiting are given only by `context`, which holds each by its own record."""
    from relay.ingest import understanding
    from relay.session.server import THE_INTERPRETER

    unknown = ["(not recorded)"]
    async with pool.connection() as connection, connection.transaction():
        features = {
            each["feature_id"]: (each["problem"], each["drew_on"]["supplies"])
            for each in await (
                await connection.execute(
                    "SELECT feature_id, problem, drew_on FROM features WHERE project_id = %s "
                    "AND drew_on IS NOT NULL",
                    (project_id,),
                )
            ).fetchall()
        }
        confirmed = {
            each["consumed_by"]: unknown if each["drew_on"] is None else each["drew_on"]["supplies"]
            for each in await (
                await connection.execute(
                    "SELECT consumed_by, drew_on FROM prepared_actions WHERE project_id = %s "
                    "AND prepared_by = %s AND consumed_by IS NOT NULL",
                    (project_id, THE_INTERPRETER),
                )
            ).fetchall()
        }
        if not features and not confirmed:
            return value
        rules: dict[Any, Any] = {}
        verdicts: dict[str, bool] = {}

        async def may(supplies: list[str]) -> bool:
            key = ",".join(supplies)
            if key not in verdicts:
                verdicts[key] = supplies != unknown and await understanding.may_be_given(
                    connection, supplies, rules=rules
                )
                if verdicts[key]:
                    await understanding.inherit(connection, conversation, supplies)
            return verdicts[key]

        async def walk(each: Any, feature: Any) -> Any:
            if isinstance(each, list | tuple):
                return [await walk(inner, feature) for inner in each]
            if not isinstance(each, dict):
                return each
            if isinstance(each.get("event"), str) and each["event"].startswith("feature."):
                feature = each.get("subject")
            feature = each.get("feature", each.get("feature_id", feature))
            out: dict[str, Any] = {}
            for name, inner in each.items():
                if name == "problem" and isinstance(inner, str):
                    if feature is not None:
                        # Named beside it: that feature's record governs it, and only that
                        # (I-7-B3.4). One with no record of theory is the person's own.
                        governing = (
                            [features[feature][1]]
                            if feature in features and features[feature][0] == inner
                            else []
                        )
                    else:
                        # Not named: every feature with these words governs it.
                        governing = [
                            supplies for problem, supplies in features.values() if problem == inner
                        ]
                    allowed = True
                    for supplies in governing:
                        allowed = await may(supplies) and allowed
                    out[name] = inner if allowed else understanding.WITHHELD
                elif name == "said" and each.get("request_id") in confirmed:
                    allowed = await may(confirmed[each["request_id"]])
                    out[name] = inner if allowed else understanding.WITHHELD
                else:
                    out[name] = await walk(inner, feature)
            return out

        return await walk(value, None)


async def withheld_from(pool: Pool, conversation: uuid.UUID) -> int | None:
    """The first turn of a conversation in which it was supplied something of the
    project's theory that may not be given now; None where there is none. From that
    turn on, what the Interpreter said may have drawn on it (I-7-R2.6, I-7-R3.7)."""
    from relay.ingest import understanding

    async with pool.connection() as connection:
        supplied = await understanding.of_conversation(connection, conversation)
        rules: dict[Any, Any] = {}
        refused = [
            each["turn"]
            for each in supplied
            if not await understanding.may_be_given(connection, [each["supply"]], rules=rules)
        ]
    return min(refused) if refused else None


async def turns_before(
    pool: Pool, conversation: uuid.UUID, number: int, at_most: int = 30
) -> list[dict[str, Any]]:
    """What was said in a conversation before one of its turns, both sides, as Relay has
    it: the last `at_most` of them, oldest first. A reply made once the conversation
    had been supplied what may not be given now is not replayed: its place says so."""
    from relay.ingest import understanding

    since = await withheld_from(pool, conversation)
    async with pool.connection() as connection:
        rows = await (
            await connection.execute(
                f"SELECT number, said, reply, {STATE_NOW} AS state FROM conversation_turns "
                "WHERE conversation_id = %s AND number < %s ORDER BY number DESC LIMIT %s",
                (conversation, number, at_most),
            )
        ).fetchall()
    return [
        {
            "turn": each["number"],
            "the_product_owner_said": each["said"],
            **(
                {"the_interpreters_reply_is": understanding.WITHHELD}
                if each["reply"] is not None and since is not None and each["number"] >= since
                else {"the_interpreter_replied": each["reply"]}
                if each["reply"] is not None
                else {"no_reply_is_on_record": f"the turn is {each['state']}"}
            ),
        }
        for each in reversed(rows)
    ]


async def _project_of(connection: Any, conversation: uuid.UUID) -> str:
    row = await (
        await connection.execute(
            "SELECT project_id FROM conversations WHERE conversation_id = %s", (conversation,)
        )
    ).fetchone()
    if row is None:
        raise NotThisConversation(f"there is no conversation {conversation}")
    return str(row["project_id"])


async def context(
    pool: Pool, project_id: str, conversation: uuid.UUID | None = None
) -> dict[str, Any]:
    """What a session needs to carry on, from Relay's record and from nothing that was only
    in an earlier session's transcript (3C-1.11, 3C-2.9, 3C-3.7). For a conversation, it
    has what Relay understands of the project too, as it may be given now; and a text
    that drew on what may no longer be given is its identity, and that it is withheld."""
    from relay.cli.reading import item_facts
    from relay.ingest import understanding

    async with pool.connection() as connection, connection.transaction():
        await connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        features = await (
            await connection.execute(
                "SELECT feature_id, problem, state, closed_by, drew_on FROM features "
                "WHERE project_id = %s ORDER BY feature_id",
                (project_id,),
            )
        ).fetchall()
        decisions = await (
            await connection.execute(
                "SELECT d.feature_id, d.scope_story, d.number, d.source, d.text FROM decisions d "
                "WHERE d.project_id = %s AND NOT EXISTS "
                "(SELECT 1 FROM decisions n WHERE n.replaces = d.decision_id) "
                "ORDER BY d.feature_id, d.number",
                (project_id,),
            )
        ).fetchall()
        questions = await (
            await connection.execute(
                "SELECT question_id, feature_id, scope_story, asked_by, text, why FROM questions "
                "WHERE project_id = %s AND state = 'open' ORDER BY asked_at",
                (project_id,),
            )
        ).fetchall()
        waiting = await items_in(connection, project_id)
        reviews = await reviews_under_way(connection, project_id)
        prepared = await (
            await connection.execute(
                "SELECT code, verb, target, said, reason, why, prepared_by, prepared_at, drew_on, "
                "expires_at, consumed_by FROM prepared_actions p WHERE project_id = %s "
                "AND ended IS NULL AND ("
                # Waiting to be confirmed, and still good.
                "(consumed_by IS NULL AND expires_at > now()) OR "
                # Or taken by a confirmation that then decided nothing: the command died
                # between the two. Its code is still the way to finish it, as `relay
                # confirm` holds, however long ago it was prepared.
                "(consumed_by IS NOT NULL AND NOT EXISTS (SELECT 1 FROM human_actions h "
                "WHERE h.request_id = p.consumed_by))) ORDER BY prepared_at",
                (project_id,),
            )
        ).fetchall()
        analysis = await (
            await connection.execute(
                "SELECT version, feature_id, text, recorded_at, drew_on FROM analyses "
                "WHERE project_id = %s ORDER BY version DESC LIMIT 1",
                (project_id,),
            )
        ).fetchone()
        notes = await (
            await connection.execute(
                "SELECT n.note_id, n.feature_id, n.text, n.noted_at, n.answer, n.answered_at, "
                "n.drew_on, "
                # What the person has typed since an open note was made: theirs, on
                # record before any call, whether or not a model got to read it.
                "(SELECT coalesce(jsonb_agg(jsonb_build_object('turn', t.turn_id, "
                "'said', t.said) ORDER BY t.started_at), '[]'::jsonb) "
                "FROM conversation_turns t WHERE t.project_id = n.project_id "
                "AND t.started_at > n.noted_at) AS said_since "
                "FROM notes n WHERE n.project_id = %s ORDER BY n.noted_at",
                (project_id,),
            )
        ).fetchall()
    # Held to the approval as it is now, whatever it was when each was written.
    kept: dict[str, bool] = {}
    async with pool.connection() as connection:
        accepted_now = await (
            await connection.execute(
                "SELECT t.version FROM ingest_accepted_theory a JOIN ingest_theories t "
                "USING (theory_id) WHERE a.project_id = %s",
                (project_id,),
            )
        ).fetchone()

        async def given(text: Any, drew_on: Any) -> Any:
            """A text the Interpreter wrote, as it may be given now; given, it is
            supplied again, to this conversation (I-7-B1.2)."""
            if not drew_on or text is None:
                return text
            key = ",".join(drew_on["supplies"])
            if key not in kept:
                kept[key] = await understanding.may_be_given(connection, drew_on["supplies"])
                if kept[key] and conversation is not None:
                    await understanding.inherit(connection, conversation, drew_on["supplies"])
            return text if kept[key] else understanding.WITHHELD

        problems = {
            each["feature_id"]: await given(each["problem"], each["drew_on"]) for each in features
        }
        analysis_text = (
            None if analysis is None else await given(analysis["text"], analysis["drew_on"])
        )
        note_texts = {each["note_id"]: await given(each["text"], each["drew_on"]) for each in notes}
        # What the Interpreter prepared is its words too (I-7-B2.1).
        from relay.session.server import THE_INTERPRETER

        # One the Interpreter prepared before what it drew on was recorded: not known,
        # and so withheld (I-7-B3.2).
        prepared_words = {
            each["code"]: {
                name: understanding.WITHHELD
                if each["prepared_by"] == THE_INTERPRETER and each["drew_on"] is None
                and each[name] is not None
                else await given(each[name], each["drew_on"])
                for name in ("said", "reason", "why")
            }
            for each in prepared
        }  # fmt: skip
    understood = (
        {} if conversation is None
        else {"understanding": await understanding.supply(
            pool, project_id, conversation, limit=understanding.BRIEFING)}
    )  # fmt: skip
    subject: dict[str, Any] = {}
    if conversation is not None:
        async with pool.connection() as connection, connection.transaction():
            subject = await understanding.subject_now(connection, conversation)
    return {
        "project": project_id,
        **understood,
        **subject,
        # Each roadmap review under way, with whose turn it is (slice 4).
        "reviews": reviews,
        "features": [
            {
                "feature": each["feature_id"],
                # As `relay status` gives it: a paused feature is paused, whatever it
                # was doing when it was paused.
                "state": each["closed_by"] or each["state"],
                "problem": problems[each["feature_id"]],
                # The theory its problem was written from, where it was (I-7.8).
                **(
                    {}
                    if not each["drew_on"] or problems[each["feature_id"]] == understanding.WITHHELD
                    else {
                        "started_from_theory_versions": each["drew_on"]["versions"],
                        "components": each["drew_on"]["components"],
                        "a_newer_theory_is_accepted": bool(
                            accepted_now
                            and accepted_now["version"] > max(each["drew_on"]["versions"])
                        ),
                    }
                ),
            }
            for each in features
        ],
        "decisions_in_force": [
            {
                "feature": each["feature_id"],
                "story": each["scope_story"] or None,
                "decision": f"D{each['number']}",
                "made_by": "the Product Owner" if each["source"] == "product_owner" else "a model",
                "text": each["text"],
            }
            for each in decisions
        ],
        "open_questions": [
            {
                "question": str(each["question_id"]),
                "feature": each["feature_id"],
                "story": each["scope_story"] or None,
                "asked_by": each["asked_by"],
                "text": each["text"],
                "why": each["why"],
            }
            for each in questions
        ],
        "waiting_for_the_product_owner": [item_facts(each) for each in waiting],
        "prepared_and_not_confirmed": [
            {
                "code": each["code"],
                "action": each["verb"],
                "of": each["target"],
                "text": prepared_words[each["code"]]["said"],
                "reason": prepared_words[each["code"]]["reason"],
                "why": prepared_words[each["code"]]["why"],
                "prepared_by": each["prepared_by"],
                "state": (
                    "waiting to be confirmed"
                    if each["consumed_by"] is None
                    else "a confirmation of it was begun and decided nothing: "
                    f"`relay confirm {each['code']}` again finishes it"
                ),
                "prepared_at": each["prepared_at"].isoformat(),
                "expires_at": each["expires_at"].isoformat(),
            }
            for each in prepared
        ],
        "analysis": (
            None
            if analysis is None
            else {
                "version": analysis["version"],
                "feature": analysis["feature_id"],
                "text": analysis_text,
                **(
                    {}
                    if not analysis["drew_on"] or analysis_text == understanding.WITHHELD
                    else {"drew_on_theory": analysis["drew_on"]}
                ),
                "written": WRITTEN_BY,
                "recorded_at": analysis["recorded_at"].isoformat(),
            }
        ),
        "notes": [
            {
                "note": str(each["note_id"]),
                "feature": each["feature_id"],
                "question": note_texts[each["note_id"]],
                "written": WRITTEN_BY,
                **(
                    {"outstanding": False, "answer_in_the_persons_words": each["answer"]}
                    if each["answer"] is not None
                    else {
                        "outstanding": True,
                        "said_by_the_person_since": list(each["said_since"]),
                    }
                ),
            }
            for each in notes
        ],
    }
