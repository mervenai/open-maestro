"""Per-call cost for resumed claude-cli sessions (MAE-226, qa-003 round 3 D-20).

Why: ``claude -p --resume <id>`` ends with a ``result`` event whose
``total_cost_usd`` and ``modelUsage`` cover the whole session so far (Claude
Code restores the session's cost state on resume); only ``usage`` (tokens) is
for this call. Round 3's research calls reported $0.2487, $0.4388 and $0.8580
for turns that cost $0.0975, $0.3240 and $0.4543. Summing calls into a run
record (MAE-225) would double-count.

What: a small ledger of the last cumulative figures seen per claude session
id (``~/.open-maestro/claude-session-costs.json``; session ids are UUIDs, and
a chain step's session, created outside ``ProjectManager``, is resumed by the
console later, so the baseline is kept where every claude-cli call passes:
the runtime). ``per_call_report`` turns a result into this call's cost and
per-model usage: fresh session -> unchanged; resumed with a baseline -> the
delta; resumed without one -> cost ``None``, ``usage_partial`` and
``cost_baseline_unknown`` (the session id), never the session total.

Test: tests/test_session_cost.py.
"""

from __future__ import annotations

import json
import logging
import tempfile
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from open_maestro.runtime.base import AgentResult
from open_maestro.runtime.stream_parse import claude_model_usage

logger = logging.getLogger(__name__)

LEDGER_FILENAME = "claude-session-costs.json"
#: Sessions remembered; the oldest by last update are dropped beyond this.
MAX_ENTRIES = 500
#: Metadata key: the resumed session whose previous total is unknown.
COST_BASELINE_UNKNOWN = "cost_baseline_unknown"
#: ``notice`` text for a resumed call whose cost could not be isolated.
BASELINE_UNKNOWN_NOTICE = (
    "cost baseline unknown for resumed session {session_id}; its cost is not counted"
)
#: A total this far below the baseline means the session's counter restarted.
_EPSILON = 1e-9


def default_ledger_path() -> Path:
    """Why/What: the user-level ledger file (``~/.open-maestro/...``).
    Test: equals Path.home() / ".open-maestro" / "claude-session-costs.json".
    """
    return Path.home() / ".open-maestro" / LEDGER_FILENAME


@dataclass(frozen=True)
class SessionTotals:
    """Why: the baseline a resumed call's cumulative figures are reduced by.
    What: the session's ``total_cost_usd`` and ``modelUsage`` rows
    (``{model: {cost, input, output}}``) as of its latest result.
    Test: SessionTotals(cost=0.1, model_usage={}) round-trips through the ledger.
    """

    cost: float
    model_usage: dict[str, dict[str, Any]] = field(default_factory=dict)


class SessionCostLedger:
    """Why: a resumed call can only report its own cost against the session's
    previous total, which must survive process restarts (the console resumes
    sessions across runs).
    What: JSON map ``session_id -> {cost, model_usage, updated}`` written
    atomically; unreadable files read as empty (no baseline, never a crash).
    Test: put then get in a new instance returns the same SessionTotals.
    """

    def __init__(self, path: Path | None = None, *, max_entries: int = MAX_ENTRIES) -> None:
        self.path = path or default_ledger_path()
        self.max_entries = max_entries

    def _load(self) -> dict[str, dict[str, Any]]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as exc:
            logger.warning("Ignoring unreadable session cost ledger %s: %s", self.path, exc)
            return {}
        sessions = data.get("sessions") if isinstance(data, dict) else None
        return {str(k): v for k, v in (sessions or {}).items() if isinstance(v, dict)}

    def get(self, session_id: str) -> SessionTotals | None:
        """Why/What: the session's last recorded totals, or None.
        Test: an unknown id -> None."""
        entry = self._load().get(session_id)
        cost = entry.get("cost") if entry else None
        if not isinstance(cost, int | float) or isinstance(cost, bool):
            return None
        usage = entry.get("model_usage") if entry else None
        return SessionTotals(cost=float(cost), model_usage=dict(usage or {}))

    def put(self, session_id: str, totals: SessionTotals) -> None:
        """Why/What: records ``totals`` for ``session_id`` and keeps the newest
        ``max_entries``; a write failure is logged, never raised.
        Test: with max_entries=3, five puts keep the last three."""
        sessions = self._load()
        sessions.pop(session_id, None)
        sessions[session_id] = {
            "cost": totals.cost,
            "model_usage": totals.model_usage,
            "updated": datetime.now(UTC).isoformat(),
        }
        if len(sessions) > self.max_entries:
            newest = sorted(sessions.items(), key=lambda kv: str(kv[1].get("updated", "")))
            sessions = dict(newest[-self.max_entries :])
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                "w", dir=self.path.parent, prefix=f".{self.path.name}-", delete=False
            ) as f:
                json.dump({"sessions": sessions}, f)
                tmp = Path(f.name)
            tmp.replace(self.path)
        except OSError as exc:
            logger.warning("Failed to save session cost ledger %s: %s", self.path, exc)


def per_call_report(
    result: AgentResult,
    stream: str,
    *,
    resumed_from: str | None,
    ledger: SessionCostLedger | None = None,
) -> dict[str, Any]:
    """Why: MAE-226: a resumed call must report only its own cost and models.
    What: returns ``claude_model_usage`` for this call and fixes
    ``result.cost_usd`` in place. With a reported total and a result session
    id, records the cumulative figures for that session. ``resumed_from``
    (the ``--resume`` id; a fork's parent) selects the baseline: known ->
    total minus baseline and per-model deltas (a total below the baseline
    means the counter restarted: kept as is); unknown -> cost None,
    ``usage_partial`` and ``cost_baseline_unknown`` in the metadata.
    Test: tests/test_session_cost.py (fresh, resumed, no baseline, fork).
    """
    total = result.cost_usd
    if total is None:
        return claude_model_usage(stream)
    ledger = ledger or SessionCostLedger()
    baseline = ledger.get(resumed_from) if resumed_from else None
    cumulative = claude_model_usage(stream)
    if result.session_id:
        ledger.put(result.session_id, SessionTotals(float(total), cumulative["model_usage"]))
    if not resumed_from:
        return cumulative
    if baseline is None:
        result.cost_usd = None
        result.metadata["usage_partial"] = True
        result.metadata[COST_BASELINE_UNKNOWN] = resumed_from
        return claude_model_usage(stream, drop_reported=True)
    if total + _EPSILON < baseline.cost:
        return cumulative  # a fork whose cost state started from zero
    result.cost_usd = total - baseline.cost
    return claude_model_usage(stream, baseline=baseline.model_usage)
