"""Whether a call reported what it used: one rule, for the live account and for the
summary a feature freezes, so that the two never disagree about the same call."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

COUNTED = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens")


def reported_use(lines: Sequence[Any] | None) -> bool:
    """A call reported its use if any line of its record says anything was counted: one
    of the four counters with a value, a reported zero included, or a provider's own
    counters under its own names. An empty report is no report."""
    for line in lines or ():
        if not isinstance(line, Mapping):
            continue
        if any(line.get(counted) is not None for counted in COUNTED):
            return True
        own = line.get("provider_counters")
        if isinstance(own, Mapping) and own:
            return True
    return False
