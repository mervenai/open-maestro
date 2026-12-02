"""The real claude-cli turn-cap result, for tests of the persona retry (MAE-249).

claude-cli ends a capped session with ``{"type": "result", "subtype":
"error_max_turns", "is_error": true, ...}`` and no ``result`` text
(``fixtures/stream/claude-edge-cases.ndjson:12``). Tests feed that event
through the real parser instead of fabricating an error string.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from open_maestro.runtime.base import AgentResult
from open_maestro.runtime.claude_cli import ClaudeCLIRuntime

EDGE_CASES = Path(__file__).parent / "fixtures" / "stream" / "claude-edge-cases.ndjson"
MAX_TURNS_LINE = 12


def max_turns_event() -> dict[str, Any]:
    """Why/What: the fixture's turn-cap result event, as a dict.
    Test: its subtype is ``error_max_turns`` and it has no ``result`` text."""
    event: dict[str, Any] = json.loads(EDGE_CASES.read_text().splitlines()[MAX_TURNS_LINE - 1])
    assert event["type"] == "result" and event["subtype"] == "error_max_turns"
    return event


def capped_cli_result(num_turns: int) -> AgentResult:
    """Why/What: the fixture event with *num_turns* (a cap of ``num_turns - 1``)
    through ``ClaudeCLIRuntime._result_from_dict``.
    Test: capped_cli_result(13).metadata["subtype"] == "error_max_turns"."""
    return ClaudeCLIRuntime._result_from_dict({**max_turns_event(), "num_turns": num_turns})
