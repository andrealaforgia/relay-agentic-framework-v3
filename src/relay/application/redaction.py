"""Redaction for the log tail (slice 8, D-27). Applied in the worker, to a whole value as
its producer gave it, before the value is split into lines or cut to length, and before it
leaves the process.

It is best effort and says so: it masks the values Relay knows are secret, and text that
has the shape of a secret. A secret of no known shape, in no known variable, written out
by a model or a tool, passes. That is why the tail's default level carries no text."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any

# A name that suggests its value is a secret: of an environment variable, of a member of
# a structure, of an assignment in text.
SECRET_NAME = re.compile(
    r"token|secret|password|passphrase|credential|auth|api_?key|private", re.IGNORECASE
)
# A variable of the environment is also a secret by a name with KEY as a word of it:
# SIGNING_KEY, KEY_FILE. A member of a structure called `key` is too common a name to mask.
_ENVIRONMENT_NAME = re.compile(r"(^|_)KEYS?($|_)", re.IGNORECASE)
# Variables whose values are masked by name, whatever their names suggest.
ALWAYS = ("RELAY_DASHBOARD_TOKEN", "RELAY_DATABASE_URL", "RELAY_REDIS_URL")
# A known value shorter than this is not searched for: it would match by chance.
SHORTEST = 8

_BLOCK = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?-----END [A-Z0-9 ]*PRIVATE KEY-----", re.DOTALL
)
_EDGE = re.compile(r"-----(BEGIN|END) [A-Z0-9 ]*PRIVATE KEY-----")
_SHAPES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{10,}"), "[redacted: token]"),
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{20,}"), "[redacted: token]"),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"), "[redacted: token]"),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"), "[redacted: token]"),
    (re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}"), "[redacted: token]"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[redacted: access key]"),
    (
        re.compile(r"\beyJ[A-Za-z0-9_\-]{5,}\.[A-Za-z0-9_\-]{5,}\.[A-Za-z0-9_\-]{5,}"),
        "[redacted: web token]",
    ),
)
_HEADER = re.compile(
    r"(?i)\b((?:proxy-)?authorization\s*[:=]\s*)(?:(?:bearer|basic)\s+)?[^\s\"',;]+"
)
_USERINFO = re.compile(r"\b([a-z][a-z0-9+.\-]*://)[^/\s:@]+:[^/\s@]+@", re.IGNORECASE)
_ASSIGNED = re.compile(
    r"(?i)\b([A-Za-z0-9_.\-]*(?:token|secret|password|passphrase|credential|api_?key)"
    r"[A-Za-z0-9_.\-]*\"?\s*[=:]\s*)(\"(?:[^\"\\]|\\.)*\"|'[^']*'|[^\s\"',;]+)"
)


class Unclassifiable(ValueError):
    """Text that cannot be safely classified: it has one edge of a protected block and
    not the other. It is omitted, and not shown in part (S8-1.5)."""


def known_secrets(environment: Mapping[str, str]) -> tuple[str, ...]:
    """The values of this process's environment that are secrets by their names, longest
    first so that one that contains another is masked whole."""
    found = {
        value
        for name, value in environment.items()
        if len(value) >= SHORTEST
        and (name in ALWAYS or SECRET_NAME.search(name) or _ENVIRONMENT_NAME.search(name))
    }
    return tuple(sorted(found, key=len, reverse=True))


def _masked(matched: str, mask: str, keep_lines: bool) -> str:
    """What stands in place of a protected span. Where lines are kept, each line the span
    touched has a mask of its own and every line break in it stays where it was, so that
    no line after it moves: what is cited by line in the masked text is that line in the
    original (I-3.4, I-3-R2.4)."""
    return "\n".join(mask for _ in matched.split("\n")) if keep_lines else mask


def redact_text(text: str, secrets: tuple[str, ...] = (), *, keep_lines: bool = False) -> str:
    """Text with what Relay knows to be secret, and what has the shape of a secret,
    masked. Each mask says what kind of thing was there, and holds no part of it.

    Every span is found on the whole text, so a value that runs over a line break is
    found whole. With `keep_lines`, the masked text has the lines of the original."""
    known = "[redacted: a value of this worker's environment]"
    for secret in secrets:
        text = text.replace(secret, _masked(secret, known, keep_lines))
        # As it is written inside JSON, where a quote or a backslash in it is escaped
        # (S8-2.6).
        escaped = json.dumps(secret)[1:-1]
        if escaped != secret:
            text = text.replace(escaped, _masked(escaped, known, keep_lines))
    text = _BLOCK.sub(
        lambda found: _masked(found.group(0), "[redacted: private key]", keep_lines), text
    )
    if _EDGE.search(text):
        raise Unclassifiable("one edge of a private key, without the other")
    for shape, mask in _SHAPES:
        text = shape.sub(mask, text)
    text = _HEADER.sub(lambda found: f"{found.group(1)}[redacted: credentials]", text)
    text = _USERINFO.sub(lambda found: f"{found.group(1)}[redacted: credentials]@", text)
    return _ASSIGNED.sub(
        lambda found: found.group(1) + _masked(found.group(2), "[redacted: value]", keep_lines),
        text,
    )


def redact(value: Any, secrets: tuple[str, ...] = ()) -> Any:
    """A value redacted as the structure it is, before it is serialised: a member whose
    name suggests a secret has its value masked, and every string in it is redacted as the
    string it is, so that a secret is found whatever serialising would do to it (S8-2.6)."""
    if isinstance(value, str):
        return redact_text(value, secrets)
    if isinstance(value, Mapping):
        return {
            # A name is text too: a known value used as one is masked like any other
            # (S8-S1-1.1). What it names is masked whole where the name says it is a
            # secret, whatever shape it has: a string, a list, a structure.
            redact_text(str(name), secrets): (
                "[redacted: value]"
                if SECRET_NAME.search(str(name)) and member not in (None, "", [], {})
                else redact(member, secrets)
            )
            for name, member in value.items()
        }
    if isinstance(value, list | tuple):
        return [redact(each, secrets) for each in value]
    return value


def visible(text: str) -> str:
    """Control characters shown as what they are, but for the line break and the tab,
    which a line of a tail keeps: what is read in a terminal cannot move its cursor."""
    return "".join(
        each
        if each in "\n\t" or each.isprintable()
        else f"\\x{ord(each):02x}"
        if ord(each) < 256
        else f"\\u{ord(each):04x}"
        for each in text
    )
