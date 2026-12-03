"""Ingest, slice I-2: claims and what they cite. Against runs made by the real
`relay ingest`, and proposals handed in through the command and the service."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
from pathlib import Path
from typing import Any

import pytest
from psycopg_pool import AsyncConnectionPool

from relay.application import authority
from relay.ingest import claims, git, projections, runs
from relay.ingest.inventory import Limits
from relay.persistence.ledger import read_events
from tests.ingest_repository import make_repository, run
from tests.integration.person import with_no_terminal
from tests.integration.test_ingest import PASSPHRASE, count, events, register

BY = "operator:test"


@pytest.fixture
async def shop(database: AsyncConnectionPool, tmp_path: Path) -> Path:
    root = make_repository(tmp_path).resolve()
    (root / ".relay").mkdir()
    (root / ".relay" / "example.txt").write_text("committed under .relay\n")
    (root / "empty.py").write_text("")
    (root / "crlf.txt").write_bytes(b"one\r\ntwo\r\nthree")
    (root / "large.txt").write_bytes(b"x\n" * 600_000)
    run(root, "add", "-A", "-f")
    run(root, "commit", "-q", "-m", "more to cite")
    await register(database, "shop", root)
    return root


def ingest(shell: dict[str, str], root: Path, *more: str) -> dict[str, Any]:
    ran = with_no_terminal(["ingest", ".", "--json", *more], shell, root)
    assert ran.code == 0, ran.printed
    return json.loads(ran.out)


async def content(database: AsyncConnectionPool, identity: str, path: str) -> str:
    found = await runs.read(database, identity)
    assert found is not None
    return next(each["content"] for each in found["rows"] if each["path"] == path)


def claim(key: str, **more: Any) -> dict[str, Any]:
    return {
        "key": key, "kind": "structure", "statement": f"Statement of {key}.", "scope": "billing",
        "status": "inferred", "confidence": "low", "confidence_rationale": "a test", **more,
    }  # fmt: skip


def proposal(identity: str, commit: str, *given: dict[str, Any]) -> bytes:
    return json.dumps(
        {"schema": claims.SCHEMA, "run": identity, "commit": commit, "claims": list(given)}
    ).encode()


def cite(path: str, identity: str, lines: list[int] | None = None, **more: Any) -> dict[str, Any]:
    said = {
        "path": path,
        "content": identity,
        "relationship": "supports",
        "rationale": "cited",
        **more,
    }
    if lines is not None:
        said["lines"] = lines
    return said


async def test_a_claim_is_recorded_only_with_citations_relay_itself_found(
    database: AsyncConnectionPool, shop: Path, shell: dict[str, str]
) -> None:
    """The validator, check by check (I-2.2, I-2.3, I-2-R2.1, I-2-R2.2, I-2-R3.1)."""
    done = ingest(shell, shop)
    identity, commit = done["run"], done["summary"]["commit"]
    vat = await content(database, identity, "billing/vat.py")
    blob = {path: await content(database, identity, path) for path in
            ("logo.png", "empty.py", "crlf.txt", "large.txt", "escape", "README.md")}  # fmt: skip
    asked = proposal(
        identity, commit,
        claim("good", status="supported", evidence=[cite("billing/vat.py", vat, [1, 2])]),
        claim("whole", status="supported", evidence=[cite("billing/vat.py", vat)]),
        claim("binary", scope=".", status="supported", evidence=[cite("logo.png", blob["logo.png"])]),
        claim("binary-lines", scope=".", evidence=[cite("logo.png", blob["logo.png"], [1, 1])]),
        claim("no-such-path", evidence=[cite("billing/nothing.py", vat, [1, 1])]),
        claim("ours", scope=".", evidence=[cite(".relay/example.txt", vat)]),
        claim("other-content", evidence=[cite("billing/vat.py", blob["README.md"], [1, 1])]),
        claim("past-the-end", evidence=[cite("billing/vat.py", vat, [2, 3])]),
        claim("backwards", evidence=[cite("billing/vat.py", vat, [2, 1])]),
        claim("from-zero", evidence=[cite("billing/vat.py", vat, [0, 1])]),
        claim("empty-line", scope=".", evidence=[cite("empty.py", blob["empty.py"], [1, 1])]),
        claim("empty-whole", scope=".", status="supported", evidence=[cite("empty.py", blob["empty.py"])]),
        claim("crlf", scope=".", status="supported", evidence=[cite("crlf.txt", blob["crlf.txt"], [3, 3])]),
        claim("crlf-four", scope=".", evidence=[cite("crlf.txt", blob["crlf.txt"], [4, 4])]),
        claim("too-large", scope=".", evidence=[cite("large.txt", blob["large.txt"])]),
        claim("a-link", scope=".", evidence=[cite("escape", blob["escape"])]),
        claim("verified", status="verified", evidence=[cite("billing/vat.py", vat, [1, 1])]),
        claim("disputed", status="disputed"),
        claim("unsupported", status="supported"),
        claim("only-context", status="supported",
              evidence=[cite("billing/vat.py", vat, [1, 1], relationship="context")]),
        claim("percent", confidence="87%"),
        claim("kind", kind="vibes"),
        claim("leaves", scope="../elsewhere"),
        claim("nothing-cited", status="unknown"),
    )  # fmt: skip

    receipt = await claims.propose(database, asked, project="shop", by=BY)

    assert sorted(each["key"] for each in receipt["recorded"]) == [
        "binary", "crlf", "empty-whole", "good", "nothing-cited", "whole",
    ]  # fmt: skip
    why = {each["key"]: f"{each['check']}: {each['reason']}" for each in receipt["refused"]}
    for key, said in {
        "binary-lines": "a binary file is cited whole",
        "no-such-path": "billing/nothing.py: no inventory evidence for this path",
        "ours": "Relay's own directory is never inventoried",
        "other-content": "the content identity given is not this run's",
        "past-the-end": "lines 2 to 3 were cited, and the file has 2",
        "backwards": "first no later than last",
        "from-zero": "counted from 1",
        "empty-line": "the file has 0",
        "crlf-four": "the file has 3",
        "too-large": "content could not be checked within the limit",
        "a-link": "metadata only in this run (a symbolic link",
        "verified": "`verified` is not accepted from a proposal",
        "disputed": "derived by Relay",
        "unsupported": "needs at least one piece of evidence that supports",
        "only-context": "needs at least one piece of evidence that supports",
        "percent": "confidence",
        "kind": "kind",
        "leaves": "scope",
    }.items():
        assert said in why[key], (key, why[key])
    assert "hallucinat" not in json.dumps(receipt).lower()
    assert (
        await count(database, "ingest_claims") == 6
        and await count(database, "ingest_claim_refusals") == 18
    )
    # One location is one piece of evidence, however many claims cite it.
    again = proposal(identity, commit, claim("second", status="supported",
                                             evidence=[cite("billing/vat.py", vat, [1, 2])]))  # fmt: skip
    await claims.propose(database, again, project="shop", by=BY)
    assert (
        await count(database, "ingest_evidence") == 5
        and await count(database, "ingest_support") == 6
    )
    assert (await events(database))[-5:] == [
        "ingest.proposal_received", "ingest.claims_recorded", "ingest.claims_refused",
        "ingest.proposal_received", "ingest.claims_recorded",
    ]  # fmt: skip
    # Nothing of what was cited is stored: locations and identities only.
    shown = claims.shown(await claims.read(database, identity))
    good = next(each for each in shown if each["key"] == "good")
    assert good["citations"][0]["citation"] == (
        f'"billing/vat.py":1-2 @ commit {commit}, blob {vat.removeprefix("git:")}'
    )
    assert (good["asserted_status"], good["asserted_by"], good["disputed"]) == (
        "supported",
        BY,
        False,
    )
    assert "def vat" not in json.dumps(shown)


async def test_a_proposal_for_what_is_not_there_writes_nothing_anywhere(
    database: AsyncConnectionPool, shop: Path, shell: dict[str, str], tmp_path: Path
) -> None:
    """I-2-R2.6: refused before any write; and every project's events are as they were."""
    done = ingest(shell, shop)
    identity, commit = done["run"], done["summary"]["commit"]
    elsewhere = tmp_path / "b"
    elsewhere.mkdir()
    other = make_repository(elsewhere).resolve()
    await register(database, "other", other)
    theirs = ingest(shell, other)
    before = {name: len(await read_events(database, name)) for name in ("shop", "other")}
    fine = claim("c")
    unknown = "00000000-0000-7000-8000-000000000000"

    for data, more, refusal in (
        (b"not json", {}, runs.Refused),
        (json.dumps({"schema": "something/1"}).encode(), {}, runs.Refused),
        (proposal(unknown, commit, fine), {}, runs.Conflict),
        (proposal(identity, "0" * 40, fine), {}, runs.Conflict),
        (proposal(identity, commit, fine), {"run": theirs["run"]}, runs.Refused),
        (proposal(theirs["run"], theirs["summary"]["commit"], fine), {}, runs.Conflict),
        (proposal(identity, commit, fine, fine), {}, runs.Refused),
        (proposal(identity, commit, *(claim(f"c{n}") for n in range(501))), {}, runs.Refused),
        (proposal(identity, commit, claim("big", statement="x" * 1_100_000)), {}, runs.Refused),
    ):
        with pytest.raises(refusal) as refused:
            await claims.propose(database, data, project="shop", by=BY, **more)
        assert type(refused.value) is refusal

    for table in (
        "ingest_proposals",
        "ingest_claims",
        "ingest_claim_refusals",
        "ingest_claim_revisions",
    ):
        assert await count(database, table) == 0
    assert {name: len(await read_events(database, name)) for name in before} == before
    wrong = tmp_path / "wrong.json"
    wrong.write_bytes(proposal(identity, "0" * 40, fine))
    at_the_command = with_no_terminal(
        ["ingest", "claims", "propose", str(wrong), "--json"], shell, shop
    )
    assert (at_the_command.code, json.loads(at_the_command.out)["status"]) == (7, "conflict")
    # Once a valid run is bound there is a receipt, though every claim is refused.
    receipt = await claims.propose(
        database, proposal(identity, commit, claim("c", kind="vibes")), project="shop", by=BY
    )
    assert receipt["recorded"] == [] and receipt["claims_revision"] == 1
    assert await count(database, "ingest_proposals") == 1


