"""A commit Relay has judged stays available to Relay, whatever happens to the ref that
first made it reachable."""

from __future__ import annotations

import asyncio
import socket
import subprocess
from pathlib import Path

import pytest

from relay.git.checkout import (
    CheckoutFailed,
    RemoteRejected,
    RemoteUnavailable,
    refs_under,
    resolve_ref,
)
from relay.git.mirror import Mirror, NotFastForward
from tests.integration.fixtures import (
    VAT_APPLIES_STANDARD_RATE,
    VAT_RETURNS_NET,
    commit,
    publish_attempt,
    publish_tag_as_attempt,
)

ATTEMPT = "refs/relay/attempts/vat-calculator/B1/1"


def git(repository: Path, *arguments: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repository), *arguments], check=True, capture_output=True, text=True
    ).stdout.strip()


def expire_everything_unreachable(repository: Path) -> None:
    git(repository, "reflog", "expire", "--expire=now", "--all")
    git(repository, "gc", "--quiet", "--prune=now")


def subject_with_candidate(tmp_path: Path) -> tuple[Path, str, str]:
    repository = tmp_path / "subject"
    trunk = commit(repository, {"vat.py": VAT_RETURNS_NET})
    candidate = publish_attempt(
        repository, "B1", 1, {"vat.py": VAT_APPLIES_STANDARD_RATE}, on=trunk
    )
    return repository, trunk, candidate


async def test_a_pinned_commit_survives_the_builder_moving_the_ref_and_git_pruning(
    tmp_path: Path,
) -> None:
    repository, trunk, candidate = subject_with_candidate(tmp_path)
    mirror = Mirror(tmp_path / "control-plane" / "vat.git")
    await mirror.pin_from(str(repository), ATTEMPT, candidate)

    publish_attempt(repository, "B1", 1, {"vat.py": "print('something else')\n"}, on=trunk)
    restarted = Mirror(tmp_path / "control-plane" / "vat.git")
    expire_everything_unreachable(tmp_path / "control-plane" / "vat.git")

    assert await restarted.holds(candidate)
    exported = await restarted.export(candidate, tmp_path / "exported")
    assert (exported / "vat.py").read_text() == VAT_APPLIES_STANDARD_RATE
    assert sorted(entry.name for entry in exported.iterdir()) == ["vat.py"]


async def test_publishing_creates_exactly_one_ref_and_leaves_the_rest_alone(tmp_path: Path) -> None:
    repository, trunk, candidate = subject_with_candidate(tmp_path)
    mirror = Mirror(tmp_path / "control-plane" / "vat.git")
    await mirror.pin_from(str(repository), ATTEMPT, candidate)
    before = git(repository, "for-each-ref")

    await mirror.publish(str(repository), candidate, "refs/relay/candidates/vat-calculator/B1/1")

    after = git(repository, "for-each-ref").splitlines()
    assert sorted(set(after) - set(before.splitlines())) == [
        f"{candidate} commit\trefs/relay/candidates/vat-calculator/B1/1"
    ]
    assert set(before.splitlines()) <= set(after)
    assert git(repository, "rev-parse", "refs/heads/main") == trunk


async def test_publishing_refuses_to_replace_an_existing_ref(tmp_path: Path) -> None:
    repository, trunk, candidate = subject_with_candidate(tmp_path)
    mirror = Mirror(tmp_path / "control-plane" / "vat.git")
    await mirror.pin_from(str(repository), ATTEMPT, candidate)
    git(repository, "update-ref", "refs/relay/candidates/vat-calculator/B1/1", trunk)

    with pytest.raises(CheckoutFailed):
        await mirror.publish(
            str(repository), candidate, "refs/relay/candidates/vat-calculator/B1/1"
        )

    assert git(repository, "rev-parse", "refs/relay/candidates/vat-calculator/B1/1") == trunk


async def test_a_ref_that_is_not_at_the_expected_commit_is_not_pinned(tmp_path: Path) -> None:
    repository, trunk, candidate = subject_with_candidate(tmp_path)
    mirror = Mirror(tmp_path / "control-plane" / "vat.git")

    with pytest.raises(CheckoutFailed, match="moved"):
        await mirror.pin_from(str(repository), ATTEMPT, trunk)

    assert not await mirror.holds(candidate)
    assert git(tmp_path / "control-plane" / "vat.git", "for-each-ref") == ""


