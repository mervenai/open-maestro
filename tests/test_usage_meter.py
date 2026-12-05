"""Tests for the per-run live usage meter (e2.1 S2, MAE-195, X-3).

Why: the console's metric strip must tick while a run streams, summing a
chain's calls instead of taking the largest one, and the last frame must equal
the run record.
What: drives ``UsageMeter`` with bus events (``runtime.usage`` estimates,
``runtime.completed``/``runtime.interrupted`` call ends, the turn result) on a
fake clock and asserts the ``run.usage`` frames it publishes.
Test: ``uv run pytest tests/test_usage_meter.py``
"""

from __future__ import annotations

from typing import Any

import pytest

from open_maestro.events.bus import EventBus
from open_maestro.runtime.base import RUNTIME_INTERRUPTED, AgentResult
from open_maestro.turns.usage_meter import RUN_USAGE, UsageMeter

RID = "01RUNMETER"


class Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def frames() -> Any:
    seen: list[dict[str, Any]] = []

    def collect(event_type: str, payload: dict[str, Any]) -> None:
        if event_type == RUN_USAGE:
            seen.append(
                {k: v for k, v in payload.items() if k != "run_id"} | {"rid": payload["run_id"]}
            )

    bus = EventBus()
    bus.on(RUN_USAGE, collect)
    yield seen
    bus.off(RUN_USAGE, collect)


def _frame(tin: int | None, tout: int | None, cost: float | None, partial: bool) -> dict[str, Any]:
    return {"rid": RID, "tokens_in": tin, "tokens_out": tout, "cost": cost, "cost_partial": partial}


async def _emit(event_type: str, run_id: str = RID, **payload: Any) -> None:
    await EventBus().emit(event_type, {"run_id": run_id, **payload})


async def test_chain_of_two_calls_sums_and_ticks(frames: list[dict[str, Any]]) -> None:
    clock = Clock()
    with UsageMeter(EventBus(), RID, clock=clock):
        await _emit("runtime.usage", input_tokens=10, output_tokens=3)
        clock.now += 2
        await _emit("runtime.usage", input_tokens=18, output_tokens=7)
        await _emit("runtime.completed", input_tokens=18, output_tokens=720, cost=0.09)
        clock.now += 2
        await _emit("runtime.usage", input_tokens=10, output_tokens=2)
        await _emit("runtime.completed", input_tokens=10, output_tokens=50, cost=0.005)
    assert frames == [
        _frame(10, 3, None, True),
        _frame(18, 7, None, True),
        # Call end: the result totals replace the estimate.
        _frame(18, 720, 0.09, False),
        _frame(28, 722, 0.09, True),
        _frame(28, 770, pytest.approx(0.095), False),
    ]
    assert [f["tokens_in"] for f in frames[:2]] == [10, 18]


async def test_estimates_are_throttled_to_one_per_second(frames: list[dict[str, Any]]) -> None:
    clock = Clock()
    with UsageMeter(EventBus(), RID, clock=clock):
        await _emit("runtime.usage", input_tokens=1, output_tokens=1)
        clock.now += 0.4
        await _emit("runtime.usage", input_tokens=2, output_tokens=2)
        clock.now += 0.4
        await _emit("runtime.usage", input_tokens=3, output_tokens=3)
        clock.now += 0.3
        await _emit("runtime.usage", input_tokens=4, output_tokens=4)
        # A call end is never throttled: it is the authoritative figure.
        await _emit("runtime.completed", input_tokens=4, output_tokens=9, cost=0.01)
    assert [(f["tokens_in"], f["cost_partial"]) for f in frames] == [
        (1, True),
        (4, True),
        (4, False),
    ]


async def test_interrupted_call_marks_cost_partial(frames: list[dict[str, Any]]) -> None:
    with UsageMeter(EventBus(), RID, clock=Clock()):
        await _emit("runtime.completed", input_tokens=5, output_tokens=40, cost=0.02)
        await _emit("runtime.usage", input_tokens=7, output_tokens=3)
        await _emit(RUNTIME_INTERRUPTED, input_tokens=7, output_tokens=3, cost=None, partial=True)
    assert frames[-1] == _frame(12, 43, 0.02, True)


async def test_result_totals_replace_the_estimate_at_the_end(frames: list[dict[str, Any]]) -> None:
    with UsageMeter(EventBus(), RID, clock=Clock()) as meter:
        await _emit("runtime.usage", input_tokens=10, output_tokens=7)
        result = AgentResult(text="ok", input_tokens=18, output_tokens=720, cost_usd=0.0938)
        await meter.finish(result)
    assert frames == [_frame(10, 7, None, True), _frame(18, 720, 0.0938, False)]


