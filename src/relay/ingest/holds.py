"""Named hold points, for tests that kill a command where it holds (I-10, C-10).

`RELAY_TEST_PAUSE_AT` is set only by tests. A command that reaches the point it names
says so on its standard error and waits there, doing nothing, until it is killed. Unset,
or naming another point, it does nothing."""

from __future__ import annotations

import os
import sys
import time

VARIABLE = "RELAY_TEST_PAUSE_AT"


def pause(point: str) -> None:
    """Hold here, for good, if a test asked to: the command is killed where it holds."""
    if os.environ.get(VARIABLE) != point:
        return
    sys.stderr.write(f"relay: held at {point}\n")
    sys.stderr.flush()
    while True:  # pragma: no cover - ended by the test's SIGKILL
        time.sleep(60)
