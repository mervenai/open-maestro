"""Per-call cost for resumed Claude Code sessions (MAE-226, qa-003 round 3 D-20).

Why: ``claude -p --resume <id>`` ends with a ``result`` event whose
``total_cost_usd`` and ``modelUsage`` cover the whole session so far (Claude
Code restores the session's cost state on resume); only ``usage`` (tokens) is
for this call. Round 3's research calls reported $0.2487, $0.4388 and $0.8580
for turns that cost $0.0975, $0.3240 and $0.4543. Summing calls into a run
record (MAE-225) would double-count. The Agent SDK drives the same CLI, so
``claude-sdk`` resumes get the same treatment.

What: a small ledger of the last cumulative figures seen per Claude session
id (``~/.open-maestro/claude-session-costs.json``; session ids are UUIDs, and
a chain step's session, created outside ``ProjectManager``, is resumed by the
console later, so the baseline is kept where every call passes: the runtime).
``reduce_to_call`` turns a result into this call's cost: fresh session ->
unchanged; resumed with a baseline -> the delta (unless the figures show the
session's counter restarted); resumed without one -> cost ``None``,
``usage_partial`` and ``cost_baseline_unknown`` (the session id), never the
session total. A resumed call that never reached its result (timeout, cancel)
``forget``s its session, so the next resume is flagged instead of being
charged for both calls.

Known limits (LOW): a fork's result is reduced by its parent's baseline on
the assumption that Claude Code carries the parent's cumulative counter into
the fork; that inheritance is unverified (if the fork starts from zero its
total falls below the baseline and is kept as is, see ``_restarted``). A
session advanced outside Maestro (a manual ``claude --resume <id>``) leaves
the ledger's baseline stale, so the next Maestro call on it overcounts: its
delta includes the outside spend.

Test: tests/test_session_cost.py.
"""

from __future__ import annotations

import contextlib
import json
import logging
import tempfile
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from open_maestro.runtime.base import AgentResult
from open_maestro.runtime.stream_parse import claude_model_usage

try:  # POSIX; elsewhere the ledger is best-effort without a lock.
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None  # type: ignore[assignment]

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
#: A total more than this below the baseline means the session's counter
#: restarted (float noise in Claude Code's own sums stays under it).
_RESTART_TOLERANCE = 1e-6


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
    sessions across runs) and be shared by the console and a REPL.
    What: JSON map ``session_id -> {cost, model_usage, updated}``; updates
    hold an exclusive lock on a sidecar ``.lock`` file and replace the file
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

    @contextlib.contextmanager
    def _locked(self) -> Iterator[None]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path.with_name(f".{self.path.name}.lock"), "a") as lock:
            if fcntl is not None:
                fcntl.flock(lock, fcntl.LOCK_EX)
            yield

    def _save(self, sessions: dict[str, dict[str, Any]]) -> None:
        with tempfile.NamedTemporaryFile(
            "w", dir=self.path.parent, prefix=f".{self.path.name}-", delete=False
        ) as f:
            json.dump({"sessions": sessions}, f)
            tmp = Path(f.name)
        tmp.replace(self.path)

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
        try:
            with self._locked():
                sessions = self._load()
                sessions.pop(session_id, None)
                sessions[session_id] = {
                    "cost": totals.cost,
                    "model_usage": totals.model_usage,
                    "updated": datetime.now(UTC).isoformat(),
                }
                if len(sessions) > self.max_entries:
                    by_age = sorted(sessions.items(), key=lambda kv: str(kv[1].get("updated", "")))
                    sessions = dict(by_age[-self.max_entries :])
                self._save(sessions)
        except OSError as exc:
            logger.warning("Failed to save session cost ledger %s: %s", self.path, exc)

    def forget(self, session_id: str) -> None:
        """Why: a call that never reached its result still spent on the session;
        the next resume's delta would charge it to the wrong run.
        What: drops ``session_id`` (no-op when absent); errors are logged.
        Test: put, forget, get -> None."""
        try:
            with self._locked():
                sessions = self._load()
                if sessions.pop(session_id, None) is not None:
                    self._save(sessions)
        except OSError as exc:
            logger.warning("Failed to update session cost ledger %s: %s", self.path, exc)


@dataclass(frozen=True)
class CallReduction:
    """Why/What: how a result's per-model ``modelUsage`` relates to this call:
    subtract ``baseline`` rows (None: use as reported) or, with
    ``drop_reported``, ignore them (cumulative with no known baseline).
    Test: a fresh call -> CallReduction(None, False)."""

    baseline: dict[str, dict[str, Any]] | None = None
    drop_reported: bool = False


def _restarted(total: float, baseline: SessionTotals) -> bool:
    """Why: Claude Code may start a session's cost counter from zero (a
    resume whose cost state it did not restore, a reset session); subtracting
    the baseline then hides spend.
    What: True when the reported total is below the baseline (beyond
    ``_RESTART_TOLERANCE``). Tokens are deliberately not used: a result's
    per-call ``usage`` is unreliable (run 01M8R3QF7EHT reported usage 10/773
    against modelUsage 125/17053), so a token comparison classes correct
    deltas as restarts.
    Test: baseline 0.25, total 0.30 -> False; total 0.05 -> True.
    """
    return total + _RESTART_TOLERANCE < baseline.cost


def reduce_to_call(
    result: AgentResult,
    reported: Mapping[str, Mapping[str, Any]],
    *,
    resumed_from: str | None,
    ledger: SessionCostLedger | None = None,
) -> CallReduction:
    """Why: MAE-226: a resumed call must report only its own cost and models.
    What: fixes ``result.cost_usd`` in place and says how to read the per-model
    ``reported`` rows (``modelUsage`` as ``model_usage_rows``). With a reported
    total and a result session id, records the cumulative figures for that
    session. ``resumed_from`` (the ``--resume`` id; a fork's parent) selects
    the baseline: known -> total minus baseline and per-model deltas (a
    restarted counter, see ``_restarted``: kept as is); unknown -> cost None,
    ``usage_partial`` and ``cost_baseline_unknown`` in the metadata.
    Test: tests/test_session_cost.py (fresh, resumed, no baseline, fork).
    """
    total = result.cost_usd
    if total is None:
        return CallReduction()
    ledger = ledger or SessionCostLedger()
    baseline = ledger.get(resumed_from) if resumed_from else None
    if result.session_id:
        ledger.put(result.session_id, SessionTotals(float(total), dict(reported)))
    if not resumed_from:
        return CallReduction()
    if baseline is None:
        result.cost_usd = None
        result.metadata["usage_partial"] = True
        result.metadata[COST_BASELINE_UNKNOWN] = resumed_from
        return CallReduction(drop_reported=True)
    if _restarted(float(total), baseline):
        return CallReduction()
    result.cost_usd = total - baseline.cost
    return CallReduction(baseline=baseline.model_usage)


def per_call_report(
    result: AgentResult,
    stream: str,
    *,
    resumed_from: str | None,
    ledger: SessionCostLedger | None = None,
) -> dict[str, Any]:
    """Why/What: ``reduce_to_call`` for a claude-cli ``stream-json`` capture;
    returns ``claude_model_usage`` for this call only.
    Test: tests/test_session_cost.py test_resumed_call_names_only_its_own_off_pin_spend.
    """
    reported = claude_model_usage(stream)["model_usage"]
    how = reduce_to_call(result, reported, resumed_from=resumed_from, ledger=ledger)
    return claude_model_usage(stream, baseline=how.baseline, drop_reported=how.drop_reported)
