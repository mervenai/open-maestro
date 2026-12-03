"""The blocking critic gate in the chain (e2 B1.4, MAE-132 AC2/AC4).

Spec ``docs/spec-critic-blocking.md`` §4 (the hook, the sequence), §5.2
(``critic.decision``, the run-level gate counter R3 / D-B), §8 (cases 1-10).
Build plan ``docs/build-plan-e2-gates-review.md`` X-3, DN-e2-1/2/3.

The chain proofs reuse ``tests/test_chain.py``'s ``GateRuntime`` (its critic
answers ``## Verdict: BLOCK`` to any prompt containing "Review the
implementation") and ``_run_chain`` (patches ``create_runtime``,
``select_runtime_for_task`` and ``snapshot_head``; the ``HandoffPlan`` is
passed directly, so no planner call is made).
"""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

import pytest
import test_chain
from test_chain import CriticStepRuntime, GateRuntime, RecordingBus, _run_chain

from open_maestro.agents.definition import AgentDefinition
from open_maestro.agents.registry import AgentRegistry
from open_maestro.events.bus import EventBus
from open_maestro.orchestrator import pm as pm_mod
from open_maestro.orchestrator.chain import HandoffPlan, HandoffStep
from open_maestro.orchestrator.gate_hook import (
    CRITIC_REJECTED,
    CriticGateAnswer,
    CriticGateInfo,
    GateCounter,
    fail_closed_hook,
    stop_message,
)
from open_maestro.orchestrator.pm import ProjectManager
from open_maestro.runtime.base import AgentConfig, AgentResult
from open_maestro.turns.context import bound_run_id

DETECT = "open_maestro.orchestrator.chain.critic_mod.detect_source_changes"
#: ``tests/test_chain.py``'s fixture: engineer, researcher and code-critic.
gate_registry = test_chain.gate_registry
TWO_STEPS = [
    HandoffStep(agent_id="engineer", purpose="implement the parser"),
    HandoffStep(agent_id="researcher", purpose="summarise"),
]


class WarnRuntime(GateRuntime):
    """``GateRuntime`` whose critic says WARN (spec §8 case 5)."""

    async def run(self, prompt: str, config: AgentConfig | None = None) -> AgentResult:
        if "Review the implementation" in prompt:
            self.critic_calls.append(prompt)
            return AgentResult(text="## Verdict: WARN\n\n## Findings\n- weak test in t.py:3")
        self.step_calls += 1
        return AgentResult(text="step output")


class RecordingHook:
    """A hook that records every ``CriticGateInfo`` and answers ``answer``
    (or raises ``raises``)."""

    def __init__(
        self,
        answer: CriticGateAnswer | None = None,
        raises: Exception | None = None,
    ) -> None:
        self.answer = answer or CriticGateAnswer("approve", "operator")
        self.raises = raises
        self.calls: list[CriticGateInfo] = []

    async def __call__(self, info: CriticGateInfo) -> CriticGateAnswer:
        self.calls.append(info)
        if self.raises is not None:
            raise self.raises
        return self.answer


async def _blocking_chain(
    registry: AgentRegistry,
    runtime: GateRuntime,
    hook: Any,
    steps: list[HandoffStep] | None = None,
    detect: list[Any] | None = None,
) -> tuple[AgentResult, RecordingBus]:
    """Why/What: a chain over ``steps`` (default: engineer then researcher)
    whose engineer step changes src/app.py, with ``hook`` as the gate hook."""
    bus = RecordingBus()
    with patch(DETECT, side_effect=detect or [[], [("src/app.py", 80)]]):
        result = await _run_chain(
            registry, steps or TWO_STEPS, runtime, event_bus=bus, critic_gate_hook=hook
        )
    return result, bus


# -- spec §8 case 1: the hook is awaited once, with the gate's details ----------


async def test_block_awaits_the_hook_once_with_the_gate(gate_registry: AgentRegistry) -> None:
    hook = RecordingHook()
    await _blocking_chain(gate_registry, GateRuntime(), hook)
    assert hook.calls == [
        CriticGateInfo(
            gate=1,
            step=1,
            total=2,
            agent_id="engineer",
            verdict="BLOCK",
            files=["src/app.py"],
            findings=[{"loc": "src/app.py:12", "text": "hardcoded secret in src/app.py:12"}],
            critic="code-critic",
        )
    ]


