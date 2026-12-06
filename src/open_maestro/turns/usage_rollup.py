"""Usage rollups over the run records (e3 S4, MAE-296, DN-e3.6 option A).

Spend is summed **per step** (``RunRecord.steps``; a record without steps is
one step of its own), so a chain whose planner ran on claude-cli and whose
steps ran on openai-sdk splits by runtime, model and cost basis. Only the
records on disk are counted: they are pruned to the newest ``DEFAULT_KEEP``,
so every rollup states its coverage (runs, oldest and newest start, the
retention limit) rather than claiming all-time totals.

Each file is parsed once per ``(name, st_mtime_ns, st_size)`` and kept as its
summed rows, so a miss re-reads only changed files and switching ``group_by``
is in-memory grouping. Results are memoised on the same state of
``runs/*.yaml``, so a finished run or a record rewritten at the same size
within one second is seen by the next call; concurrent misses for one key
share a single compute.
"""

from __future__ import annotations

import math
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


@dataclass(frozen=True)
class _Parsed:
    """One readable record, reduced to what a rollup needs."""

    run_id: str
    started: datetime
    milestone: tuple[str, str]
    units: tuple[_Unit, ...]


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
        # A hostile or corrupt record (``.nan``, ``.inf``, a negative cost)
        # must not blank or shrink its group: it counts as unpriced.
        if unit.cost is None or not math.isfinite(unit.cost) or unit.cost < 0:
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


def _group(group_by: str, parsed: _Parsed, unit: _Unit) -> tuple[str, str]:
    if group_by == "milestone":
        return parsed.milestone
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


def _parse(path: Path) -> _Parsed | None:
    """Why/What: one file's record reduced to its rows, or None when
    unreadable. Test: tests/test_usage_rollup.py (invalid records)."""
    record = RunRecordStore.load(path)
    if record is None:
        return None
    return _Parsed(record.id, record.started, milestone_group(record), tuple(_units(record)))


def _compute(
    records: list[_Parsed | None], group_by: str, since: datetime | None
) -> dict[str, Any]:
    """Why/What: one pass over the parsed records (None = unreadable, counted
    in ``invalid_records``, never raised). Test: tests/test_usage_rollup.py."""
    groups: dict[str, tuple[str, _Sums]] = {}
    totals = _Sums()
    kept = invalid = unattributed = 0
    oldest: datetime | None = None
    newest: datetime | None = None
    for parsed in records:
        if parsed is None:
            invalid += 1
            continue
        kept += 1
        if since is not None and parsed.started < since:
            continue
        oldest = parsed.started if oldest is None else min(oldest, parsed.started)
        newest = parsed.started if newest is None else max(newest, parsed.started)
        if parsed.milestone[0] == UNATTRIBUTED_KEY:
            unattributed += 1
        totals.run_ids.add(parsed.run_id)
        for unit in parsed.units:
            key, label = _group(group_by, parsed, unit)
            groups.setdefault(key, (label, _Sums()))[1].add(parsed.run_id, unit)
            totals.add(parsed.run_id, unit)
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
            # ``RunRecordStore.prune`` is only ever called with this default.
            "keep": DEFAULT_KEEP,
            # A heuristic, stated as "may" in the UI: prune leaves no trace, so
            # at the retention limit older runs may already have been pruned.
            "truncated": kept >= DEFAULT_KEEP,
            "unattributed_runs": unattributed,
        },
        "invalid_records": invalid,
    }


class UsageRollups:
    """Why: the Dashboard and Admin › Usage poll the same rollup after every
    run; re-parsing up to 200 records per request is wasted work (critique
    M2: 200 x 10 KB records took ~1.4 s per cold ``group_by``).
    What: ``rollup(runs_dir, group_by, since)`` memoised on the runs dir's
    ``_signature`` (any write, add or delete changes it), ``group_by`` and
    ``since`` (newest ``MEMO_SIZE`` kept); each file's parse is kept per
    ``(st_mtime_ns, st_size)``; concurrent misses on one key compute once.
    Test: tests/test_usage_rollup.py (memo hit; same-size rewrite; only a
    changed file is re-parsed; two threads on a cold key compute once).
    """

    def __init__(self, size: int = MEMO_SIZE) -> None:
        self._size = size
        self._memo: OrderedDict[tuple[Any, ...], dict[str, Any]] = OrderedDict()
        self._files: dict[Path, tuple[tuple[int, int], _Parsed | None]] = {}
        self._inflight: dict[tuple[Any, ...], threading.Lock] = {}
        # Sync routes run in the threadpool: two requests may race the memo.
        self._lock = threading.Lock()
        self.computed = 0
        self.parsed = 0

    def _hit(self, key: tuple[Any, ...]) -> dict[str, Any] | None:
        with self._lock:
            hit = self._memo.get(key)
            if hit is not None:
                self._memo.move_to_end(key)
            return hit

    def _records(
        self, runs_dir: Path, signature: tuple[tuple[str, int, int], ...]
    ) -> list[_Parsed | None]:
        """Why/What: every file's parse, from the per-file memo when its
        ``(st_mtime_ns, st_size)`` is unchanged; entries for files no longer
        in ``runs_dir`` are dropped. Test: see the class."""
        out: list[_Parsed | None] = []
        fresh: dict[Path, tuple[tuple[int, int], _Parsed | None]] = {}
        for name, mtime_ns, size in signature:
            path = runs_dir / name
            stamp = (mtime_ns, size)
            with self._lock:
                cached = self._files.get(path)
            if cached is None or cached[0] != stamp:
                cached = (stamp, _parse(path))
                self.parsed += 1
            fresh[path] = cached
            out.append(cached[1])
        with self._lock:
            for path in [p for p in self._files if p.parent == runs_dir]:
                del self._files[path]
            self._files.update(fresh)
        return out

    def rollup(
        self, runs_dir: Path, group_by: str, since: datetime | None = None
    ) -> dict[str, Any]:
        """Why/What: the rollup dict (``UsageRollup`` shape); raises
        ValueError for a ``group_by`` outside ``GROUP_BYS``.
        Test: see the class."""
        if group_by not in GROUP_BYS:
            raise ValueError(f"group_by must be one of {GROUP_BYS}")
        signature = _signature(runs_dir)
        key = (str(runs_dir), signature, group_by, since)
        hit = self._hit(key)
        if hit is not None:
            return hit
        with self._lock:
            flight = self._inflight.setdefault(key, threading.Lock())
        with flight:  # single-flight: a second caller waits, then hits
            hit = self._hit(key)
            if hit is not None:
                return hit
            result = _compute(self._records(runs_dir, signature), group_by, since)
            with self._lock:
                self.computed += 1
                self._memo[key] = result
                while len(self._memo) > self._size:
                    self._memo.popitem(last=False)
                self._inflight.pop(key, None)
        return result


#: The console's shared memo (``GET /api/usage``).
ROLLUPS = UsageRollups()
