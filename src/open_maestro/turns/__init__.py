"""Headless turn pipeline shared by the REPL and (later) the web console (MAE-110).

- ``models``: ``ConversationState``, ``TurnRequest``, ``TurnSettings``, ``TurnOutcome``.
- ``service``: ``TurnService.run(req, state)`` plus ``HeadlessPrompts``, the
  interaction seam the REPL fills with ``interactive.TerminalPrompts``.
- ``context``: the ``run_id`` context variable set for the duration of a turn.
- ``prompting``: pure helpers (task profile, prompt assembly, handoff, artifact check).
"""

from open_maestro.turns.context import new_run_id, run_id
from open_maestro.turns.models import (
    ConversationState,
    TUICancelled,
    TurnOutcome,
    TurnRequest,
    TurnSettings,
)

__all__ = [
    "ConversationState",
    "TUICancelled",
    "TurnOutcome",
    "TurnRequest",
    "TurnSettings",
    "new_run_id",
    "run_id",
]