# -- case 2: approve -> step 2 runs; one critic.decision approved ----------------


async def test_approve_continues_and_emits_one_decision(gate_registry: AgentRegistry) -> None:
    runtime = GateRuntime()
    result, bus = await _blocking_chain(gate_registry, runtime, RecordingHook())

    assert runtime.step_calls == 2
    assert not result.is_error
    assert bus.payloads("critic.decision") == [
        {"n": 1, "decision": "approved", "note": None, "decided_by": "operator"}
    ]
    # Spec §2: a chain-step gate under --critic-blocking is ``mode: blocking``.
    (gate,) = bus.payloads("chain.critic_gate")
    assert gate["mode"] == "blocking"
    # §4.2 steps 3 and 7: the pause sits after the gate and before step 1 completes.
    names = [e for e, _ in bus.events if e != "notice"]
    assert names.index("chain.critic_gate") < names.index("critic.decision")
    assert names.index("critic.decision") < names.index("chain.step_completed")
    starts = [p["step"] for p in bus.payloads("chain.step_started")]
    assert starts == [1, 2]


# -- case 3: reject -> step 2 never runs; critic_rejected; step 1 kept ----------


async def test_reject_stops_the_chain(gate_registry: AgentRegistry) -> None:
    runtime = GateRuntime()
    hook = RecordingHook(CriticGateAnswer("reject", "operator"))
    result, bus = await _blocking_chain(gate_registry, runtime, hook)

    assert runtime.step_calls == 1
    assert result.is_error
    assert result.metadata["error"] == CRITIC_REJECTED
    assert result.metadata[CRITIC_REJECTED] == {"step": 1, "total": 2, "gate": 1}
    # The completed step's output (and its BLOCK banner) is kept.
    assert "step output" in result.text
    assert "CODE REVIEW BLOCK" in result.text
    assert "## Researcher" not in result.text
    assert [p["step"] for p in bus.payloads("chain.step_completed")] == [1]
    assert [p["step"] for p in bus.payloads("chain.step_started")] == [1]
    assert bus.payloads("critic.decision") == [
        {"n": 1, "decision": "rejected", "note": None, "decided_by": "operator"}
    ]
    # The record keeps the step and its verdict.
    assert [s.get("verdict") for s in result.metadata["steps"]] == ["BLOCK"]


# -- case 4 (chain half): a failing hook fails closed ---------------------------


async def test_a_raising_hook_rejects_auto(gate_registry: AgentRegistry) -> None:
    runtime = GateRuntime()
    hook = RecordingHook(raises=RuntimeError("io went away"))
    result, bus = await _blocking_chain(gate_registry, runtime, hook)

    assert runtime.step_calls == 1
    assert result.metadata["error"] == CRITIC_REJECTED
    assert bus.payloads("critic.decision") == [
        {"n": 1, "decision": "rejected", "note": None, "decided_by": "auto"}
    ]


async def test_cancellation_inside_the_hook_propagates(gate_registry: AgentRegistry) -> None:
    """§4.2 step 11: a cancelled run is not a reject; the CancelledError escapes."""
    import asyncio

    hook = RecordingHook(raises=asyncio.CancelledError())  # type: ignore[arg-type]
    with pytest.raises(asyncio.CancelledError):
        await _blocking_chain(gate_registry, GateRuntime(), hook)


# -- case 5: WARN never calls the hook ------------------------------------------


async def test_warn_never_calls_the_hook(gate_registry: AgentRegistry) -> None:
    runtime = WarnRuntime()
    hook = RecordingHook(CriticGateAnswer("reject", "operator"))
    result, bus = await _blocking_chain(gate_registry, runtime, hook)

    assert hook.calls == []
    assert runtime.step_calls == 2
    assert not result.is_error
    assert bus.payloads("critic.decision") == []


# -- case 6: a BLOCK after the last step never pauses ---------------------------


async def test_block_after_the_last_step_is_recorded_blocking_without_a_pause(
    gate_registry: AgentRegistry,
) -> None:
    hook = RecordingHook(CriticGateAnswer("reject", "operator"))
    result, bus = await _blocking_chain(
        gate_registry,
        GateRuntime(),
        hook,
        steps=[HandoffStep(agent_id="engineer", purpose="implement")],
    )
    assert hook.calls == []
    assert not result.is_error
    (gate,) = bus.payloads("chain.critic_gate")
    assert (gate["verdict"], gate["mode"]) == ("BLOCK", "blocking")
    assert bus.payloads("critic.decision") == []


