"""Headless turn pipeline shared by the REPL and (later) the web console (MAE-110, MAE-111).

- ``models``: ``ConversationState``, ``TurnRequest``, ``TurnSettings``, ``TurnOutcome``.
- ``service``: ``TurnService.run(req, state)``, the ``TurnRenderer`` protocol
  (progress UI and result display) and ``HeadlessRenderer``.
- ``io``: the ``OperatorIO`` protocol (MAE-111), interaction keys,
  ``OperatorCancelled`` and ``HeadlessIO``; ``terminal_io.TerminalIO`` is the REPL's.
- ``flows`` / ``repo_clarify``: the playbook-input, awaiting-rulings and
  repo-clarification dialogues, written against ``OperatorIO`` primitives.
- ``context``: the ``run_id`` context variable set for the duration of a turn.
- ``prompting``: pure helpers (task profile, prompt assembly, handoff, artifact check).
"""

from open_maestro.turns.context import new_run_id, run_id
from open_maestro.turns.io import Choice, HeadlessIO, OperatorCancelled, OperatorIO
from open_maestro.turns.models import (
    ConversationState,
    TUICancelled,
    TurnOutcome,
    TurnRequest,
    TurnSettings,
)

__all__ = [
    "Choice",
    "ConversationState",
    "HeadlessIO",
    "OperatorCancelled",
    "OperatorIO",
    "TUICancelled",
    "TurnOutcome",
    "TurnRequest",
    "TurnSettings",
    "new_run_id",
    "run_id",
]
