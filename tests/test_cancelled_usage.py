"""A cancelled run keeps the spend observed before the cancel (MAE-219).

qa-003 round 2, D-15: plan-001 spent about $1.46, was cancelled, and its
record said ``tokens: null, cost: null, steps: []``. Cancel is the operator's
way to stop runaway spend, so it must not also hide it. The record now totals
every runtime call that finished (``runtime.completed`` carries its usage) and
the tokens the in-flight claude call streamed (``runtime.interrupted``), with
``usage_partial: true``.
"""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
import yaml
from test_turn_service import (
    _service,
    project,  # noqa: F401 - pytest fixture
)

from open_maestro.agents.definition import AgentDefinition
from open_maestro.agents.registry import AgentRegistry
from open_maestro.events.bus import EventBus
from open_maestro.events.context import run_id
from open_maestro.orchestrator.chain import ChainExecutor
from open_maestro.orchestrator.pm import ProjectManager
from open_maestro.runtime.base import (
    CALL_ID_KEY,
    RUNTIME_INTERRUPTED,
    AgentConfig,
    AgentResult,
    AgentRuntime,
)
from open_maestro.runtime.claude_cli import ClaudeCLIRuntime
from open_maestro.runtime.stream_parse import claude_partial_usage
from open_maestro.turns import ConversationState, TurnOutcome, TurnRequest
from open_maestro.turns.records import RunRecord, RunRecorder, RunRecordStore, RunStatus


@pytest.fixture(autouse=True)
def fresh_bus():
    EventBus._instance = None
    yield
    EventBus._instance = None


def _assistant(
    msg_id: str, output: int, input_tokens: int = 3, model: str = "claude-haiku-4-5"
) -> str:
    message = {
        "id": msg_id,
        "model": model,
        "content": [{"type": "text", "text": "x"}],
        "usage": {"input_tokens": input_tokens, "output_tokens": output},
    }
    return json.dumps({"type": "assistant", "message": message}, separators=(",", ":"))


def test_partial_usage_counts_each_message_once() -> None:
    stream = "\n".join([_assistant("m1", 5), _assistant("m1", 8), _assistant("m2", 2), "junk"])
    assert claude_partial_usage(stream) == {"input": 6, "output": 10}
    assert claude_partial_usage('{"type":"system","subtype":"init"}') == {
        "input": None,
        "output": None,
    }


def _hanging_claude(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, second_model: str = "claude-haiku-4-5"
) -> None:
    """A ``claude`` that streams two assistant messages, then hangs."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    script = bin_dir / "claude"
    script.write_text(
        "#!/bin/sh\n"
        f"echo '{_assistant('m1', 40, 7)}'\n"
        f"echo '{_assistant('m2', 2, 1, second_model)}'\n"
        "exec sleep 30\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")


async def test_killed_claude_call_reports_streamed_tokens(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _hanging_claude(tmp_path, monkeypatch)
    seen: list[dict[str, Any]] = []
    texts: list[dict[str, Any]] = []
    EventBus().on(RUNTIME_INTERRUPTED, lambda _t, p: seen.append(p))
    # The stream printer forwards each assistant text block as runtime.text,
    # so two of them mean both lines are in the runtime's buffer.
    EventBus().on("runtime.text", lambda _t, p: texts.append(p))
    usage: list[dict[str, Any]] = []
    EventBus().on("runtime.usage", lambda _t, p: usage.append(p))

    task = asyncio.create_task(ClaudeCLIRuntime().run("go", AgentConfig(model="claude-haiku")))
    for _ in range(500):
        if len(texts) >= 2:
            break
        await asyncio.sleep(0.01)
    assert len(texts) == 2
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    # e2.1 S2: the interrupted end names the call its runtime.usage estimates named.
    call_ids = {p[CALL_ID_KEY] for p in usage} | {p.pop(CALL_ID_KEY) for p in seen}
    assert len(call_ids) == 1 and usage
    assert seen == [
        {
            "runtime": "claude-cli",
            "model": "claude-haiku-4-5-20251001",
            "input_tokens": 8,
            "output_tokens": 42,
            "cost": None,
            "partial": True,
            "models_seen": ["claude-haiku-4-5"],
        }
    ]


async def _start_and_wait(texts: list[dict[str, Any]]) -> asyncio.Task[AgentResult]:
    task = asyncio.create_task(ClaudeCLIRuntime().run("go", AgentConfig(model="claude-haiku")))
    for _ in range(500):
        if len(texts) >= 2:
            break
        await asyncio.sleep(0.01)
    assert len(texts) == 2
    return task


async def test_killed_call_names_an_off_pin_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """MAE-217 review: a killed run can still name the model it left the pin for."""
    _hanging_claude(tmp_path, monkeypatch, second_model="claude-sonnet-5-5")
    seen: list[dict[str, Any]] = []
    texts: list[dict[str, Any]] = []
    EventBus().on(RUNTIME_INTERRUPTED, lambda _t, p: seen.append(p))
    EventBus().on("runtime.text", lambda _t, p: texts.append(p))
    task = await _start_and_wait(texts)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    (payload,) = seen
    assert payload["models_seen"] == ["claude-haiku-4-5", "claude-sonnet-5-5"]
    assert payload["off_pin_models"] == {"claude-sonnet-5-5": None}


async def test_interrupted_usage_survives_a_second_cancel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A second cancel while the interrupted event is being delivered must not drop it."""
    _hanging_claude(tmp_path, monkeypatch)
    started = asyncio.Event()
    delivered: list[dict[str, Any]] = []
    texts: list[dict[str, Any]] = []

    async def slow_handler(_t: str, payload: dict[str, Any]) -> None:
        started.set()
        await asyncio.sleep(0.05)
        delivered.append(payload)

    EventBus().on(RUNTIME_INTERRUPTED, slow_handler)
    EventBus().on("runtime.text", lambda _t, p: texts.append(p))
    task = await _start_and_wait(texts)
    task.cancel()
    await asyncio.wait_for(started.wait(), timeout=10)
    task.cancel()  # the operator presses cancel again
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.sleep(0.1)
    assert [p["output_tokens"] for p in delivered] == [42]


