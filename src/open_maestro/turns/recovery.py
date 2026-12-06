"""Orphaned run records: what a crashed run left in its event log (e2.1 S3, MAE-192).

A console killed with ``kill -9`` (or a power loss) never finalises its run:
``runs/<id>.yaml`` stays ``running`` and every later console showed a false
"Running" pill, although ``turns/lock.py`` already reclaims the dead lock.
``RunRecordStore.recover_orphans`` finalises such a record at console start
(OQ-e2.1-4: console start only); this module reads what the record lacks
from its ``<id>.ndjson`` sidecar (H-4):

- **ended**: the last line's ``ts`` (the last thing the run is known to have done),
  clamped to ``[started, now]`` (MAE-280);
- **usage**: per field, the larger of the last ``run.usage`` frame (S2's
  running total) and each call's latest ``runtime.usage`` estimate summed
  (per ``call_id``; keyless lines are taken as one call): estimates logged
  after the last frame still count, and both are lower bounds, so their max
  is one too. With neither, null. Recovered usage is always a lower bound
  (``usage_partial``): the call in flight when the process died never reported.
"""

from __future__ import annotations

import json
import logging
import math
from collections.abc import Collection, Iterator
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from open_maestro.timeutil import parse_stored, utc_now

logger = logging.getLogger(__name__)

RUN_USAGE = "run.usage"
RUNTIME_USAGE = "runtime.usage"
#: The error a recovered record carries (MAE-192/AC1).
PROCESS_DIED = "process died"
#: Key used for a ``runtime.usage`` line without ``call_id``.
_KEYLESS = ""
#: MAE-280 (V3-04): a sidecar line longer than this is skipped unread...
NDJSON_LINE_MAX = 1 << 20
#: ...and reading stops before this many bytes of one sidecar.
NDJSON_TOTAL_MAX = 64 << 20


@dataclass(frozen=True)
class RecoveredUsage:
    """Why/What: what an event log says about a dead run: its last event time
    and token/cost totals (each None when the log has nothing for it).
    Test: an empty log -> RecoveredUsage(None, None, None, None)."""

    last_ts: datetime | None
    tokens_in: int | None
    tokens_out: int | None
    cost: float | None


def _count(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _max(a: int | None, b: int | None) -> int | None:
    return b if a is None else a if b is None else max(a, b)


def read_ndjson(path: Path, events: Collection[str] | None = None) -> Iterator[dict[str, Any]]:
    """Why: a killed writer can leave a half line; one bad line must not hide
    the rest. MAE-280 (V3-04): a sidecar keeps whole ``tool_input`` values, so
    it is streamed, never read whole (200 MB used to cost 400 MB of RSS).
    What: yields every parsable JSON object line of ``path`` (only those whose
    ``event`` is in *events*, when given); nothing when it is missing. A line
    over ``NDJSON_LINE_MAX`` bytes is skipped without being held in memory;
    reading stops, with a warning, before passing ``NDJSON_TOTAL_MAX`` bytes.
    Test: a file ending in '{"event": "x' -> the earlier lines only;
    tests/test_run_recovery.py sidecar cases."""
    total = 0
    try:
        with path.open("rb") as handle:
            while chunk := handle.readline(NDJSON_LINE_MAX + 1):
                total += len(chunk)
                if total > NDJSON_TOTAL_MAX:
                    logger.warning("Stopped reading %s after %d bytes.", path, NDJSON_TOTAL_MAX)
                    return
                if len(chunk) > NDJSON_LINE_MAX and not chunk.endswith(b"\n"):
                    # Too long: read on to its end in bounded pieces, kept nowhere.
                    while chunk and not chunk.endswith(b"\n") and total <= NDJSON_TOTAL_MAX:
                        chunk = handle.readline(NDJSON_LINE_MAX)
                        total += len(chunk)
                    continue
                try:
                    item = json.loads(chunk)
                except ValueError:
                    continue
                if isinstance(item, dict) and (events is None or item.get("event") in events):
                    yield item
    except OSError:
        return


def usage_from_events(path: Path) -> RecoveredUsage:
    """Why: H-4: a crashed run's spend must not read as zero; S2 already
    writes ``run.usage``/``runtime.usage`` frames to the sidecar.
    What: see the module docstring. ``cost`` comes from ``run.usage`` only
    (``runtime.usage`` carries none).
    Test: tests/test_run_recovery.py (per-field max of run.usage and the
    per-call sum; runtime.usage summed per call; no usage -> nulls; last ts
    -> last_ts).
    """
    last_ts: datetime | None = None
    last_frame: dict[str, Any] | None = None
    per_call: dict[str, tuple[int, int]] = {}
    for item in read_ndjson(path):
        ts = parse_stored(item.get("ts"), "utc")
        if ts is not None:
            last_ts = ts
        event = item.get("event")
        if event == RUN_USAGE:
            last_frame = item
        elif event == RUNTIME_USAGE:
            key = str(item.get("call_id") or _KEYLESS)
            tin = _count(item.get("input_tokens")) or 0
            tout = _count(item.get("output_tokens")) or 0
            prior = per_call.get(key, (0, 0))
            per_call[key] = (max(prior[0], tin), max(prior[1], tout))
    summed = (
        (sum(c[0] for c in per_call.values()), sum(c[1] for c in per_call.values()))
        if per_call
        else (None, None)
    )
    frame = last_frame or {}
    return RecoveredUsage(
        last_ts,
        _max(_count(frame.get("tokens_in")), summed[0]),
        _max(_count(frame.get("tokens_out")), summed[1]),
        _cost(frame.get("cost")),
    )


def _cost(value: Any) -> float | None:
    """Why: MAE-280 (V3-01): ``json`` reads ``Infinity``/``NaN``, and a log
    may hold a negative cost; neither is a spend.
    What: *value* as a finite, non-negative float, else None.
    Test: _cost(0.5) == 0.5; _cost(float("inf")), _cost(-1), _cost(True) are None."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) and value >= 0 else None


def recovered_end(last_ts: datetime | None, started: datetime) -> datetime:
    """Why: MAE-280 (V3-01): a crafted log's last ``ts`` (1970, 2999) must not
    make a dead run end before it started or in the future.
    What: *last_ts* clamped to ``[started, now]``; *started* when None (or
    when *started* itself is later than now).
    Test: recovered_end(None, t0) == t0; a 2999 ts -> about now; a 1970 ts -> t0."""
    now = utc_now()
    started = min(started, now)
    return started if last_ts is None else max(started, min(last_ts, now))