async def test_finish_keeps_usage_partial_from_the_result(frames: list[dict[str, Any]]) -> None:
    with UsageMeter(EventBus(), RID, clock=Clock()) as meter:
        await _emit("runtime.completed", input_tokens=3, output_tokens=4, cost=0.5)
        result = AgentResult(
            text="ok",
            input_tokens=3,
            output_tokens=4,
            cost_usd=0.5,
            metadata={"usage_partial": True},
        )
        await meter.finish(result)
    assert frames == [_frame(3, 4, 0.5, False), _frame(3, 4, 0.5, True)]


async def test_finish_without_usage_publishes_nothing_new(frames: list[dict[str, Any]]) -> None:
    with UsageMeter(EventBus(), RID, clock=Clock()) as meter:
        await meter.finish(AgentResult(text="dry run"))
        await meter.finish(None)
    assert frames == []


async def test_other_runs_and_detached_meter_are_ignored(frames: list[dict[str, Any]]) -> None:
    with UsageMeter(EventBus(), RID, clock=Clock()):
        await _emit("runtime.usage", run_id="01OTHER", input_tokens=1, output_tokens=1)
    await _emit("runtime.usage", input_tokens=1, output_tokens=1)
    assert frames == []


async def test_console_run_records_rising_frames_ending_at_the_record(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """X-3 on the scripted console: the run's ``.ndjson`` (H-4: what S3
    recovers from) holds ``runtime.usage`` and ``run.usage`` lines, frames
    rise with "≥" (cost_partial) while the call runs, the call end replaces the
    estimate, and the last frame equals the record and precedes run.completed."""
    pytest.importorskip("fastapi")
    from ui_console_support import (
        DESIGN_LAUNCH,
        console_client,
        design_turn,
        init_project,
        wait_run_done,
        write_script,
    )

    init_project(tmp_path)
    turn = design_turn()
    turn["events"] = [
        {"type": "runtime.usage", "payload": {"input_tokens": 400, "output_tokens": 20}},
        *turn["events"][:2],
        {
            "delay_ms": 1100,
            "type": "runtime.usage",
            "payload": {"input_tokens": 900, "output_tokens": 90},
        },
        *turn["events"][2:],
    ]
    monkeypatch.setenv("OPEN_MAESTRO_SCRIPT", str(write_script(tmp_path, [turn])))
    monkeypatch.delenv("OPEN_MAESTRO_SCRIPT_FAST", raising=False)
    async with console_client(tmp_path) as (client, app):
        rid = (await client.post("/api/runs", json=DESIGN_LAUNCH)).json()["run_id"]
        record = await wait_run_done(client, app, rid)
        events = (await client.get(f"/api/runs/{rid}/events")).json()["events"]
    names = [e["event"] for e in events]
    usage = [e for e in events if e["event"] == RUN_USAGE]
    assert names.count("runtime.usage") == 2
    assert [(f["tokens_in"], f["tokens_out"], f["cost_partial"]) for f in usage[:2]] == [
        (400, 20, True),
        (900, 90, True),
    ]
    final = usage[-1]
    assert (
        (final["tokens_in"], final["tokens_out"], final["cost"])
        == (
            record["tokens"]["input"],
            record["tokens"]["output"],
            record["cost"],
        )
        == (1200, 340, 0.0116)
    )
    assert final["cost_partial"] is False
    assert names.index("run.completed") > len(names) - 1 - names[::-1].index(RUN_USAGE)


async def test_repl_progress_prints_neither_usage_event() -> None:
    import io

    from open_maestro.events.progress import InteractiveProgressHandler

    out = io.StringIO()
    handler = InteractiveProgressHandler(file=out)
    await handler("runtime.usage", {"input_tokens": 5, "output_tokens": 1})
    await handler(RUN_USAGE, {"tokens_in": 5, "tokens_out": 1, "cost": None})
    assert out.getvalue() == ""


async def test_call_end_without_usage_counts_nothing_but_is_partial(
    frames: list[dict[str, Any]],
) -> None:
    with UsageMeter(EventBus(), RID, clock=Clock()):
        await _emit("runtime.completed", input_tokens=None, output_tokens=None, cost=None)
    assert frames == [_frame(0, 0, None, True)]
