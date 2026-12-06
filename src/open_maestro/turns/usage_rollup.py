"""Usage rollups over the run records (e3 S4, MAE-296, DN-e3.6 option A).

Spend is summed **per step** (``RunRecord.steps``; a record without steps is
one step of its own), so a chain whose planner ran on claude-cli and whose
steps ran on openai-sdk splits by runtime, model and cost basis. Only the
records on disk are counted: they are pruned to the newest ``DEFAULT_KEEP``,
so every rollup states its coverage (runs, oldest and newest start, the
retention limit) rather than claiming all-time totals.

Results are memoised on the state of ``runs/*.yaml`` (each file's name,
``st_mtime_ns`` and ``st_size``), so a finished run or a record rewritten at
the same size within one second is seen by the next call.
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Literal, get_args

from open_maestro.runtime.base import COST_BASES
from open_maestro.timeutil import iso_z
from open_maestro.turns.records import (
    DEFAULT_KEEP,
    UNKNOWN_BASIS,
    RunRecord,
    RunRecordStore,
)

GroupBy = Literal["milestone", "agent", "model", "runtime"]
GROUP_BYS: tuple[str, ...] = get_args(GroupBy)
#: ``by_basis`` keys: the four bases plus ``unknown`` (no basis recorded).
BASIS_KEYS: tuple[str, ...] = (*COST_BASES, UNKNOWN_BASIS)
UNATTRIBUTED_KEY = "unattributed"
UNATTRIBUTED_LABEL = "Unattributed"
#: Label of an agent/model/runtime group whose steps did not record one.
NONE_LABEL = "(none)"
#: Rollups kept in the memo (one per runs dir, group_by and since).
MEMO_SIZE = 32


@dataclass(frozen=True)
class _Unit:
    """One summed row: a step, or a record that has no steps."""

    agent: str | None
    model: str | None
    runtime: str | None
    tokens_in: int | None
    tokens_out: int | None
    cost: float | None
    basis: str


@dataclass
class _Sums:
    """Why/What: running sums of one group (or the totals). Test: via ``rollup``."""

    run_ids: set[str] = field(default_factory=set)
    tokens_in: int = 0
    tokens_out: int = 0
    cost: float = 0.0
    priced: int = 0
    unpriced: int = 0
    by_basis: dict[str, float] = field(default_factory=lambda: dict.fromkeys(BASIS_KEYS, 0.0))

    def add(self, run_id: str, unit: _Unit) -> None:
        self.run_ids.add(run_id)
        self.tokens_in += unit.tokens_in or 0
        self.tokens_out += unit.tokens_out or 0
        if unit.cost is None:
            self.unpriced += 1
            return
        self.priced += 1
        self.cost += unit.cost
        self.by_basis[unit.basis] += unit.cost

    def as_dict(self) -> dict[str, Any]:
        return {
            "runs": len(self.run_ids),
            "tokens_in": self.tokens_in,
            "tokens_out": self.tokens_out,
            "cost": round(self.cost, 6) if self.priced else None,
            "priced": self.priced,
            "unpriced": self.unpriced,
            "by_basis": {k: round(v, 6) for k, v in self.by_basis.items()},
        }


def _units(record: RunRecord) -> Iterator[_Unit]:
    """Why/What: the rows one record contributes: each step (its agent falls
    back to the record's), or the record itself when it has no steps.
    Test: tests/test_usage_rollup.py (per-step sums)."""
    if not record.steps:
        basis = record.cost_basis if record.cost_basis in COST_BASES else UNKNOWN_BASIS
        tokens = record.tokens
        yield _Unit(
            record.agent,
            record.model,
            record.runtime,
            tokens.input if tokens else None,
            tokens.output if tokens else None,
            record.cost,
            basis,
        )
        return
    for step in record.steps:
        if step.cost is None and step.tokens is None and step.runtime in (None, "unknown"):
            continue  # a step that never ran: neither priced nor unpriced
        yield _Unit(
            step.agent or record.agent,
            step.model,
            step.runtime,
            step.tokens.input if step.tokens else None,
            step.tokens.output if step.tokens else None,
            step.cost,
            step.cost_basis or UNKNOWN_BASIS,
        )


def milestone_group(record: RunRecord) -> tuple[str, str]:
    """Why: critique #15: two epics may both have a milestone ``design``;
    keyed by milestone id alone their spend would merge.
    What: ``(key, label)``: ``ms:<epic>/<milestone>`` labelled
    ``<epic>/<milestone>``; an epic without a milestone ``epic:<epic>``;
    neither ``unattributed`` / ``Unattributed``.
    Test: epics "a" and "b" with milestone "m" -> keys "ms:a/m" and "ms:b/m".
    """
    epic, milestone = record.epic_id, record.milestone_id
    if milestone:
        return f"ms:{epic or ''}/{milestone}", f"{epic}/{milestone}" if epic else milestone
    if epic:
        return f"epic:{epic}", epic
    return UNATTRIBUTED_KEY, UNATTRIBUTED_LABEL


def _group(group_by: str, record: RunRecord, unit: _Unit) -> tuple[str, str]:
    if group_by == "milestone":
        return milestone_group(record)
    value = getattr(unit, group_by)
    label = value or NONE_LABEL
    return f"{group_by}:{label}", label


def _signature(runs_dir: Path) -> tuple[tuple[str, int, int], ...]:
    """Why/What: the memo key's view of the runs dir: ``(name, st_mtime_ns,
    st_size)`` of every ``*.yaml``, sorted; a file gone between glob and stat
    is left out. Test: a same-size rewrite changes ``st_mtime_ns``."""
    entries: list[tuple[str, int, int]] = []
    for path in runs_dir.glob("*.yaml"):
        try:
            st = path.stat()
        except OSError:
            continue
        entries.append((path.name, st.st_mtime_ns, st.st_size))
    return tuple(sorted(entries))


def _compute(runs_dir: Path, group_by: str, since: datetime | None) -> dict[str, Any]:
    """Why/What: one pass over the records (each loaded, summed, dropped);
    unreadable files are counted in ``invalid_records``, never raised.
    Test: tests/test_usage_rollup.py."""
    groups: dict[str, tuple[str, _Sums]] = {}
    totals = _Sums()
    kept = invalid = unattributed = 0
    oldest: datetime | None = None
    newest: datetime | None = None
    paths = sorted(runs_dir.glob("*.yaml")) if runs_dir.is_dir() else []
    for path in paths:
        record = RunRecordStore._load(path)
        if record is None:
            invalid += 1
            continue
        kept += 1
        if since is not None and record.started < since:
            continue
        oldest = record.started if oldest is None else min(oldest, record.started)
        newest = record.started if newest is None else max(newest, record.started)
        if milestone_group(record)[0] == UNATTRIBUTED_KEY:
            unattributed += 1
        totals.run_ids.add(record.id)
        for unit in _units(record):
            key, label = _group(group_by, record, unit)
            groups.setdefault(key, (label, _Sums()))[1].add(record.id, unit)
            totals.add(record.id, unit)
    rows = [{"key": k, "label": label, **s.as_dict()} for k, (label, s) in groups.items()]
    rows.sort(key=lambda r: (r["key"] == UNATTRIBUTED_KEY, -(r["cost"] or 0.0), r["label"]))
    return {
        "group_by": group_by,
        "groups": rows,
        "totals": totals.as_dict(),
        "coverage": {
            "runs": len(totals.run_ids),
            "oldest": iso_z(oldest) if oldest else None,
            "newest": iso_z(newest) if newest else None,
            "since": iso_z(since) if since else None,
            "keep": DEFAULT_KEEP,
            # At the retention limit, older runs may already have been pruned.
            "truncated": kept >= DEFAULT_KEEP,
            "unattributed_runs": unattributed,
        },
        "invalid_records": invalid,
    }


class UsageRollups:
    """Why: the Dashboard and Admin › Usage poll the same rollup after every
    run; re-parsing up to 200 records per request is wasted work.
    What: ``rollup(runs_dir, group_by, since)`` memoised on the runs dir's
    ``_signature`` (any write, add or delete changes it), ``group_by`` and
    ``since``; the newest ``MEMO_SIZE`` results are kept.
    Test: tests/test_usage_rollup.py (memo hit; invalidated by a same-size
    rewrite within one second).
    """

    def __init__(self, size: int = MEMO_SIZE) -> None:
        self._size = size
        self._memo: OrderedDict[tuple[Any, ...], dict[str, Any]] = OrderedDict()
        # Sync routes run in the threadpool: two requests may race the memo.
        self._lock = threading.Lock()
        self.computed = 0

    def rollup(
        self, runs_dir: Path, group_by: str, since: datetime | None = None
    ) -> dict[str, Any]:
        """Why/What: the rollup dict (``UsageRollup`` shape); raises
        ValueError for a ``group_by`` outside ``GROUP_BYS``.
        Test: see the class."""
        if group_by not in GROUP_BYS:
            raise ValueError(f"group_by must be one of {GROUP_BYS}")
        key = (str(runs_dir), _signature(runs_dir), group_by, since)
        with self._lock:
            hit = self._memo.get(key)
            if hit is not None:
                self._memo.move_to_end(key)
                return hit
        result = _compute(runs_dir, group_by, since)
        with self._lock:
            self.computed += 1
            self._memo[key] = result
            while len(self._memo) > self._size:
                self._memo.popitem(last=False)
        return result


#: The console's shared memo (``GET /api/usage``).
ROLLUPS = UsageRollups()
