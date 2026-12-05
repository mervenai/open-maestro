"""Per-run live usage meter: ``run.usage`` frames while a turn runs (e2.1 S2, MAE-195).

Why: claude-cli reports a call's totals only with its ``result`` event, and the
console combined calls with ``max``, so a chain's metric strip sat at 0 and
never showed a running total.
What: ``UsageMeter`` subscribes to the bus for one run. Completed calls
(``runtime.completed``/``runtime.interrupted``, the same rows the run record
sums) are added up; each call in progress contributes its latest
``runtime.usage`` estimate, kept apart by the payload's ``call_id`` (swarm
workers run concurrently under one run id). Each change publishes
``run.usage {run_id, tokens_in, tokens_out, cost, cost_partial}``: estimates
at most once per second, call ends at once (the call's end totals replace its
own estimate, never another call's), and ``finish(result)`` publishes the
turn result's totals (nulls when it reported none), so the last frame equals
the run record (a failed run rebuilt from call rows, MAE-219, excepted).
``cost_partial`` is true while any call is in progress (its cost is unknown,
its output a lower bound) or when a counted call reported no cost. A
``runtime.interrupted`` end counts subagent input too
(``claude_partial_usage``) while the estimate counts main-thread input only,
so the end is never below the estimate it replaces. Keyless events (an
emitter without ``call_id``) match the largest keyless estimate not above
them, since a call's counts only grow. ``run.usage`` goes on the bus, so the recorder's
``bus.on("*")`` writes it to ``<id>.ndjson`` (S3 recovers usage from it).
Test: tests/test_usage_meter.py.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from types import TracebackType
from typing import Any

from open_maestro.events.bus import EventBus
from open_maestro.events.context import RUN_ID_KEY
from open_maestro.runtime.base import CALL_ID_KEY, RUNTIME_INTERRUPTED, AgentResult
from open_maestro.runtime.stream_parse import RUNTIME_USAGE

RUN_USAGE = "run.usage"
#: Events that end one runtime call and carry its usage (MAE-219).
CALL_END_EVENTS = frozenset({"runtime.completed", RUNTIME_INTERRUPTED})
#: Minimum seconds between two estimate frames.
MIN_INTERVAL_S = 1.0


def _int(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


class UsageMeter:
    """Why: one place turns a run's per-call usage into a running total.
    What: a context manager subscribed to the bus for ``run_id``; see the
    module docstring for the frames. ``clock`` is injectable for tests.
    Test: tests/test_usage_meter.py (chain sums, concurrent calls, throttle,
    interrupted call, result totals replace the estimate).
    """

    def __init__(
        self,
        bus: EventBus,
        run_id: str,
        *,
        clock: Callable[[], float] = time.monotonic,
        interval: float = MIN_INTERVAL_S,
    ) -> None:
        self.bus = bus
        self.run_id = run_id
        self._clock = clock
        self._interval = interval
        self._done_in = 0
        self._done_out = 0
        self._done_cost: float | None = None
        self._done_partial = False
        # call_id (keyless: a counter) -> that call's latest (input, output).
        self._live: dict[str | int, tuple[int, int]] = {}
        self._keyless = 0
        self._last: dict[str, Any] | None = None
        self._last_at: float | None = None

    def __enter__(self) -> UsageMeter:
        self.bus.on("*", self._on_event)
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.bus.off("*", self._on_event)

    async def _on_event(self, event_type: str, payload: dict[str, Any]) -> None:
        if payload.get(RUN_ID_KEY) != self.run_id:
            return
        reading = (_int(payload.get("input_tokens")), _int(payload.get("output_tokens")))
        if event_type == RUNTIME_USAGE:
            self._live[self._call(payload, reading, end=False)] = reading
            await self._publish(self._snapshot(), throttle=True)
        elif event_type in CALL_END_EVENTS:
            self._done_in += reading[0]
            self._done_out += reading[1]
            cost = payload.get("cost")
            if isinstance(cost, int | float) and not isinstance(cost, bool):
                self._done_cost = (self._done_cost or 0.0) + cost
            else:
                self._done_partial = True
            self._done_partial |= event_type == RUNTIME_INTERRUPTED
            self._live.pop(self._call(payload, reading, end=True), None)
            await self._publish(self._snapshot(), throttle=False)

    def _call(self, payload: dict[str, Any], reading: tuple[int, int], *, end: bool) -> Any:
        """Why: critique H: concurrent calls must not share one estimate.
        What: the event's ``call_id``; without one, the keyless estimate it
        continues (the largest not above ``reading``), else a new keyless key
        for an estimate or None for an end (nothing of its own to replace).
        Test: test_keyless_concurrent_calls_match_the_closest_estimate_not_above."""
        key = payload.get(CALL_ID_KEY)
        if isinstance(key, str) and key:
            return key
        fits = [
            k
            for k, (tin, tout) in self._live.items()
            if isinstance(k, int) and tin <= reading[0] and tout <= reading[1]
        ]
        if fits:
            return max(fits, key=lambda k: sum(self._live[k]))
        if end:
            return None
        self._keyless += 1
        return self._keyless

    def _snapshot(self) -> dict[str, Any]:
        return {
            "tokens_in": self._done_in + sum(tin for tin, _ in self._live.values()),
            "tokens_out": self._done_out + sum(tout for _, tout in self._live.values()),
            "cost": self._done_cost,
            "cost_partial": self._done_partial or bool(self._live),
        }

    async def finish(self, result: AgentResult | None) -> None:
        """Why: X-3: the final frame must equal the run record, which takes the
        turn result's totals (a chain's result may fold usage no call event
        carried).
        What: publishes the result's tokens and cost (``cost_partial`` = its
        ``usage_partial``), nulls included as the record keeps them; nothing
        without a result.
        Test: test_result_totals_replace_the_estimate_at_the_end,
        test_finish_without_usage_publishes_the_records_nulls."""
        if result is None:
            return
        final = {
            "tokens_in": result.input_tokens,
            "tokens_out": result.output_tokens,
            "cost": result.cost_usd,
            "cost_partial": bool(result.metadata.get("usage_partial")),
        }
        await self._publish(final, throttle=False)

    async def _publish(self, frame: dict[str, Any], *, throttle: bool) -> None:
        if frame == self._last:
            return
        now = self._clock()
        if throttle and self._last_at is not None and now - self._last_at < self._interval:
            return
        self._last, self._last_at = frame, now
        await self.bus.emit(RUN_USAGE, {RUN_ID_KEY: self.run_id, **frame})