# -- case 7: hook absent = today's control path ---------------------------------


async def test_no_hook_is_advisory_and_emits_no_decision(gate_registry: AgentRegistry) -> None:
    """The text, order and calls are pinned by
    ``tests/test_chain.py::TestChainCharacterization::test_no_hook_output_identical``;
    this adds that nothing B1.4 emits appears without a hook."""
    runtime = GateRuntime()
    result, bus = await _blocking_chain(gate_registry, runtime, None)
    assert runtime.step_calls == 2
    assert not result.is_error
    (gate,) = bus.payloads("chain.critic_gate")
    assert gate["mode"] == "advisory"
    assert bus.payloads("critic.decision") == []
    assert CRITIC_REJECTED not in result.metadata


# -- case 10: a planner-chosen code-critic step never pauses --------------------


async def test_planner_code_critic_step_block_never_calls_the_hook(
    gate_registry: AgentRegistry,
) -> None:
    runtime = CriticStepRuntime()  # critic pass WARN; the critic *step* BLOCKs
    hook = RecordingHook(CriticGateAnswer("reject", "operator"))
    result, bus = await _blocking_chain(
        gate_registry,
        runtime,
        hook,
        steps=[
            HandoffStep(agent_id="engineer", purpose="implement"),
            HandoffStep(agent_id="code-critic", purpose="review"),
            HandoffStep(agent_id="researcher", purpose="summarise"),
        ],
    )
    assert hook.calls == []
    assert runtime.step_calls == 3
    assert not result.is_error
    assert result.metadata["critic_verdict"] == "BLOCK"
    assert [g["verdict"] for g in bus.payloads("chain.critic_gate")] == ["WARN"]


# -- the gate counter (R3 / D-B) -------------------------------------------------


def test_gate_counter_restarts_per_run() -> None:
    counter = GateCounter()
    with bound_run_id("RUN-A"):
        assert [counter.take(), counter.take()] == [1, 2]
    with bound_run_id("RUN-B"):
        assert counter.take() == 1


async def test_fail_closed_hook_rejects_auto_and_notifies() -> None:
    seen: list[str] = []
    info = CriticGateInfo(1, 1, 2, "engineer", "BLOCK")
    answer = await fail_closed_hook(seen.append)(info)
    assert answer == CriticGateAnswer("reject", "auto")
    assert seen == ["Chain stopped after step 1/2: critic BLOCK (--critic-blocking)"]
    assert seen == [stop_message(info)]

    async def anotify(message: str) -> None:
        seen.append("async:" + message)

    await fail_closed_hook(anotify)(info)
    assert seen[-1].startswith("async:Chain stopped")


# -- case 9: the numbering survives a quota re-run and a second handle --------


def _pm(hook: Any) -> ProjectManager:
    registry = AgentRegistry(
        {
            "engineer": AgentDefinition(
                id="engineer",
                name="Engineer",
                role="engineer",
                instructions="Writes code.",
                tools=["Write", "Edit", "Bash"],
            ),
            "researcher": AgentDefinition(
                id="researcher", name="Researcher", role="research", instructions="Reads."
            ),
            "code-critic": AgentDefinition(
                id="code-critic",
                name="Code Critic",
                role="critic",
                instructions="Reviews.",
                tools=["Read", "Grep"],
            ),
        }
    )
    return ProjectManager(
        runtime=GateRuntime(), registry=registry, event_bus=EventBus(), critic_gate_hook=hook
    )


class QuotaThenBlock(GateRuntime):
    """Attempt 1: step 1 WARNs, step 2 fails on quota; attempt 2: step 1 BLOCKs."""

    def __init__(self) -> None:
        super().__init__()
        self.attempt = 1

    async def run(self, prompt: str, config: AgentConfig | None = None) -> AgentResult:
        if "Review the implementation" in prompt:
            self.critic_calls.append(prompt)
            verdict = "WARN" if self.attempt == 1 else "BLOCK"
            return AgentResult(text=f"## Verdict: {verdict}\n\n## Findings\n- x in a.py:1")
        self.step_calls += 1
        if self.attempt == 1 and self.step_calls == 2:
            return AgentResult(
                text="quota",
                is_error=True,
                metadata={"quota_exhausted": "quota", "quota_exhausted_model": "m1"},
            )
        return AgentResult(text="step output")


