"""Turn-scoped context (MAE-110).

``run_id`` is set (through ``bound_run_id``) by ``TurnService.run`` and by the
one-shot CLI (MAE-162) for the duration of a turn. Tasks
created inside the turn inherit it, and ``EventBus.emit`` tags every event
emitted while it is set (MAE-114). The variable itself lives in
``events.context`` so the bus need not import this package.
"""

from __future__ import annotations

import os
import time
from collections.abc import Iterator
from contextlib import contextmanager

from open_maestro.events.context import run_id

__all__ = ["bound_run_id", "new_run_id", "run_id"]

_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


def new_run_id() -> str:
    """Why: run ids should sort by start time and never collide.
    What: a 26-char ULID (48-bit ms timestamp + 80 random bits, Crockford base32).
    Test: two ids are distinct, 26 chars long, and the later one sorts after.
    """
    value = (int(time.time() * 1000) << 80) | int.from_bytes(os.urandom(10), "big")
    return "".join(_CROCKFORD[(value >> shift) & 31] for shift in range(125, -1, -5))


@contextmanager
def bound_run_id(rid: str) -> Iterator[str]:
    """Why: every surface that runs a turn (TurnService, the one-shot CLI) must
    tag its events with the run id and must not leak it past the turn.
    What: sets ``run_id`` to ``rid`` for the ``with`` block and restores the
    previous value on any exit (exceptions and cancellation included).
    Test: inside, run_id.get() == rid; after (even after a raise), None again.
    """
    token = run_id.set(rid)
    try:
        yield rid
    finally:
        run_id.reset(token)