async def test_a_tag_is_not_pinned_as_a_candidate(tmp_path: Path) -> None:
    repository, trunk, _ = subject_with_candidate(tmp_path)
    tag_object = publish_tag_as_attempt(repository, "B1", 2, pointing_at=trunk)
    mirror = Mirror(tmp_path / "control-plane" / "vat.git")

    with pytest.raises(CheckoutFailed, match="not a commit"):
        await mirror.pin_from(
            str(repository), "refs/relay/attempts/vat-calculator/B1/2", tag_object
        )

    assert git(tmp_path / "control-plane" / "vat.git", "for-each-ref") == ""


def replace_with_a_commit_that_has_no_history(mirror_path: Path, commit: str) -> None:
    tree = git(mirror_path, "rev-parse", f"{commit}^{{tree}}")
    rootless = subprocess.run(
        ["git", "-C", str(mirror_path), "commit-tree", tree, "-m", "no parents"],
        check=True,
        capture_output=True,
        text=True,
        env={
            "GIT_AUTHOR_NAME": "x",
            "GIT_AUTHOR_EMAIL": "x@relay.test",
            "GIT_COMMITTER_NAME": "x",
            "GIT_COMMITTER_EMAIL": "x@relay.test",
            "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin",
        },
    ).stdout.strip()
    git(mirror_path, "replace", commit, rootless)


async def test_a_replacement_object_cannot_change_what_a_recorded_hash_means(
    tmp_path: Path,
) -> None:
    repository, trunk, candidate = subject_with_candidate(tmp_path)
    mirror_path = tmp_path / "control-plane" / "vat.git"
    mirror = Mirror(mirror_path)
    await mirror.pin_from(str(repository), ATTEMPT, candidate)
    replace_with_a_commit_that_has_no_history(mirror_path, candidate)
    assert git(mirror_path, "rev-list", "--count", candidate) == "1", "the replacement is in force"

    assert await mirror.descends(candidate, trunk)
    exported = await mirror.export(candidate, tmp_path / "exported")
    assert (exported / "vat.py").read_text() == VAT_APPLIES_STANDARD_RATE


async def test_ancestry_is_answered_from_the_mirror(tmp_path: Path) -> None:
    repository, trunk, candidate = subject_with_candidate(tmp_path)
    mirror = Mirror(tmp_path / "control-plane" / "vat.git")
    await mirror.pin_from(str(repository), ATTEMPT, candidate)

    assert await mirror.descends(candidate, trunk)
    assert not await mirror.descends(trunk, candidate)


async def test_a_push_to_a_repository_that_is_not_there_is_unavailable_not_refused(
    tmp_path: Path,
) -> None:
    repository, _, candidate = subject_with_candidate(tmp_path)
    mirror = Mirror(tmp_path / "control-plane" / "vat.git")
    await mirror.pin_from(str(repository), ATTEMPT, candidate)

    with pytest.raises(RemoteUnavailable):
        await mirror.publish(str(tmp_path / "nowhere"), candidate, "refs/relay/candidates/x/B1/1")


async def test_a_hook_that_declines_is_a_refusal_by_the_remote_with_its_reason(
    tmp_path: Path,
) -> None:
    repository, _, candidate = subject_with_candidate(tmp_path)
    hook = repository / ".git" / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\necho 'not here' >&2\nexit 1\n")
    hook.chmod(0o755)
    mirror = Mirror(tmp_path / "control-plane" / "vat.git")
    await mirror.pin_from(str(repository), ATTEMPT, candidate)

    with pytest.raises(RemoteRejected, match="hook declined"):
        await mirror.publish(str(repository), candidate, "refs/relay/candidates/x/B1/1")


