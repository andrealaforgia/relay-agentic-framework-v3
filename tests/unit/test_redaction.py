"""Slice 8: redaction for the log tail. Of whole values, as the structures they are."""

from __future__ import annotations

import json

import pytest

from relay.application.redaction import Unclassifiable, known_secrets, redact, redact_text, visible

KEY = (
    "-----BEGIN OPENSSH PRIVATE KEY-----\nb3BlbnNzaC1rZXktdjEAAAAA\nAAAAB3NzaC1yc2E=\n"
    "-----END OPENSSH PRIVATE KEY-----"
)
ENVIRONMENT = {
    "PATH": "/usr/bin:/bin",
    "MY_SERVICE_TOKEN": 'tok"en\\with-escapes-1234',
    "DB_PASSWORD": "short",
    "RELAY_DATABASE_URL": "postgresql://relay:hunter2hunter2@db/relay",
    "HOME": "/home/someone",
}
SECRETS = known_secrets(ENVIRONMENT)


def test_the_values_relay_knows_are_secret_are_the_environments_by_name() -> None:
    assert set(SECRETS) == {'tok"en\\with-escapes-1234', ENVIRONMENT["RELAY_DATABASE_URL"]}
    assert "/usr/bin:/bin" not in SECRETS and "short" not in SECRETS  # too short to search for


@pytest.mark.parametrize(
    ("said", "kept", "gone"),
    [
        (
            "use sk-ant-api03-abcdefghijklmnop to call",
            "use [redacted: token] to call",
            "abcdefghij",
        ),
        ("ghp_abcdefghijklmnopqrstuvwxyz0123 here", "[redacted: token] here", "ghp_abc"),
        ("AKIAABCDEFGHIJKLMNOP", "[redacted: access key]", "AKIAABCD"),
        (
            "Authorization: Bearer abc.def.ghi-jkl",
            "Authorization: [redacted: credentials]",
            "abc.def",
        ),
        (
            "git clone https://someone:s3cretpw@host/repo.git",
            "https://[redacted: credentials]@host/repo.git",
            "s3cretpw",
        ),
        ("API_KEY=abc123 and more", "API_KEY=[redacted: value] and more", "abc123"),
        ('{"password": "pa ss"}', '"password": [redacted: value]', "pa ss"),
        (f"before\n{KEY}\nafter", "before\n[redacted: private key]\nafter", "b3BlbnNz"),
    ],
)
def test_what_has_the_shape_of_a_secret_is_masked_and_what_is_around_it_kept(
    said: str, kept: str, gone: str
) -> None:
    shown = redact_text(said)
    assert kept in shown and gone not in shown


def test_what_is_not_a_secret_is_left_as_it_is() -> None:
    plain = "commit 3f2a9c1b7d4e5f60718293a4b5c6d7e8f9012345 changed vat.py: 120 for 100"
    assert redact_text(plain, SECRETS) == plain


@pytest.mark.parametrize(
    "fragment",
    [
        "AAAAB3NzaC1yc2E=\n-----END OPENSSH PRIVATE KEY-----\nmore",
        f"x {KEY.split(chr(10))[0]}\nAAAA",
    ],
)
def test_one_edge_of_a_protected_block_cannot_be_classified(fragment: str) -> None:
    """S8-1.5: it is omitted, and not shown in part."""
    with pytest.raises(Unclassifiable):
        redact_text(fragment)


def test_a_structure_is_redacted_before_it_is_serialised() -> None:
    """S8-2.6: a known secret with a quote and a backslash in it, in a member with an
    innocent name; and a member whose name says what it is."""
    secret = ENVIRONMENT["MY_SERVICE_TOKEN"]
    given = {
        "command": f"curl -H x {secret} https://example.test",
        "notes": [secret, {"api_key": "anything at all", "depth": 3}],
        "password": "",
    }

    shown = redact(given, SECRETS)
    written = json.dumps(shown)

    assert secret not in written and json.dumps(secret)[1:-1] not in written
    assert json.loads(written)["notes"][1] == {"api_key": "[redacted: value]", "depth": 3}
    assert "curl -H x [redacted: a value of this worker's environment]" in shown["command"]
    assert shown["password"] == ""  # nothing there to mask
    # Serialised first, as an adapter may hand it: found in its escaped form too.
    assert secret not in redact_text(json.dumps(given), SECRETS)
    assert json.dumps(secret)[1:-1] not in redact_text(json.dumps(given), SECRETS)


def test_control_characters_are_shown_and_line_breaks_kept() -> None:
    assert visible("a\x1b[2Jb\nc\td") == "a\\x1b[2Jb\nc\td"


def test_a_name_is_text_too_and_a_key_by_any_name_is_known() -> None:
    """S8-S1-1.1: a known value used as a member's name; a variable called SIGNING_KEY;
    and a structure under a name that says it is a secret, masked whole."""
    environment = {"SIGNING_KEY": "sign-with-this-0123456789", "KEYBOARD": "qwerty-layout-uk"}
    secrets = known_secrets(environment)
    assert secrets == ("sign-with-this-0123456789",)
    shown = redact(
        {"sign-with-this-0123456789": 1, "credentials": {"user": "u", "pass": ["a", "b"]}},
        secrets,
    )
    assert shown == {
        "[redacted: a value of this worker's environment]": 1,
        "credentials": "[redacted: value]",
    }
