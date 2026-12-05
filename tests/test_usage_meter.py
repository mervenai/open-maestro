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


async def test_finish_without_usage_publishes_the_records_nulls(
    frames: list[dict[str, Any]],
) -> None:
    """A result with no usage records ``tokens: null, cost: null``; the last
    frame says the same (no turn result: nothing to publish)."""
    with UsageMeter(EventBus(), RID, clock=Clock()) as meter:
        await _emit("runtime.usage", input_tokens=4, output_tokens=2)
        await meter.finish(None)
        await meter.finish(AgentResult(text="dry run"))
    assert frames == [_frame(4, 2, None, True), _frame(None, None, None, False)]


async def test_concurrent_calls_sum_and_never_go_backwards(
    frames: list[dict[str, Any]],
) -> None:
    """Why: swarm workers run under ``asyncio.gather`` in one run (critique H):
    one live slot made the total whichever worker spoke last and wiped B's
    estimate when A ended. What: per-call estimates (``call_id``) are summed;
    a call end replaces only its own estimate; cost stays partial until the
    last call ends; the final frame equals the record."""
    clock = Clock()
    with UsageMeter(EventBus(), RID, clock=clock) as meter:
        await _emit("runtime.usage", input_tokens=1000, output_tokens=500, call_id="A")
        clock.now += 2
        await _emit("runtime.usage", input_tokens=2000, output_tokens=900, call_id="B")
        clock.now += 2
        await _emit("runtime.usage", input_tokens=1500, output_tokens=700, call_id="A")
        await _emit(
            "runtime.completed", input_tokens=1600, output_tokens=800, cost=0.25, call_id="A"
        )
        clock.now += 2
        await _emit("runtime.usage", input_tokens=2500, output_tokens=1000, call_id="B")
        await _emit(
            "runtime.completed", input_tokens=2600, output_tokens=1100, cost=0.5, call_id="B"
        )
        await meter.finish(
            AgentResult(text="ok", input_tokens=4200, output_tokens=1900, cost_usd=0.75)
        )
    assert frames == [
        _frame(1000, 500, None, True),
        _frame(3000, 1400, None, True),
        _frame(3500, 1600, None, True),
        _frame(3600, 1700, 0.25, True),  # A ended; B still in flight
        _frame(4100, 1800, 0.25, True),
        _frame(4200, 1900, 0.75, False),  # B ended; finish() repeats it (no new frame)
    ]
    totals = [(f["tokens_in"], f["tokens_out"]) for f in frames]
    assert totals == sorted(totals)


async def test_keyless_concurrent_calls_match_the_closest_estimate_not_above(
    frames: list[dict[str, Any]],
) -> None:
    """Why: an emitter without ``call_id`` (a third-party runtime, the critique
    repro) must not drive the total backwards. What: a keyless reading continues
    the largest keyless estimate not above it (a call's counts only grow), else
    starts a new one; a keyless call end replaces the same match."""
    clock = Clock()
    with UsageMeter(EventBus(), RID, clock=clock):
        for at, tin, tout in ((10, 1000, 500), (12, 2000, 900), (14, 1500, 700)):
            clock.now = at
            await _emit("runtime.usage", input_tokens=tin, output_tokens=tout)
        await _emit("runtime.completed", input_tokens=1600, output_tokens=800, cost=0.1)
    totals = [(f["tokens_in"], f["tokens_out"]) for f in frames]
    assert totals == sorted(totals)
    assert frames[-1] == _frame(3600, 1700, 0.1, True)


async def test_a_keyed_end_never_consumes_another_calls_estimate(
    frames: list[dict[str, Any]],
) -> None:
    """A call end for a call that streamed nothing (an SDK runtime, keyless)
    leaves a claude call's keyed estimate in place."""
    with UsageMeter(EventBus(), RID, clock=Clock()):
        await _emit("runtime.usage", input_tokens=10, output_tokens=5, call_id="A")
        await _emit("runtime.completed", input_tokens=30, output_tokens=40, cost=0.01)
    assert frames[-1] == _frame(40, 45, 0.01, True)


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