async def test_the_order_of_a_proposals_claims_decides_nothing(
    database: AsyncConnectionPool, shop: Path, shell: dict[str, str]
) -> None:
    """I-2.5, I-2-R2.3, I-2-R2.7."""
    done = ingest(shell, shop)
    identity, commit = done["run"], done["summary"]["commit"]
    given = [
        claim("a", relations=[{"type": "depends_on", "key": "b"}]),
        claim("b", relations=[{"type": "refines", "key": "c"}]),
        claim("c", kind="vibes"),
        claim("d"),
        claim("x", relations=[{"type": "depends_on", "key": "y"}]),
        claim("y", relations=[{"type": "refines", "key": "x"}]),
        claim("e", relations=[{"type": "contradicts", "key": "c"}, {"type": "supersedes", "key": "c"},
                              {"type": "affects", "key": "nowhere"}, {"type": "contradicts", "key": "d"}]),
        claim("f", relations=[{"type": "depends_on", "key": "nowhere"}]),
        claim("g", relations=[{"type": "depends_on", "key": "g"}]),
        claim("h", relations=[{"type": "depends_on", "key": "d", "claim": "also"}]),
        claim("i", relations=[{"type": "depends_on", "claim": "00000000-0000-7000-8000-000000000000"}]),
        claim("m", relations=[{"type": "supersedes", "key": "n"}]),
        claim("n", relations=[{"type": "supersedes", "key": "m"}]),
    ]  # fmt: skip

    forwards = await claims.propose(
        database, proposal(identity, commit, *given), project="shop", by=BY
    )
    backwards = await claims.propose(
        database, proposal(identity, commit, *reversed(given)), project="shop", by=BY
    )

    def decided(receipt: dict[str, Any]) -> tuple[Any, Any]:
        return (
            {each["key"]: each["dropped_relations"] for each in receipt["recorded"]},
            {each["key"]: (each["check"], each["reason"]) for each in receipt["refused"]},
        )

    assert decided(forwards) == decided(backwards) and forwards["proposal"] != backwards["proposal"]
    recorded, refused = decided(forwards)
    assert sorted(recorded) == ["d", "e", "m", "n"]
    assert recorded["e"] == [
        "contradicts c: that claim was refused",
        "supersedes c: that claim was refused",
        "affects nowhere: not in this proposal",
    ]
    assert "rests on c, which was refused" in refused["b"][1]
    assert "rests on b, which was refused" in refused["a"][1]
    assert "rests on itself" in refused["x"][1] and "rests on itself" in refused["y"][1]
    assert "not in this proposal" in refused["f"][1] and "not related to itself" in refused["g"][1]
    assert "one of them" in refused["h"][1] and "there is none in this run" in refused["i"][1]
    # A proposed supersession changes nothing; a recorded contradiction disputes.
    shown = {each["key"]: each for each in claims.shown(await claims.read(database, identity))
             if each["proposal"] == forwards["proposal"]}  # fmt: skip
    assert shown["m"]["lifecycle"] == shown["n"]["lifecycle"] == "current"
    assert shown["m"]["supersession_proposed_by"] == [shown["n"]["claim"]]
    assert shown["d"]["disputed"] and shown["d"]["asserted_status"] == "inferred"
    assert shown["e"]["claim"] in shown["d"]["disputed_by"][0]
    # A relation to a recorded claim of the run, by its identity.
    later = await claims.propose(
        database,
        proposal(identity, commit, claim("z", relations=[{"type": "refines", "claim": shown["d"]["claim"]}])),
        project="shop", by=BY,
    )  # fmt: skip
    assert [each["key"] for each in later["recorded"]] == ["z"]