async def test_timed_out_claude_call_keeps_streamed_tokens(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _hanging_claude(tmp_path, monkeypatch)
    result = await ClaudeCLIRuntime(timeout_seconds=1).run("go", AgentConfig(model="claude-haiku"))
    assert result.is_error and "timed out" in result.text
    assert (result.input_tokens, result.output_tokens) == (8, 42)
    assert result.cost_usd is None and result.metadata["usage_partial"] is True
    assert result.metadata["models_seen"] == ["claude-haiku-4-5"]


async def _ended_record(
    tmp_path: Path,
    events: list[tuple[str, dict[str, Any]]],
    *,
    outcome: TurnOutcome | None = None,
) -> dict[str, Any]:
    """The record of a turn that emits ``events``, then ends with ``outcome``
    (None: the turn task itself is cancelled)."""
    store = RunRecordStore(tmp_path)
    bus = EventBus()
    record = RunRecord(id="C1", runtime="claude-cli", model="claude-haiku")
    token = run_id.set("C1")
    try:
        with RunRecorder(store, bus, record) as recorder:
            for name, payload in events:
                await bus.emit(name, payload)
            if outcome is None:
                raise asyncio.CancelledError
            recorder.outcome = outcome
    except asyncio.CancelledError:
        pass
    finally:
        run_id.reset(token)
    return yaml.safe_load(store.path("C1").read_text(encoding="utf-8"))


RESEARCH_DONE = (
    "runtime.completed",
    {
        "runtime": "claude-cli",
        "agent_id": "research",
        "is_error": False,
        "model": "claude-haiku-4-5-20251001",
        "input_tokens": 10,
        "output_tokens": 753,
        "cost": 0.5913,
    },
)
WRITER_KILLED = (
    RUNTIME_INTERRUPTED,
    {
        "runtime": "claude-cli",
        "model": "claude-haiku-4-5-20251001",
        "input_tokens": 4,
        "output_tokens": 210,
        "cost": None,
        "partial": True,
    },
)


async def test_cancelled_run_keeps_completed_and_in_flight_usage(tmp_path: Path) -> None:
    """The plan-001 shape: research finished, the writer handoff was killed."""
    data = await _ended_record(
        tmp_path,
        [("agent.selected", {"agent_id": "javascript-engineer"}), RESEARCH_DONE, WRITER_KILLED],
    )
    assert data["status"] == "cancelled"
    assert [(s["index"], s["agent"], s["cost"]) for s in data["steps"]] == [
        (1, "research", 0.5913),
        (2, "javascript-engineer (interrupted)", None),
    ]
    assert data["steps"][1]["tokens"] == {"input": 4, "output": 210}
    assert data["tokens"] == {"input": 14, "output": 963}
    assert data["cost"] == pytest.approx(0.5913)
    assert data["usage_partial"] is True


async def test_cancel_with_only_an_interrupted_call_still_records_tokens(tmp_path: Path) -> None:
    data = await _ended_record(tmp_path, [WRITER_KILLED])
    assert data["tokens"] == {"input": 4, "output": 210}
    assert data["cost"] is None and data["usage_partial"] is True


async def test_cancelled_outcome_without_result_is_filled_too(tmp_path: Path) -> None:
    """TurnService's own Esc path: an outcome with cancelled=True and no result."""
    data = await _ended_record(
        tmp_path,
        [RESEARCH_DONE],
        outcome=TurnOutcome(run_id="C1", cancelled=True, executed=True),
    )
    assert data["status"] == "cancelled"
    assert data["cost"] == pytest.approx(0.5913) and data["usage_partial"] is True


async def test_cancelled_off_pin_spend_is_reported(tmp_path: Path) -> None:
    name, payload = RESEARCH_DONE
    off_pin = (
        name,
        {
            **payload,
            "models_seen": ["claude-haiku-4-5", "claude-opus-5-5"],
            "off_pin_models": {"claude-opus-5-5": 0.34},
        },
    )
    data = await _ended_record(tmp_path, [off_pin])
    assert data["runtime_mismatch"] is True
    assert "claude-opus-5-5 $0.3400" in data["notices"][0]


async def test_completed_run_ignores_the_call_ledger(tmp_path: Path) -> None:

    data = await _ended_record(
        tmp_path,
        [RESEARCH_DONE],
        outcome=TurnOutcome(
            run_id="C1",
            result=AgentResult(text="ok", cost_usd=0.7, input_tokens=1, output_tokens=2),
            executed=True,
        ),
    )
    assert data["status"] == "completed"
    assert data["cost"] == pytest.approx(0.7) and data["steps"] == []
    assert data["usage_partial"] is False


async def test_cancelled_turn_without_calls_stays_empty(tmp_path: Path) -> None:
    data = await _ended_record(tmp_path, [])
    assert (data["tokens"], data["cost"], data["steps"], data["usage_partial"]) == (
        None,
        None,
        [],
        False,
    )


async def test_turn_service_cancel_records_the_in_flight_tokens(project: Path) -> None:  # noqa: F811
    """End to end: the runtime reports its interrupted call, then the turn
    task is cancelled from outside (the console's Cancel run)."""
    started = asyncio.Event()

    async def interrupted_then_block() -> None:
        await EventBus().emit(*WRITER_KILLED)
        started.set()
        await asyncio.Event().wait()

    service = _service(project, [], on_call=interrupted_then_block)
    task = asyncio.create_task(
        service.run(TurnRequest(text="hello", runtime="fake", chain=False), ConversationState())
    )
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    (path,) = (project / ".open-maestro" / "runs").glob("*.yaml")
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert data["status"] == RunStatus.CANCELLED.value
    assert data["tokens"] == {"input": 4, "output": 210}
    assert data["usage_partial"] is True


class _PlanningRuntime(AgentRuntime):
    """Answers every call (the planner's included) with fixed usage."""

    @property
    def runtime_name(self) -> str:
        return "fake"

    async def run(self, prompt: str, config: AgentConfig | None = None) -> AgentResult:
        return AgentResult(text="no plan", cost_usd=0.2, input_tokens=5, output_tokens=6)

    async def run_with_hooks(self, prompt, tool_guard=None, blocked_tools=None, config=None):
        return await self.run(prompt, config)

    async def resume(self, session_id, prompt, config=None):
        return await self.run(prompt, config)


async def test_planner_usage_is_reported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A chained turn's planner call emits its usage before any step runs."""
    monkeypatch.chdir(tmp_path)
    seen: list[dict[str, Any]] = []
    bus = EventBus()
    bus.on("runtime.completed", lambda _t, p: seen.append(p))
    agent = AgentDefinition(id="engineer", name="E", role="engineer", tools=["Write"])
    pm = ProjectManager(
        runtime=_PlanningRuntime(),
        registry=AgentRegistry({"engineer": agent}),
        event_bus=bus,
        critic_gate=False,
    )
    executed = AgentResult(text="chain ok", metadata={"chain": True, "steps": []})
    with patch.object(ChainExecutor, "execute", AsyncMock(return_value=executed)):
        await pm.handle("build the thing", agent_id="engineer", chain=True, swarm=False)
    planner = [p for p in seen if p["agent_id"] == "planner"]
    assert planner and planner[0]["cost"] == 0.2 and planner[0]["input_tokens"] == 5