async def test_an_existing_ref_is_neither_a_refusal_nor_an_outage(tmp_path: Path) -> None:
    repository, trunk, candidate = subject_with_candidate(tmp_path)
    git(repository, "update-ref", "refs/relay/candidates/x/B1/1", trunk)
    mirror = Mirror(tmp_path / "control-plane" / "vat.git")
    await mirror.pin_from(str(repository), ATTEMPT, candidate)

    with pytest.raises(CheckoutFailed) as failure:
        await mirror.publish(str(repository), candidate, "refs/relay/candidates/x/B1/1")

    assert type(failure.value) is CheckoutFailed


async def test_recovery_that_could_not_finish_looking_does_not_say_the_commit_is_gone(
    tmp_path: Path,
) -> None:
    repository, _, candidate = subject_with_candidate(tmp_path)
    mirror = Mirror(tmp_path / "control-plane" / "vat.git")

    with pytest.raises(RemoteUnavailable):
        await mirror.recover(
            str(repository), candidate, ["refs/relay/attempts/gone/B1/1", ATTEMPT + "-x"]
        )
    assert await mirror.recover(str(repository), candidate, ["refs/heads/main"]) is False
    assert await mirror.recover(str(repository), candidate, [ATTEMPT]) is True


async def test_a_repository_that_cannot_be_listed_is_unavailable(tmp_path: Path) -> None:
    with pytest.raises(RemoteUnavailable):
        await refs_under(str(tmp_path / "nowhere"), "refs/relay/attempts/")
    with pytest.raises(RemoteUnavailable):
        await resolve_ref(str(tmp_path / "nowhere"), "refs/heads/main")


RELEASE = "refs/heads/release"


async def test_a_ref_is_advanced_from_the_expected_commit_to_a_pinned_descendant(
    tmp_path: Path,
) -> None:
    repository, trunk, candidate = subject_with_candidate(tmp_path)
    git(repository, "update-ref", RELEASE, trunk)
    mirror = Mirror(tmp_path / "control-plane" / "vat.git")
    await mirror.pin_from(str(repository), ATTEMPT, candidate)

    await mirror.advance(str(repository), candidate, RELEASE, expected=trunk, timeout=30)

    assert git(repository, "rev-parse", RELEASE) == candidate


async def test_a_ref_is_never_advanced_to_a_commit_that_does_not_build_on_it(
    tmp_path: Path,
) -> None:
    """The lease alone would let Git replace the ref with unrelated history."""
    repository, trunk, candidate = subject_with_candidate(tmp_path)
    sibling = publish_attempt(repository, "B1", 2, {"vat.py": "print('sibling')\n"}, on=trunk)
    git(repository, "update-ref", RELEASE, sibling)
    mirror = Mirror(tmp_path / "control-plane" / "vat.git")
    await mirror.pin_from(str(repository), ATTEMPT, candidate)
    await mirror.pin_from(str(repository), ATTEMPT[:-1] + "2", sibling)

    with pytest.raises(NotFastForward):
        await mirror.advance(str(repository), candidate, RELEASE, expected=sibling, timeout=30)

    assert git(repository, "rev-parse", RELEASE) == sibling


async def test_a_ref_that_is_not_where_it_was_expected_is_left_alone(tmp_path: Path) -> None:
    repository, trunk, candidate = subject_with_candidate(tmp_path)
    sibling = publish_attempt(repository, "B1", 2, {"vat.py": "print('sibling')\n"}, on=trunk)
    git(repository, "update-ref", RELEASE, sibling)
    mirror = Mirror(tmp_path / "control-plane" / "vat.git")
    await mirror.pin_from(str(repository), ATTEMPT, candidate)

    with pytest.raises(RemoteRejected):
        await mirror.advance(str(repository), candidate, RELEASE, expected=trunk, timeout=30)

    assert git(repository, "rev-parse", RELEASE) == sibling


async def test_a_push_that_gets_no_answer_in_time_is_reported_as_unanswered(
    tmp_path: Path,
) -> None:
    repository, trunk, candidate = subject_with_candidate(tmp_path)
    git(repository, "update-ref", RELEASE, trunk)
    hook = repository / ".git" / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\nsleep 5\n")
    hook.chmod(0o755)
    mirror = Mirror(tmp_path / "control-plane" / "vat.git")
    await mirror.pin_from(str(repository), ATTEMPT, candidate)

    with pytest.raises(RemoteUnavailable, match="no answer"):
        await mirror.advance(str(repository), candidate, RELEASE, expected=trunk, timeout=0.5)


