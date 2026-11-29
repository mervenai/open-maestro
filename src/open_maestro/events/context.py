"""The turn-scoped ``run_id`` context variable (MAE-110, MAE-114).

Lives in ``events`` (the lowest layer) so ``EventBus.emit`` can read it
without importing ``open_maestro.turns``; ``turns.context`` re-exports it.
``TurnService.run`` sets it for the duration of a turn, and asyncio tasks
copy the context when created, so chain/swarm workers inherit it.
"""

from __future__ import annotations

from contextvars import ContextVar

run_id: ContextVar[str | None] = ContextVar("run_id", default=None)

# Payload key carrying the turn's run id on every event emitted inside a turn.
RUN_ID_KEY = "run_id"
