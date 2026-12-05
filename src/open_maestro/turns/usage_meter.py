"""Per-run live usage meter: ``run.usage`` frames while a turn runs (e2.1 S2, MAE-195).

Why: claude-cli reports a call's totals only with its ``result`` event, and the
console combined calls with ``max``, so a chain's metric strip sat at 0 and
never showed a running total.
What: ``UsageMeter`` subscribes to the bus for one run. Completed calls
(``runtime.completed``/``runtime.interrupted``, the same rows the run record
sums) are added up; the call in progress contributes its latest
``runtime.usage`` estimate. Each change publishes ``run.usage {run_id,
tokens_in, tokens_out, cost, cost_partial}``: estimates at most once per
second, call ends at once (the ``result`` totals replace that call's
estimate), and ``finish(result)`` publishes the turn result's totals, so the
last frame equals the run record. ``cost_partial`` is true while a call is in
progress (its cost is unknown, its output a lower bound) or when a counted
call reported no cost. ``run.usage`` goes on the bus, so the recorder's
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
from open_maestro.runtime.base import RUNTIME_INTERRUPTED, AgentResult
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
    Test: tests/test_usage_meter.py (chain sums, throttle, interrupted call,
    result totals replace the estimate).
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
        self._live: tuple[int, int] | None = None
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
        if event_type == RUNTIME_USAGE:
            self._live = (_int(payload.get("input_tokens")), _int(payload.get("output_tokens")))
            await self._publish(self._snapshot(), throttle=True)
        elif event_type in CALL_END_EVENTS:
            self._done_in += _int(payload.get("input_tokens"))
            self._done_out += _int(payload.get("output_tokens"))
            cost = payload.get("cost")
            if isinstance(cost, int | float) and not isinstance(cost, bool):
                self._done_cost = (self._done_cost or 0.0) + cost
            else:
                self._done_partial = True
            self._done_partial |= event_type == RUNTIME_INTERRUPTED
            self._live = None
            await self._publish(self._snapshot(), throttle=False)

    def _snapshot(self) -> dict[str, Any]:
        live_in, live_out = self._live or (0, 0)
        return {
            "tokens_in": self._done_in + live_in,
            "tokens_out": self._done_out + live_out,
            "cost": self._done_cost,
            "cost_partial": self._done_partial or self._live is not None,
        }

    async def finish(self, result: AgentResult | None) -> None:
        """Why: X-3: the final frame must equal the run record, which takes the
        turn result's totals (a chain's result may fold usage no call event
        carried).
        What: publishes the result's tokens and cost (``cost_partial`` = its
        ``usage_partial``) when it reports any usage; otherwise nothing.
        Test: test_result_totals_replace_the_estimate_at_the_end."""
        if result is None or (
            result.input_tokens is None and result.output_tokens is None and result.cost_usd is None
        ):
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
