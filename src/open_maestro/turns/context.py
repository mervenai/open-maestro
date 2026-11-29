"""Turn-scoped context (MAE-110).

``run_id`` is set by ``TurnService.run`` for the duration of a turn. Tasks
created inside the turn inherit it, so later stories (MAE-114) can tag events
without changing any emitter. Nothing reads it yet.
"""

from __future__ import annotations

import os
import time
from contextvars import ContextVar

run_id: ContextVar[str | None] = ContextVar("run_id", default=None)

_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


def new_run_id() -> str:
    """Why: run ids should sort by start time and never collide.
    What: a 26-char ULID (48-bit ms timestamp + 80 random bits, Crockford base32).
    Test: two ids are distinct, 26 chars long, and the later one sorts after.
    """
    value = (int(time.time() * 1000) << 80) | int.from_bytes(os.urandom(10), "big")
    return "".join(_CROCKFORD[(value >> shift) & 31] for shift in range(125, -1, -5))