def _monotone(frames: list[dict[str, Any]]) -> bool:
    totals = [(f["tokens_in"] or 0, f["tokens_out"] or 0) for f in frames]
    return all(a[0] <= b[0] and a[1] <= b[1] for a, b in zip(totals, totals[1:], strict=False))


async def test_console_chain_last_frame_equals_the_record(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Critique M (sequential): a console chain (planner, step 1, its critic,
    step 2) on the scripted runtime streams rising ``run.usage`` frames whose
    last one equals the record's tokens and cost."""
    pytest.importorskip("fastapi")
    pytest.importorskip("sse_starlette")
    import yaml
    from test_scripted_chain import CRITIC_WARN, PROMPT, _console_project
    from ui_console_support import console_client, wait_run_done

    data = yaml.safe_load(CRITIC_WARN.read_text(encoding="utf-8"))
    for turn in data["turns"]:
        if (turn.get("for") or {}).get("planner"):
            continue
        result = turn["result"]
        half = {
            "input_tokens": (result.get("tokens_in") or 40) // 2,
            "output_tokens": (result.get("tokens_out") or 20) // 2,
        }
        turn["events"] = [{"type": "runtime.usage", "payload": half}, *turn.get("events", [])]
    script = tmp_path / "chain-usage.yaml"
    script.write_text(yaml.safe_dump(data), encoding="utf-8")
    project = _console_project(tmp_path / "proj", monkeypatch, script)
    async with console_client(project) as (client, app):
        resp = await client.post("/api/runs", json={"text": PROMPT, "chain": True})
        rid = resp.json()["run_id"]
        record = await wait_run_done(client, app, rid)
        events = (await client.get(f"/api/runs/{rid}/events")).json()["events"]
    usage = [e for e in events if e["event"] == RUN_USAGE]
    assert [e["event"] for e in events].count("runtime.usage") == 3
    assert len(usage) >= 4 and _monotone(usage)
    final = usage[-1]
    assert record["tokens"] is not None and record["cost"] is not None
    assert (final["tokens_in"], final["tokens_out"]) == (
        record["tokens"]["input"],
        record["tokens"]["output"],
    )
    assert final["cost"] == record["cost"]


async def test_turn_service_swarm_of_concurrent_workers_ends_at_the_record(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Critique M (concurrent): two swarm workers stream under
    ``asyncio.gather`` in one TurnService run; ``run.usage`` frames are the
    sum of both, never go backwards, stay partial until the last worker ends,
    and the last one equals the record's tokens and cost."""
    import asyncio
    import functools
    import uuid

    from test_turn_service import make_project

    from open_maestro.agents.loader import AgentLoader
    from open_maestro.context.budget import ContextBudget
    from open_maestro.orchestrator.swarm import SwarmPlan, SwarmPlanner, SwarmWorker
    from open_maestro.runtime import factory as factory_mod
    from open_maestro.runtime.base import CALL_ID_KEY, AgentConfig, AgentRuntime
    from open_maestro.session.store import SessionStore
    from open_maestro.turns import ConversationState, TurnRequest, TurnSettings
    from open_maestro.turns import service as service_mod
    from open_maestro.turns.service import TurnService

    root = make_project(tmp_path, monkeypatch)
    monkeypatch.setenv("MAESTRO_CRITIC_GATE", "off")
    targets = ["docs/a.md", "docs/b.md"]
    started = asyncio.Event()
    seen: list[dict[str, Any]] = []

    class Worker(AgentRuntime):
        """Each call streams two estimates under its own call id; worker 1
        waits until worker 2 has spoken, so their estimates interleave."""

        calls = 0

        @property
        def runtime_name(self) -> str:
            return "fake"

        def is_available(self) -> bool:
            return True

        async def run(self, prompt: str, config: AgentConfig | None = None) -> AgentResult:
            Worker.calls += 1
            k = Worker.calls
            call_id = uuid.uuid4().hex
            bus = EventBus()
            await bus.emit(
                "runtime.usage",
                {"input_tokens": 100 * k, "output_tokens": 10 * k, CALL_ID_KEY: call_id},
            )
            if k == 1:
                await started.wait()
            else:
                started.set()
            await asyncio.sleep(0.01 * (3 - k))
            await bus.emit(
                "runtime.usage",
                {"input_tokens": 200 * k, "output_tokens": 20 * k, CALL_ID_KEY: call_id},
            )
            target = root / targets[k - 1]
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(f"worker {k}\n", encoding="utf-8")
            return AgentResult(
                text=f"wrote {targets[k - 1]}",
                input_tokens=300 * k,
                output_tokens=30 * k,
                cost_usd=0.25 * k,
                metadata={CALL_ID_KEY: call_id},
            )

        async def run_with_hooks(self, prompt, tool_guard=None, blocked_tools=None, config=None):  # type: ignore[no-untyped-def]
            return await self.run(prompt, config=config)

        async def resume(self, session_id, prompt, config=None):  # type: ignore[no-untyped-def]
            return await self.run(prompt, config=config)

        async def fork(self, session_id, prompt, config=None):  # type: ignore[no-untyped-def]
            return await self.run(prompt, config=config)

    async def plan(self: SwarmPlanner, prompt: str, **_: Any) -> SwarmPlan:
        workers = [SwarmWorker("engineer", f"write {t}", target_file=t) for t in targets]
        return SwarmPlan(workers=workers, original_prompt=prompt)

    monkeypatch.setattr(SwarmPlanner, "plan", plan)
    monkeypatch.setattr(factory_mod, "create_runtime", lambda name=None, config=None: Worker())
    monkeypatch.setattr(service_mod, "UsageMeter", functools.partial(UsageMeter, interval=0))

    def collect(event_type: str, payload: dict[str, Any]) -> None:
        seen.append(payload)

    bus = EventBus()
    bus.on(RUN_USAGE, collect)
    try:
        service = TurnService(
            root,
            TurnSettings(no_llm_route=True, no_memory=True),
            AgentLoader.load_tiered_dirs(root.parent / "agents", None, root.parent / "no-bundled"),
            None,
            SessionStore(base_dirs=[root / ".open-maestro" / "sessions"]),
            None,
            ContextBudget(),
            bus,
            runtime_factory=lambda name, config=None: Worker(),
        )
        req = TurnRequest(
            text="Update docs/a.md and docs/b.md",
            runtime="fake",
            model="fake-model",
            agent_id="engineer",
        )
        outcome = await service.run(req, ConversationState())
    finally:
        bus.off(RUN_USAGE, collect)

    assert outcome.result is not None and outcome.result.metadata.get("swarm"), outcome
    record = yaml_record(root, outcome.run_id)
    totals = [(f["tokens_in"], f["tokens_out"]) for f in seen]
    assert _monotone(seen), totals
    assert (100, 10) in totals and (300, 30) in totals  # both estimates summed
    ends = [f for f in seen if f["cost"] is not None]
    assert ends[0]["cost_partial"] is True  # one worker ended, the other still streaming
    final = seen[-1]
    assert (final["tokens_in"], final["tokens_out"], final["cost"]) == (
        record["tokens"]["input"],
        record["tokens"]["output"],
        record["cost"],
    )
    assert (final["tokens_in"], final["tokens_out"], final["cost"]) == (900, 90, 0.75)
    assert final["cost_partial"] is False


def yaml_record(root: Any, rid: str) -> dict[str, Any]:
    import yaml

    return yaml.safe_load((root / ".open-maestro" / "runs" / f"{rid}.yaml").read_text())


async def test_keyless_end_below_another_calls_estimate_leaves_that_estimate(
    frames: list[dict[str, Any]],
) -> None:
    """Why: keyless fallback adversary: call A streams (100, 10); call B (keyless,
    streamed nothing) ends at (50, 5), below A's estimate. What: B's end must not
    consume A's estimate, so the total stays a lower bound and never drops."""
    with UsageMeter(EventBus(), RID, clock=Clock()):
        await _emit("runtime.usage", input_tokens=100, output_tokens=10)
        await _emit("runtime.completed", input_tokens=50, output_tokens=5, cost=0.01)
        await _emit("runtime.completed", input_tokens=120, output_tokens=12, cost=0.02)
    assert [(f["tokens_in"], f["tokens_out"]) for f in frames] == [(100, 10), (150, 15), (170, 17)]
    assert frames[0]["cost_partial"] and frames[1]["cost_partial"]
    assert frames[-1] == _frame(170, 17, 0.03, False)