async def test_nothing_is_sent_when_the_caller_declines_at_the_last_moment(
    tmp_path: Path,
) -> None:
    repository, trunk, candidate = subject_with_candidate(tmp_path)
    git(repository, "update-ref", RELEASE, trunk)
    mirror = Mirror(tmp_path / "control-plane" / "vat.git")
    await mirror.pin_from(str(repository), ATTEMPT, candidate)

    async def decline() -> bool:
        return False

    sent = await mirror.advance(
        str(repository), candidate, RELEASE, expected=trunk, timeout=30, about_to_send=decline
    )

    assert sent is False
    assert git(repository, "rev-parse", RELEASE) == trunk


async def test_the_caller_is_not_asked_to_send_what_cannot_be_checked_locally(
    tmp_path: Path,
) -> None:
    repository, trunk, candidate = subject_with_candidate(tmp_path)
    mirror = Mirror(tmp_path / "control-plane" / "vat.git")
    await mirror.pin_from(str(repository), ATTEMPT, candidate)
    asked = []

    async def note() -> bool:
        asked.append(True)
        return True

    with pytest.raises(CheckoutFailed, match="expected head is not available"):
        await mirror.advance(
            str(repository), candidate, RELEASE, expected="0" * 40, timeout=30, about_to_send=note
        )
    with pytest.raises(CheckoutFailed, match="not pinned"):
        await mirror.advance(
            str(repository), trunk, RELEASE, expected=trunk, timeout=30, about_to_send=note
        )

    assert asked == []


async def test_a_ref_is_read_once_for_both_where_it_is_and_whether_it_moved_on(
    tmp_path: Path,
) -> None:
    repository, trunk, candidate = subject_with_candidate(tmp_path)
    mirror = Mirror(tmp_path / "control-plane" / "vat.git")
    await mirror.pin_from(str(repository), ATTEMPT, candidate)

    at_base = await mirror.read_ref(str(repository), ATTEMPT, base=candidate, timeout=30)
    beyond = await mirror.read_ref(str(repository), ATTEMPT, base=trunk, timeout=30)
    behind = await mirror.read_ref(str(repository), "refs/heads/main", base=candidate, timeout=30)

    assert (at_base.head, at_base.beyond_base) == (candidate, False)
    assert (beyond.head, beyond.beyond_base) == (candidate, True)
    assert (behind.head, behind.beyond_base) == (trunk, False)


async def test_a_repository_that_never_answers_a_read_is_given_up_on_in_time(
    tmp_path: Path,
) -> None:
    _, trunk, _ = subject_with_candidate(tmp_path)
    silent = socket.create_server(("127.0.0.1", 0))
    address = f"git://127.0.0.1:{silent.getsockname()[1]}/project.git"
    mirror = Mirror(tmp_path / "control-plane" / "vat.git")

    try:
        async with asyncio.timeout(3):
            with pytest.raises(RemoteUnavailable, match="no answer"):
                await mirror.read_ref(address, "refs/heads/main", base=trunk, timeout=0.5)
    finally:
        silent.close()


async def test_a_push_that_found_the_ref_already_there_did_not_move_it(tmp_path: Path) -> None:
    """I-7-B1.11: Git accepts a push to a ref that is already at the commit, and says `=`.
    That push moved nothing, and is not this installation's update of the ref."""
    repository, trunk, candidate = subject_with_candidate(tmp_path)
    git(repository, "update-ref", RELEASE, trunk)
    mirror = Mirror(tmp_path / "control-plane" / "vat.git")
    await mirror.pin_from(str(repository), ATTEMPT, candidate)
    assert mirror.updated_the_ref is False

    await mirror.advance(str(repository), candidate, RELEASE, expected=trunk, timeout=30)
    assert mirror.updated_the_ref is True

    again = Mirror(tmp_path / "control-plane" / "vat.git")
    # Someone else put it there first: what was expected is no longer where the ref is.
    assert await again.advance(str(repository), candidate, RELEASE, expected=trunk, timeout=30)
    assert again.updated_the_ref is False
    assert git(repository, "rev-parse", RELEASE) == candidate