def _fake_execute_once(runtime: GateRuntime, attempts: list[int]) -> Any:
    """A stand-in ``_execute_once`` that runs a 2-step chain on ``runtime`` with
    the executor ``ProjectManager`` builds for it, so the counter is the PM's."""

    async def execute_once(self: ProjectManager, ctx: Any, profile: Any, **kwargs: Any) -> Any:
        attempts.append(len(attempts) + 1)
        if isinstance(runtime, QuotaThenBlock):
            runtime.attempt = len(attempts)
        executor = self._chain_executor(runtime_config=None, prefer_local=False, pin=None)
        plan = HandoffPlan(steps=list(TWO_STEPS), original_prompt="build")
        with (
            patch(
                "open_maestro.runtime.factory.select_runtime_for_task", return_value=("echo", "m")
            ),
            patch("open_maestro.runtime.factory.create_runtime", return_value=runtime),
            patch("open_maestro.orchestrator.chain.critic_mod.snapshot_head", return_value="x"),
            patch(DETECT, side_effect=[[], [("src/app.py", 80)], [], []]),
        ):
            result = await executor.execute(plan, original_prompt="build")
        return result, AgentConfig(model="m"), "m"

    return execute_once


async def test_quota_rerun_continues_the_gate_numbering(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Spec §8 case 9: gate 1 (WARN) in the first ``_execute_once``, a quota
    failure, then the fallback attempt BLOCKs: the hook sees ``gate=2``."""
    runtime = QuotaThenBlock()
    hook = RecordingHook()
    pm = _pm(hook)
    attempts: list[int] = []
    monkeypatch.setattr(ProjectManager, "_execute_once", _fake_execute_once(runtime, attempts))
    monkeypatch.setattr(ProjectManager, "_select_fallback", lambda *a, **k: ("echo", "m2"))
    monkeypatch.setattr(pm_mod.quota_mod, "mark_exhausted", lambda *_a: None)
    with bound_run_id("RUN-QUOTA"):
        await pm.handle("build it", agent_id="engineer", chain=True)
    assert attempts == [1, 2]
    assert [(c.gate, c.step) for c in hook.calls] == [(2, 1)]


async def test_second_handle_in_one_run_continues_and_a_new_run_restarts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """D-B: the MAE-203 dead-session retry calls ``handle`` twice in one run;
    the numbering continues there and restarts for the next run."""
    runtime = GateRuntime()
    hook = RecordingHook()
    pm = _pm(hook)
    monkeypatch.setattr(ProjectManager, "_execute_once", _fake_execute_once(runtime, []))
    with bound_run_id("RUN-1"):
        await pm.handle("build it", agent_id="engineer", chain=True)
        await pm.handle("build it", agent_id="engineer", chain=True)
    with bound_run_id("RUN-2"):
        await pm.handle("build it", agent_id="engineer", chain=True)
    assert [c.gate for c in hook.calls] == [1, 2, 1]


# -- spec §5.3: the recorder collects live decisions onto their gate ------------


async def test_recorder_appends_live_decisions_to_the_gate(tmp_path: Any) -> None:
    from open_maestro.turns.records import RunRecord, RunRecorder, RunRecordStore

    bus = EventBus()
    record = RunRecord(id="01LIVE", surface="ui", prompt="build")
    gate = {"verdict": "BLOCK", "scope": "chain", "mode": "blocking", "step": 1, "total": 2}
    with bound_run_id("01LIVE"), RunRecorder(RunRecordStore(tmp_path), bus, record):
        await bus.emit("chain.critic_gate", gate)
        await bus.emit("chain.critic_gate", {**gate, "verdict": "WARN", "step": 2})
        await bus.emit(
            "critic.decision", {"n": 1, "decision": "rejected", "note": None, "decided_by": "auto"}
        )
        # A decision for a gate this run never had is skipped, not fatal.
        await bus.emit(
            "critic.decision", {"n": 9, "decision": "approved", "note": None, "decided_by": "auto"}
        )
    saved = RunRecordStore(tmp_path).get("01LIVE")
    assert saved is not None
    first, second = saved.critic_gates
    assert [(d.decision, d.decided_by, d.note, d.surface) for d in first.decisions] == [
        ("rejected", "auto", None, "ui")
    ]
    assert first.decisions[0].at is not None
    assert (first.mode, second.decisions) == ("blocking", [])