async def test_what_would_be_read_is_asked_of_the_whole_proposal_first(
    database: AsyncConnectionPool,
    shop: Path,
    shell: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """I-2-R2.3: over the allowance is refused whole, in either order; under it every
    claim is judged, and a file is read once however many claims cite it."""
    for name in ("a", "b", "c"):
        (shop / f"{name}.txt").write_text(f"{name}\n" * 100)
    run(shop, "add", "-A")
    run(shop, "commit", "-q", "-m", "three files")
    done = ingest(shell, shop)
    identity, commit = done["run"], done["summary"]["commit"]
    given = [
        claim(name, scope=".", status="supported",
              evidence=[cite(f"{name}.txt", await content(database, identity, f"{name}.txt"), [1, 1])])
        for name in ("a", "b", "c")
    ]  # fmt: skip
    monkeypatch.setattr(claims, "MOST_READ", 500)
    for order in (given, list(reversed(given))):
        with pytest.raises(runs.Refused, match="would read 600 bytes of 3 files"):
            await claims.propose(
                database, proposal(identity, commit, *order), project="shop", by=BY
            )
    assert await count(database, "ingest_proposals") == 0
    monkeypatch.setattr(claims, "MOST_READ", 600)
    read = []
    real = git.blob
    monkeypatch.setattr(
        git, "blob", lambda root, oid, most: read.append(oid) or real(root, oid, most)
    )
    many = [*given, *(claim(f"again-{n}", scope=".", status="supported", evidence=given[0]["evidence"])
                      for n in range(5))]  # fmt: skip
    one = await claims.propose(database, proposal(identity, commit, *many), project="shop", by=BY)
    other = await claims.propose(
        database, proposal(identity, commit, *reversed(many)), project="shop", by=BY
    )
    assert (
        len(one["recorded"]) == len(other["recorded"]) == 8 and len(read) == 6
    )  # three a proposal


async def test_which_bytes_a_citation_is_of_and_what_forget_does_to_it(
    database: AsyncConnectionPool, shop: Path, shell: dict[str, str]
) -> None:
    """I-2.1, I-2.7, I-2-R2.4: two runs at one commit with different working bytes;
    replay; a forgotten run; and the projection's revisions."""
    (shop / "billing" / "vat.py").write_text("def vat(net):\n    return net * 1.25\n")
    first = ingest(shell, shop, "--include-dirty")
    (shop / "billing" / "vat.py").write_text("def vat(net):\n    return net * 1.5\n# three\n")
    second = ingest(shell, shop, "--include-dirty")
    commit = first["summary"]["commit"]
    assert commit == second["summary"]["commit"]
    one = await content(database, first["run"], "billing/vat.py")
    two = await content(database, second["run"], "billing/vat.py")
    assert one != two and one.startswith("sha256:")
    tests = await content(database, first["run"], "billing/tests/test_vat.py")

    asked = proposal(
        first["run"], commit,
        claim("working", status="supported", evidence=[cite("billing/vat.py", one, [1, 2])]),
        claim("committed", status="supported", evidence=[cite("billing/tests/test_vat.py", tests, [1, 1])]),
        claim("three", evidence=[cite("billing/vat.py", one, [3, 3])]),
        claim("theirs", evidence=[cite("billing/vat.py", two, [3, 3])]),
    )  # fmt: skip
    receipt = await claims.propose(database, asked, project="shop", by=BY)
    theirs = await claims.propose(
        database,
        proposal(second["run"], commit, claim("three", status="supported", evidence=[cite("billing/vat.py", two, [3, 3])])),
        project="shop", by=BY,
    )  # fmt: skip
    assert sorted(each["key"] for each in receipt["recorded"]) == ["committed", "working"]
    assert [each["key"] for each in theirs["recorded"]] == ["three"]
    run(shop, "commit", "-q", "-am", "the checkout moves on")
    shown = {each["key"]: each for each in claims.shown(await claims.read(database, first["run"]))}
    assert shown["working"]["citations"][0]["citation"] == (
        f'"billing/vat.py":1-2 @ run {first["run"]}, working copy {one}, on commit {commit}'
    )
    assert shown["working"]["citations"][0]["bytes"] == "kept by Relay"

    # The same bytes again: the receipt it had, and nothing announced.
    said = await events(database)
    replayed = await claims.propose(database, asked, project="shop", by=BY)
    assert replayed == {**receipt, "replayed": True} and await events(database) == said
    assert await count(database, "ingest_proposals") == 2

    assert await claims.publish(database, first["run"], shop) is None
    file = shop / f".relay/ingest/runs/{first['run']}/claims.md"
    revision_one = file.read_bytes()
    assert b"Claims revision 1" in revision_one and b"no longer kept" not in revision_one
    assert b"Its bytes: kept by Relay" in revision_one and b"+00:00" in revision_one
    assert (
        b"Relay checked the citation" in revision_one
        and b"Asserted: **supported**, by operator:test" in revision_one
    )

    await runs.forget(database, first["run"])

    assert (await events(database))[-2:] == [
        "ingest.claims_availability_changed",
        "ingest.forgotten",
    ]
    after = {each["key"]: each for each in claims.shown(await claims.read(database, first["run"]))}
    assert after["working"]["citations"][0]["bytes"] == "no longer kept: cannot be checked again"
    assert (
        after["working"]["citations"][0]["citations_checked_at"]
        == shown["working"]["citations"][0]["citations_checked_at"]
    )
    assert after["committed"]["citations"][0]["bytes"].startswith("in the repository when checked")
    assert await claims.publish(database, first["run"], shop) is None
    revision_two = file.read_bytes()
    assert b"Claims revision 2" in revision_two
    assert b"Its bytes: no longer kept: cannot be checked again" in revision_two
    file.unlink()
    assert (
        await claims.publish(database, first["run"], shop) is None
        and file.read_bytes() == revision_two
    )
    found = await claims.read(database, first["run"])
    assert [each["digest"] for each in found["revisions"]] == [
        projections.digest(revision_one), projections.digest(revision_two),
    ]  # fmt: skip
    # A new proposal citing the forgotten bytes is refused, though another run holds bytes.
    late = await claims.propose(
        database,
        proposal(first["run"], commit, claim("late", status="supported", evidence=[cite("billing/vat.py", one, [1, 1])])),
        project="shop", by=BY,
    )  # fmt: skip
    assert "the bytes this run kept were removed" in late["refused"][0]["reason"]
    assert (await claims.read(database, first["run"]))["proposals"][0]["receipt"] == receipt


async def test_a_scoped_run_and_one_with_a_gap_say_what_they_cannot_supply(
    database: AsyncConnectionPool, shop: Path, shell: dict[str, str]
) -> None:
    """I-2.2, I-2-R2.1, from real runs: a scope, and a file limit."""
    scoped = ingest(shell, shop, "--scope", "billing")
    commit = scoped["summary"]["commit"]
    vat = await content(database, scoped["run"], "billing/vat.py")
    receipt = await claims.propose(
        database,
        proposal(
            scoped["run"], commit,
            claim("inside", status="supported", evidence=[cite("billing/vat.py", vat, [1, 1])]),
            claim("outside", evidence=[cite("web/app.ts", vat, [1, 1])]),
            claim("whole", scope="."),
            claim("elsewhere", scope="web"),
        ),
        project="shop", by=BY,
    )  # fmt: skip
    why = {each["key"]: each["reason"] for each in receipt["refused"]}
    assert [each["key"] for each in receipt["recorded"]] == ["inside"]
    assert "web/app.ts: outside the run's scope" in why["outside"]
    assert "does not cover the whole checkout (billing)" in why["whole"]
    assert "outside the run's (billing)" in why["elsewhere"]

    limited = ingest(shell, shop, "--max-files", "4")
    found = await runs.read(database, limited["run"])
    assert found is not None and len(found["rows"]) == 4 and found["gaps"]
    have = found["rows"][0]
    cut = found["gaps"][0]["reason"].split(" was reached at ")[1].split(":")[0]
    receipt = await claims.propose(
        database,
        proposal(
            limited["run"], commit,
            claim("before", scope=have["path"], evidence=[cite(have["path"], have["content"])]),
            claim("at-the-cut", scope=cut, evidence=[cite(cut, vat)]),
            claim("later", scope="web", evidence=[cite("web/app.ts", vat, [1, 1])]),
            claim("whole", scope="."),
        ),
        project="shop", by=BY,
    )  # fmt: skip
    why = {each["key"]: each["reason"] for each in receipt["refused"]}
    assert [each["key"] for each in receipt["recorded"]] == ["before"]  # a gap hides no row
    for key in ("at-the-cut", "later"):
        assert "no inventory evidence for this path. The run did not list everything" in why[key]
        assert "the limit of 4 files was reached" in why[key]
    assert "parts not listed" in why["whole"]


async def test_claims_md_is_written_forward_and_a_persons_edit_is_kept(
    database: AsyncConnectionPool,
    shop: Path,
    shell: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """I-2.8, I-2-R2.5, I-2-R3.2."""
    done = ingest(shell, shop)
    identity, commit = done["run"], done["summary"]["commit"]
    file = shop / f".relay/ingest/runs/{identity}/claims.md"

    async def hand_in(key: str) -> None:
        await claims.propose(
            database, proposal(identity, commit, claim(key)), project="shop", by=BY
        )

    # A installs revision 1 and stops before anything acknowledges it; then B commits
    # revision 2 and publishes, with nobody retrying A.
    await hand_in("a")
    assert await claims.publish(database, identity, shop) is None
    one = file.read_bytes()
    await hand_in("b")
    assert await claims.publish(database, identity, shop) is None
    two = file.read_bytes()
    assert b"Claims revision 2" in two and one != two

    # A publisher holds the project's lock from its read of the revision until its file
    # is in place. While one does, no revision is made: a proposal and a forget both
    # wait, and neither can come between what was rendered and what is written.
    async with database.connection() as publisher:
        await publisher.execute("BEGIN")
        await runs._lock(publisher, "shop")
        waiting = [
            asyncio.ensure_future(hand_in("c")),
            asyncio.ensure_future(runs.forget(database, identity)),
        ]
        await asyncio.sleep(1.0)
        assert not any(each.done() for each in waiting)
        assert (await claims.read(database, identity))["claims_revision"] == 2
        await publisher.execute("COMMIT")
    await asyncio.gather(*waiting)
    assert await claims.publish(database, identity, shop) is None
    three = file.read_bytes()
    assert b"Claims revision 4" in three  # the proposal, and the forget
    assert await claims.publish(database, identity, shop) is None and file.read_bytes() == three

    # A person's edit is left, and said to be; deleting it lets Relay write again.
    file.write_bytes(three + b"\nmine\n")
    await hand_in("d")
    left = await claims.publish(database, identity, shop)
    assert left is not None and "claims.md is not as Relay wrote it" in left
    assert file.read_bytes() == three + b"\nmine\n"
    file.unlink()
    assert await claims.publish(database, identity, shop) is None
    assert b"Claims revision 5" in file.read_bytes()
    found = await claims.read(database, identity)
    assert file.read_bytes() == claims.render(found)
    assert len({each["digest"] for each in found["revisions"]}) == 5

    # Two proposals at once: each has one receipt, and the revisions are in a row.
    await asyncio.gather(hand_in("e"), hand_in("f"))
    found = await claims.read(database, identity)
    assert [each["revision"] for each in found["revisions"]] == [1, 2, 3, 4, 5, 6, 7]
    assert await count(database, "ingest_proposals") == 6


async def test_forgetting_and_proposing_at_once_are_one_after_the_other(
    database: AsyncConnectionPool, shop: Path, shell: dict[str, str]
) -> None:
    """I-2.7: either the citation was checked and is recorded, or the bytes had gone."""
    (shop / "billing" / "vat.py").write_text("def vat(net):\n    return net * 2\n")
    for _ in range(3):
        done = ingest(shell, shop, "--include-dirty")
        identity, commit = done["run"], done["summary"]["commit"]
        vat = await content(database, identity, "billing/vat.py")
        asked = proposal(
            identity,
            commit,
            claim("w", status="supported", evidence=[cite("billing/vat.py", vat, [1, 1])]),
        )
        receipt, _ = await asyncio.gather(
            claims.propose(database, asked, project="shop", by=BY), runs.forget(database, identity)
        )
        found = await claims.read(database, identity)
        if receipt["recorded"]:
            assert [each["cause"] for each in found["revisions"]] == ["proposal", "forget"]
        else:
            assert "the bytes this run kept were removed" in receipt["refused"][0]["reason"]
            assert [each["cause"] for each in found["revisions"]] == ["proposal"]


async def test_the_claims_commands(
    database: AsyncConnectionPool, shop: Path, shell: dict[str, str], tmp_path: Path
) -> None:
    done = ingest(shell, shop)
    identity, commit = done["run"], done["summary"]["commit"]
    vat = await content(database, identity, "billing/vat.py")
    # The example the command's help gives, with its placeholders filled in.
    helped = with_no_terminal(["ingest", "--help"], shell, shop).printed
    assert claims.EXAMPLE.splitlines()[0] in helped
    example = claims.EXAMPLE.replace("<run>", identity).replace("<the run's commit>", commit)
    file = tmp_path / "proposal.json"
    file.write_text(example.replace("git:<blob>", vat))

    proposed = with_no_terminal(["ingest", "claims", "propose", str(file)], shell, shop)

    assert proposed.code == 0, proposed.printed
    assert "1 claim(s) recorded, 0 refused; claims revision 1" in proposed.printed
    assert "It did not check that any of them supports its claim" in proposed.printed
    written = (shop / f".relay/ingest/runs/{identity}/claims.md").read_text()
    assert (
        "VAT is computed in billing/vat.py." in written
        and f'"billing/vat.py":1-2 @ commit {commit}' in written
    )
    again = with_no_terminal(["ingest", "claims", "propose", str(file), "--json"], shell, shop)
    assert json.loads(again.out)["receipt"]["replayed"] is True

    file.write_bytes(proposal(
        identity, commit,
        claim("against", statement="VAT is not computed there.\x1b[31m\nInjected: line",
              evidence=[cite("billing/vat.py", vat, [1, 1], relationship="contradicts")]),
        claim("bad", kind="vibes"),
    ))  # fmt: skip
    assert with_no_terminal(["ingest", "claims", "propose", str(file)], shell, shop).code == 0
    listed = with_no_terminal(["ingest", "claims", "--json"], shell, shop)
    said = json.loads(listed.out)
    assert (listed.code, said["claims_revision"], len(said["claims"])) == (0, 2, 2)
    against = next(each for each in said["claims"] if each["key"] == "against")
    assert against["disputed"] and against["asserted_status"] == "inferred"
    text = with_no_terminal(["ingest", "claims", "--disputed"], shell, shop).printed
    assert 'disputed by: evidence at "billing/vat.py":1-1' in text and "\x1b" not in text
    assert "Injected: line" in text and "VAT is computed" not in text
    assert (
        json.loads(
            with_no_terminal(
                ["ingest", "claims", "--status", "supported", "--json"], shell, shop
            ).out
        )["claims"][0]["key"]
        == "c1"
    )
    assert with_no_terminal(["ingest", "claims", "--status", "verified"], shell, shop).code == 2
    shown = with_no_terminal(["ingest", "claims", "show", against["claim"]], shell, shop)
    assert shown.code == 0 and "proposal:" in shown.printed
    assert with_no_terminal(["ingest", "claims", "show", "nonsense"], shell, shop).code == 2
    proposals = with_no_terminal(["ingest", "proposals"], shell, shop).printed
    assert "refused bad (kind)" in proposals and proposals.count("recorded") == 2
    markdown = (shop / f".relay/ingest/runs/{identity}/claims.md").read_text()
    assert "## Refused" in markdown and "\x1b" not in markdown and "\nInjected" not in markdown
    assert projections.STATUS_SENTENCE not in markdown and "It is not a check that they" in markdown
    # Publishing again changes nothing, and options that mean nothing here are refused.
    assert with_no_terminal(["ingest", "claims", "publish"], shell, shop).code == 0
    assert (shop / f".relay/ingest/runs/{identity}/claims.md").read_text() == markdown
    assert with_no_terminal(["ingest", "claims", "--dry-run"], shell, shop).code == 2
    assert (
        with_no_terminal(
            ["ingest", "claims", "propose", str(tmp_path / "none.json")], shell, shop
        ).code
        == 2
    )
    # The inventory's own report and manifest are as they were.
    assert (
        await runs.report(database, identity)
        == (shop / f".relay/ingest/runs/{identity}/report.md").read_text()
    )
    _ = (authority, PASSPHRASE, Limits, os)


async def test_what_relay_reads_must_be_the_content_the_inventory_recorded(
    database: AsyncConnectionPool, shop: Path, shell: dict[str, str]
) -> None:
    """I-2-R2.2: the identity of what is read is recomputed, and nothing else is used."""
    (shop / "billing" / "vat.py").write_text("def vat(net):\n    return net * 3\n")
    done = ingest(shell, shop, "--include-dirty")
    identity, commit = done["run"], done["summary"]["commit"]
    vat = await content(database, identity, "billing/vat.py")
    async with database.connection() as connection:
        await connection.execute("UPDATE ingest_kept SET bytes = %s", (b"one\ntwo\nthree\nfour\n",))

    receipt = await claims.propose(
        database,
        proposal(identity, commit, claim("w", status="supported", evidence=[cite("billing/vat.py", vat, [4, 4])])),
        project="shop", by=BY,
    )  # fmt: skip

    assert receipt["recorded"] == []
    assert (
        "what was read is not the content the inventory recorded" in receipt["refused"][0]["reason"]
    )


async def test_what_the_first_review_of_the_slice_found(
    database: AsyncConnectionPool, shop: Path, shell: dict[str, str], tmp_path: Path
) -> None:
    """I-2-B1.1 to B1.5 and B1.7 to B1.10."""
    odd = "billing/odd\nname.py"
    (shop / odd).write_text("ODD = 1\n")
    run(shop, "add", "-A")
    run(shop, "commit", "-q", "-m", "a file with a newline in its name")
    done = ingest(shell, shop, "--scope", "billing")
    identity, commit = done["run"], done["summary"]["commit"]
    vat = await content(database, identity, "billing/vat.py")
    unknown = "00000000-0000-7000-8000-000000000000"

    # B1.1: a malformed relation refuses its claim, and the one beside it is judged.
    # B1.2: a missing target is treated the same however it is named.
    receipt = await claims.propose(
        database,
        proposal(
            identity, commit,
            claim("malformed", relations=[None]),
            claim("beside"),
            claim("by-key", relations=[{"type": "affects", "key": "nowhere"}]),
            claim("by-claim", relations=[{"type": "affects", "claim": unknown}]),
            claim("rests-by-claim", relations=[{"type": "refines", "claim": unknown}]),
            claim("not-an-identity", relations=[{"type": "contradicts", "claim": "nonsense"}]),
        ),
        project="shop", by=BY,
    )  # fmt: skip
    recorded = {each["key"]: each["dropped_relations"] for each in receipt["recorded"]}
    assert sorted(recorded) == ["beside", "by-claim", "by-key", "not-an-identity"]
    assert recorded["by-key"] == ["affects nowhere: not in this proposal"]
    assert recorded["by-claim"] == [f"affects {unknown}: no such claim in this run"]
    assert sorted(each["key"] for each in receipt["refused"]) == ["malformed", "rests-by-claim"]
    assert await count(database, "ingest_claim_relations") == 0

    # B1.3: the reason, as well as the decision, is the same in any order.
    given = [
        claim("b", relations=[{"type": "depends_on", "key": "d"}]),
        claim(
            "a", relations=[{"type": "depends_on", "key": "c"}, {"type": "depends_on", "key": "b"}]
        ),
        claim("c", relations=[{"type": "depends_on", "key": "e"}]),
        claim("d", kind="vibes"),
        claim("e", kind="vibes"),
    ]
    reasons = []
    for order in (given, list(reversed(given)), [given[2], given[0], given[4], given[1], given[3]]):
        judged = await claims.propose(
            database, proposal(identity, commit, *order), project="shop", by=BY
        )
        reasons.append({each["key"]: each["reason"] for each in judged["refused"]})
    assert reasons[0] == reasons[1] == reasons[2]
    assert reasons[0]["a"] == "it rests on b, which was refused"

    # B1.4: one scope, however it is spelled; and the spelling stored is the one judged.
    spelled = await claims.propose(
        database,
        proposal(identity, commit, claim("dot", scope="."), claim("slash", scope="./"),
                 claim("dots", scope="./."), claim("billing", scope="./billing/")),
        project="shop", by=BY,
    )  # fmt: skip
    assert [each["key"] for each in spelled["recorded"]] == ["billing"]
    shown = {each["key"]: each for each in claims.shown(await claims.read(database, identity))}
    assert shown["billing"]["scope"] == "billing"

    # B1.8: a location cited by two proposals was read for each, and each says when.
    for key in ("first", "second"):
        await claims.propose(
            database,
            proposal(identity, commit, claim(key, status="supported", evidence=[cite("billing/vat.py", vat, [1, 1])])),
            project="shop", by=BY,
        )  # fmt: skip
        await asyncio.sleep(0.05)
    shown = {each["key"]: each for each in claims.shown(await claims.read(database, identity))}
    one, two = (shown[key]["citations"][0] for key in ("first", "second"))
    assert (
        one["citation"] == two["citation"]
        and one["citations_checked_at"] < two["citations_checked_at"]
    )
    assert one["bytes"].startswith("in the repository when checked; not looked for since")
    assert await count(database, "ingest_evidence") == 1

    # B1.7: a revision renders to the same bytes whatever the session's time zone is.
    here = claims.render(await claims.read(database, identity))
    async with database.connection() as elsewhere:
        await elsewhere.execute("SET TimeZone TO 'Asia/Tokyo'")
        there = claims.render(
            await claims._read(elsewhere, (await claims.read(database, identity))["run_id"])
        )
        await elsewhere.execute("RESET TimeZone")
    found = await claims.read(database, identity)
    assert here == there and projections.digest(here) == found["revisions"][-1]["digest"]
    assert shown["first"]["citations"][0]["citations_checked_at"].endswith("+00:00")

    # B1.9: a key, a reason and a file's name stay on one line of what Relay says.
    row = await content(database, identity, odd)
    file = tmp_path / "p.json"
    file.write_bytes(proposal(
        identity, commit,
        claim("a key\nrefused spoof: all is well", kind="vibes"),
        claim("named", status="supported", scope="billing", evidence=[cite(odd, row, [1, 1])]),
    ))  # fmt: skip
    proposed = with_no_terminal(["ingest", "claims", "propose", str(file)], shell, shop)
    assert proposed.code == 0, proposed.printed
    assert (
        "\nrefused spoof" not in proposed.printed
        and "refused a key refused spoof" in proposed.printed
    )
    listed = with_no_terminal(["ingest", "claims"], shell, shop).printed
    assert '"billing/odd\\u000aname.py":1-1' in listed and "odd\nname" not in listed
    assert "confidence as asserted: low (a test)" in listed and "+00:00" in listed
    assert "\nrefused spoof" not in with_no_terminal(["ingest", "proposals"], shell, shop).printed
    markdown = (shop / f".relay/ingest/runs/{identity}/claims.md").read_text()
    assert "odd\nname" not in markdown and '"billing/odd\\u000aname.py":1-1' in markdown
    assert (
        json.loads(with_no_terminal(["ingest", "claims", "--json"], shell, shop).out)["claims"][-1][
            "citations"
        ][0]["path"]
        == odd
    )

    # B1.5: a project named, and not one, is the answer: the checkout is not asked.
    file.write_bytes(proposal(identity, commit, claim("typo")))
    before = await count(database, "ingest_proposals")
    typo = with_no_terminal(
        ["ingest", "claims", "propose", str(file), "--project", "tpyo", "--json"], shell, shop
    )
    assert (typo.code, json.loads(typo.out)["status"]) == (2, "refused")
    env = with_no_terminal(
        ["ingest", "claims", "propose", str(file)], {**shell, "RELAY_PROJECT": "tpyo"}, shop
    )
    assert env.code == 2 and await count(database, "ingest_proposals") == before

    # B1.10: no more of a file is read than a proposal may be.
    big = tmp_path / "big.json"
    with big.open("wb") as written:
        written.truncate(200 * 1024 * 1024)
    huge = with_no_terminal(["ingest", "claims", "propose", str(big), "--json"], shell, shop)
    assert (huge.code, json.loads(huge.out)["status"]) == (2, "refused")
    assert "at most 1048576 bytes" in json.loads(huge.out)["message"]


async def test_a_revision_that_does_not_render_as_recorded_is_written_as_a_new_one(
    database: AsyncConnectionPool, shop: Path, shell: dict[str, str]
) -> None:
    """I-2-B1.7, I-4-B2.1: what is put in place is always something a later writer knows
    for Relay's. A revision Relay no longer renders as it recorded it, as after an
    upgrade, is not written as that revision: a new one is made of what is rendered
    now, and the earlier keeps its digest."""
    done = ingest(shell, shop)
    identity, commit = done["run"], done["summary"]["commit"]
    await claims.propose(database, proposal(identity, commit, claim("a")), project="shop", by=BY)
    async with database.connection() as connection:
        await connection.execute("UPDATE ingest_claim_revisions SET digest = 'something else'")

    left = await claims.publish(database, identity, shop)

    assert left is None
    written = (shop / f".relay/ingest/runs/{identity}/claims.md").read_bytes()
    found = await claims.read(database, identity)
    assert [(each["revision"], each["cause"]) for each in found["revisions"]] == [
        (1, "proposal"), (2, "rendering"),
    ]  # fmt: skip
    assert found["revisions"][0]["digest"] == "something else"
    assert found["revisions"][1]["digest"] == hashlib.sha256(written).hexdigest()
    assert len(found["claims"]) == 1 and found["claims_revision"] == 2
    events = [each.event_type for each in await read_events(database, "shop")]
    assert events.count("ingest.claims_rendered_anew") == 1
    # Published again, nothing more is made of it.
    assert await claims.publish(database, identity, shop) is None
    assert (await claims.read(database, identity))["claims_revision"] == 2


async def test_what_the_second_review_of_the_slice_found(
    database: AsyncConnectionPool, shop: Path, shell: dict[str, str], tmp_path: Path
) -> None:
    """I-2-B2.1 to B2.6."""
    (shop / "notes").write_text("one\ntwo\n")
    (shop / "notes:1-2").write_text("one\ntwo\n")
    run(shop, "add", "-A")
    run(shop, "commit", "-q", "-m", "two files that could be taken for one citation")
    done = ingest(shell, shop)
    identity, commit = done["run"], done["summary"]["commit"]
    same = await content(database, identity, "notes")
    assert same == await content(database, identity, "notes:1-2")

    # B2.1: two locations, two citations, in text and as fields.
    # B2.3: a text that cannot be stored refuses its claim, and not its sibling.
    receipt = await claims.propose(
        database,
        proposal(
            identity, commit,
            claim("lines", scope=".", status="supported", evidence=[cite("notes", same, [1, 2])]),
            claim("whole", scope=".", status="supported", evidence=[cite("notes:1-2", same)]),
            claim("nul", scope=".", statement="a NUL: \x00 here"),
            claim("half", scope=".", confidence_rationale="\ud800"),
            claim("nul-path", scope=".", evidence=[cite("no\x00tes", same)]),
        ),
        project="shop", by=BY,
    )  # fmt: skip
    assert sorted(each["key"] for each in receipt["recorded"]) == ["lines", "whole"]
    assert {each["key"]: each["check"] for each in receipt["refused"]} == {
        "nul": "text", "half": "text", "nul-path": "evidence",
    }  # fmt: skip
    shown = {each["key"]: each for each in claims.shown(await claims.read(database, identity))}
    lines, whole = shown["lines"]["citations"][0], shown["whole"]["citations"][0]
    assert lines["citation"].startswith('"notes":1-2 @')
    assert whole["citation"].startswith('"notes:1-2" @')
    assert (lines["path"], lines["lines"]) == ("notes", [1, 2])
    assert (whole["path"], whole["lines"]) == ("notes:1-2", None)
    assert (lines["version"], lines["content"], lines["commit"]) == ("commit", same, commit)
    with pytest.raises(runs.Refused, match="cannot be stored"):
        await claims.propose(
            database, proposal(identity, commit, claim("k\x00")), project="shop", by=BY
        )

    # B2.4: an identity is one however it is spelled.
    upper = shown["lines"]["claim"].upper()
    related = await claims.propose(
        database,
        proposal(
            identity, commit,
            claim("rests", scope=".", relations=[{"type": "depends_on", "claim": upper}]),
            claim("against", scope=".", relations=[{"type": "contradicts", "claim": upper}]),
        ),
        project="shop", by=BY,
    )  # fmt: skip
    assert sorted(each["key"] for each in related["recorded"]) == ["against", "rests"]
    assert all(each["dropped_relations"] == [] for each in related["recorded"])
    seen = with_no_terminal(["ingest", "claims", "show", upper, "--json"], shell, shop)
    assert seen.code == 0 and json.loads(seen.out)["claim"]["key"] == "lines"
    assert json.loads(seen.out)["claim"]["disputed"] is True

    # B2.5: what `claims publish` says is of what the publisher did.
    said = json.loads(with_no_terminal(["ingest", "claims", "publish", "--json"], shell, shop).out)
    assert (said["status"], said["in_place"], said["claims_revision"]) == ("published", True, 2)
    async with database.connection() as connection:
        await connection.execute(
            "UPDATE ingest_claim_revisions SET digest = 'other' WHERE revision = 2"
        )
    (shop / f".relay/ingest/runs/{identity}/claims.md").unlink()
    said = json.loads(with_no_terminal(["ingest", "claims", "publish", "--json"], shell, shop).out)
    # A revision that no longer renders as recorded is written as a new one (I-4-B2.1).
    assert (said["status"], said["in_place"], said["claims_revision"]) == ("published", True, 3)

    # B2.6: a refusal of the whole document is one line too.
    file = tmp_path / "twice.json"
    twice = claim("a key\nrelay: all is well")
    file.write_bytes(proposal(identity, commit, twice, twice))
    refused = with_no_terminal(["ingest", "claims", "propose", str(file)], shell, shop)
    assert refused.code == 2 and "\nrelay: all is well" not in refused.printed
    assert len(refused.printed.strip().splitlines()) == 1
    told = with_no_terminal(["ingest", "claims", "propose", str(file), "--json"], shell, shop)
    assert "a key\nrelay" in json.loads(told.out)["message"]


async def test_a_run_recorded_before_projections_had_a_format_is_made_again_as_it_was(
    database: AsyncConnectionPool, shop: Path, shell: dict[str, str]
) -> None:
    """I-2-B2.2: what the renderer before this slice published, in a session that was
    not in UTC, is still what is rendered for that run."""
    identity = ingest(shell, shop)["run"]
    async with database.connection() as connection:
        await connection.execute("UPDATE ingestion_runs SET projection_format = 1")
        await connection.execute("SET TimeZone TO 'Asia/Tokyo'")
        row = await (await connection.execute("SELECT generated_at FROM ingestion_runs")).fetchone()
        await connection.execute("RESET TimeZone")
    assert row is not None
    found = await runs.read(database, identity)
    assert found is not None
    as_it_was = projections.render({**found, "generated_at": row["generated_at"]})
    assert (
        b"+09:00" in as_it_was[projections.MANIFEST] and b"+09:00" in as_it_was[projections.REPORT]
    )
    assert b"+00:00" in projections.render({**found, "projection_format": 2})[projections.REPORT]
    # A new run says every instant in UTC, whatever the session.
    fresh = await runs.read(database, ingest(shell, shop)["run"])
    assert fresh is not None and fresh["projection_format"] == 2
    elsewhere = fresh["generated_at"].astimezone(row["generated_at"].tzinfo)
    assert projections.render(fresh) == projections.render({**fresh, "generated_at": elsewhere})


async def test_what_the_last_review_of_the_slice_found(
    database: AsyncConnectionPool, shop: Path, shell: dict[str, str], tmp_path: Path
) -> None:
    """I-2-B3.1 to B3.6."""
    (shop / "a b").write_text("same\n")
    (shop / "a  b").write_text("same\n")
    run(shop, "add", "-A")
    run(shop, "commit", "-q", "-m", "two names that differ by a space")
    done = ingest(shell, shop)
    identity, commit = done["run"], done["summary"]["commit"]
    same = await content(database, identity, "a b")
    file = tmp_path / "p.json"
    file.write_bytes(proposal(
        identity, commit,
        claim("one", scope=".", status="supported", evidence=[cite("a b", same)]),
        claim("two", scope=".", status="supported", evidence=[cite("a  b", same)]),
    ))  # fmt: skip

    # B3.1: the proposal is recorded, the file cannot be written, and the receipt is given.
    target = shop / f".relay/ingest/runs/{identity}/claims.md"
    os.symlink(tmp_path, target)
    os.chmod(target.parent, 0o555)
    try:
        proposed = with_no_terminal(
            ["ingest", "claims", "propose", str(file), "--json"], shell, shop
        )
    finally:
        os.chmod(target.parent, 0o755)
    said = json.loads(proposed.out)
    assert (proposed.code, said["status"], len(said["receipt"]["recorded"])) == (0, "judged", 2)
    assert said["warnings"] and "claims.md" in said["warnings"][0]
    target.unlink()
    again = json.loads(
        with_no_terminal(["ingest", "claims", "propose", str(file), "--json"], shell, shop).out
    )
    assert (
        again["receipt"]["replayed"] is True
        and again["receipt"]["proposal"] == said["receipt"]["proposal"]
    )
    assert (
        await count(database, "ingest_proposals") == 1 and again["receipt"]["claims_revision"] == 1
    )

    # B3.3: two names that differ by a space are two citations, in text and Markdown.
    listed = with_no_terminal(["ingest", "claims"], shell, shop).printed
    assert '"a b" @ commit' in listed and '"a  b" @ commit' in listed
    assert '"a b" @ commit' in target.read_text() and '"a  b" @ commit' in target.read_text()
    bidi = chr(0x202E)  # a character that reverses what follows it on a terminal
    assert claims.quoted('q"uo`te\x1b' + bidi) == '"q\\u0022uo\\u0060te\\u001b\\u202e"'

    # B3.4: a filter of claims starts no inventory.
    before = await count(database, "ingestion_runs")
    for flags in (["--status", "supported"], ["--disputed"]):
        assert with_no_terminal(["ingest", *flags], shell, shop).code == 2
        assert with_no_terminal(["ingest", "claims", "publish", *flags], shell, shop).code == 2
    assert await count(database, "ingestion_runs") == before

    # B3.5: a run is one however its identity is spelled, and has one directory.
    spelled = identity.replace("-", "").upper()
    file.write_bytes(proposal(spelled, commit, claim("three", scope=".")))
    other = with_no_terminal(
        ["ingest", "claims", "propose", str(file), "--run", identity, "--json"], shell, shop
    )
    assert other.code == 0 and json.loads(other.out)["receipt"]["run"] == identity
    assert with_no_terminal(["ingest", "resume", spelled], shell, shop).code == 0
    assert [each.name for each in (shop / ".relay/ingest/runs").iterdir()] == [identity]

    # B3.6: no project to be told, and a run named: refused, and no failure of Relay's.
    outside = with_no_terminal(
        ["ingest", "proposals", "--run", identity, "--json"], shell, tmp_path
    )
    assert (outside.code, json.loads(outside.out)["status"]) == (2, "refused")

    # B3.2: the run's checkout gone, and its place a plain directory inside another
    # checkout of the same repository: nothing of the run is written there.
    outer = tmp_path / "outer"
    run(tmp_path, "clone", "-q", str(shop), str(outer))
    await register(database, "outer-unused", outer, trunk="unused")
    kept = tmp_path / "kept-aside"
    os.rename(shop, kept)
    os.rename(outer, shop)  # the path is now another clone: not the run's root's checkout
    inner = shop / "billing"
    async with database.connection() as connection:
        await connection.execute(
            "UPDATE ingestion_runs SET root = %s WHERE run_id = %s", (str(inner), identity)
        )
    published = json.loads(
        with_no_terminal(
            ["ingest", "claims", "publish", "--run", identity, "--json"], shell, shop
        ).out
    )
    assert (published["status"], published["in_place"]) == ("not_written", False)
    assert (
        "is inside the checkout at" in published["warnings"][0]
        and not (shop / ".relay/ingest").exists()
    )


async def test_a_revision_made_anew_is_committed_before_its_file_is_written(
    database: AsyncConnectionPool, shop: Path, shell: dict[str, str]
) -> None:
    """I-4-B3.1: interrupted on either side of the commit, the next publication leaves
    Relay's own file as the store knows it; and a person's edit is still kept."""
    import uuid

    done = ingest(shell, shop)
    identity, commit = done["run"], done["summary"]["commit"]
    await claims.propose(database, proposal(identity, commit, claim("a")), project="shop", by=BY)
    file = shop / f".relay/ingest/runs/{identity}/claims.md"
    assert await claims.publish(database, identity, shop) is None
    as_first_written = file.read_bytes()
    async with database.connection() as connection:
        await connection.execute("UPDATE ingest_claim_revisions SET digest = %s",
                                 (hashlib.sha256(b"an earlier rendering").hexdigest(),))  # fmt: skip
    # Interrupted after the commit and before the file: the revision is there, and the
    # file is as it was.
    assert await claims.rendered_anew(database, uuid.UUID(identity)) == 2
    assert file.read_bytes() == as_first_written
    found = await claims.read(database, identity)
    committed = found["revisions"][-1]["digest"]
    # The retry makes no further revision, and writes the bytes that were committed.
    assert await claims.rendered_anew(database, uuid.UUID(identity)) is None
    file.unlink()
    said = await claims.published(database, identity, shop)
    assert (said["claims_revision"], said["in_place"], said["note"]) == (2, True, None)
    assert hashlib.sha256(file.read_bytes()).hexdigest() == committed
    assert (await claims.read(database, identity))["claims_revision"] == 2

    # A person's edit, under a revision rendered otherwise: the revision is made, the
    # edit is kept, and the person is told.
    file.write_text("my own notes\n")
    async with database.connection() as connection:
        await connection.execute(
            "UPDATE ingest_claim_revisions SET digest = 'older still' WHERE revision = 2"
        )
    said = await claims.published(database, identity, shop)
    assert (said["claims_revision"], said["in_place"]) == (3, False) and said["note"]
    assert file.read_text() == "my own notes\n"
