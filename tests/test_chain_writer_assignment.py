"""A chain step that writes gets a writer; a chain that wrote nothing says so (MAE-239).

Rehearsal D-29 (2026-12-02): the working planner (MAE-233) returned a one-step
plan, ``research``, for intake-001, whose prompt ends "Write the output to
docs/intake/synthesis-….md.". ``research`` is read-only, its writes were
denied, and the run completed with no synthesis, no notice and no
``artifact_warning``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from open_maestro.agents.definition import AgentDefinition
from open_maestro.agents.registry import AgentRegistry
from open_maestro.orchestrator.chain import (
    ChainExecutor,
    ChainPlanner,
    HandoffPlan,
    HandoffStep,
    assign_writers,
)
from open_maestro.runtime.base import AgentConfig, AgentResult, AgentRuntime
from open_maestro.turns.prompting import _warn_if_artifact_missing

WRITE_PROMPT = "Synthesise the intake brief.\nWrite the output to docs/intake/synthesis.md.\n"
REASSIGNED = "step 1: research is read-only; reassigned to engineer for the write"


class PlanRuntime(AgentRuntime):
    """Why/What: replies with a canned plan (planner) or "done" (steps), and
    records which agent each step ran as. Test: used by every test here."""

    def __init__(self, plan: str = "{}") -> None:
        self.plan = plan
        self.ran: list[str | None] = []

    @property
    def runtime_name(self) -> str:
        return "fake"

    async def run(self, prompt: str, config: AgentConfig | None = None) -> AgentResult:
        if config is not None and config.no_tools:
            return AgentResult(text=self.plan)
        self.ran.append(config.system_prompt if config else None)
        return AgentResult(text="done")

    async def run_with_hooks(self, prompt, tool_guard=None, blocked_tools=None, config=None):
        return await self.run(prompt, config)

    async def resume(self, session_id: str, prompt: str, config=None) -> AgentResult:
        return await self.run(prompt, config)


def _agent(agent_id: str, role: str, **kw: Any) -> AgentDefinition:
    return AgentDefinition(
        id=agent_id, name=agent_id, role=role, instructions=f"I am {agent_id}.", **kw
    )


@pytest.fixture
def registry() -> AgentRegistry:
    writer = {"tools": ["Read", "Write", "Edit", "Bash"]}
    return AgentRegistry(
        {
            a.id: a
            for a in [
                _agent("research", "research"),
                _agent("engineer", "engineer", **writer),
                _agent("code-critic", "qa"),
            ]
        }
    )


def _notices(bus: AsyncMock) -> list[str]:
    return [c.args[1]["message"] for c in bus.emit.await_args_list if c.args[0] == "notice"]


def _plan(*steps: tuple[str, str], prompt: str = WRITE_PROMPT) -> HandoffPlan:
    return HandoffPlan([HandoffStep(a, p) for a, p in steps], original_prompt=prompt)


# -- plan time -----------------------------------------------------------------


async def test_planner_research_only_plan_for_a_write_task_gets_the_engineer(
    registry, tmp_path: Path
) -> None:
    bus = AsyncMock()
    runtime = PlanRuntime(
        '{"steps": [{"agent_id": "research", "purpose": '
        '"Synthesise the brief; write to docs/intake/synthesis.md"}]}'
    )
    planner = ChainPlanner(runtime=runtime, registry=registry, event_bus=bus, project_root=tmp_path)
    plan = await planner.plan(WRITE_PROMPT)
    assert [s.agent_id for s in plan.steps] == ["engineer"]
    assert _notices(bus) == [REASSIGNED]


async def test_planner_step_whose_purpose_writes_gets_the_engineer(registry, tmp_path) -> None:
    bus = AsyncMock()
    runtime = PlanRuntime(
        '{"steps": [{"agent_id": "research", "purpose": "Read the brief."}, '
        '{"agent_id": "code-critic", "purpose": "Write the summary to docs/summary.md."}]}'
    )
    planner = ChainPlanner(runtime=runtime, registry=registry, event_bus=bus, project_root=tmp_path)
    plan = await planner.plan("Summarise the brief for the team")
    assert [s.agent_id for s in plan.steps] == ["research", "engineer"]
    assert _notices(bus) == [
        "step 2: code-critic is read-only; reassigned to engineer for the write"
    ]


async def test_plan_with_a_writer_is_left_alone(registry, tmp_path) -> None:
    bus = AsyncMock()
    runtime = PlanRuntime(
        '{"steps": [{"agent_id": "research", "purpose": "Read the brief."}, '
        '{"agent_id": "engineer", "purpose": "Write docs/intake/synthesis.md."}]}'
    )
    planner = ChainPlanner(runtime=runtime, registry=registry, event_bus=bus, project_root=tmp_path)
    plan = await planner.plan(WRITE_PROMPT)
    assert [s.agent_id for s in plan.steps] == ["research", "engineer"]
    assert _notices(bus) == []


async def test_template_research_step_wrapping_the_prompt_stays_research(
    registry, tmp_path
) -> None:
    """The fallback's research purpose embeds the whole (writing) prompt."""
    planner = ChainPlanner(
        runtime=PlanRuntime("not json"), registry=registry, project_root=tmp_path
    )
    plan = await planner.plan("implement the parser and write docs/parser.md")
    assert [s.agent_id for s in plan.steps][:2] == ["research", "engineer"]


def test_read_only_question_keeps_research(registry, tmp_path) -> None:
    plan = _plan(("research", "Answer it."), prompt="What is the title of docs/intake/a.md?")
    assert assign_writers(plan, registry, tmp_path) == []
    assert [s.agent_id for s in plan.steps] == ["research"]


def test_no_engineer_in_the_registry_leaves_the_plan(tmp_path) -> None:
    registry = AgentRegistry({"research": _agent("research", "research")})
    plan = _plan(("research", "Synthesise."))
    assert assign_writers(plan, registry, tmp_path) == []
    assert [s.agent_id for s in plan.steps] == ["research"]


# -- run time ------------------------------------------------------------------


async def test_executor_reassigns_before_running_and_records_the_notice(registry) -> None:
    bus = AsyncMock()
    runtime = PlanRuntime()
    executor = ChainExecutor(registry=registry, event_bus=bus, critic_gate=False)
    with (
        patch(
            "open_maestro.runtime.factory.select_runtime_for_task",
            return_value=("fake", "m"),
        ),
        patch("open_maestro.runtime.factory.create_runtime", return_value=runtime),
    ):
        result = await executor.execute(
            _plan(("research", "Synthesise the brief.")), original_prompt=WRITE_PROMPT
        )
    assert result.is_error is False
    assert len(runtime.ran) == 1 and "I am engineer." in (runtime.ran[0] or "")
    started = [c.args[1] for c in bus.emit.await_args_list if c.args[0] == "chain.step_started"]
    assert [s["agent_id"] for s in started] == ["engineer"]
    assert _notices(bus) == [REASSIGNED]


# -- after the run: the artifact must exist --------------------------------------


def test_completed_chain_without_its_artifact_warns(tmp_path) -> None:
    warning = _warn_if_artifact_missing(WRITE_PROMPT, "All done.", tmp_path, expect_written=True)
    assert warning == "WARNING: expected artifact docs/intake/synthesis.md not written"


def test_completed_chain_with_its_artifact_is_silent(tmp_path) -> None:
    (tmp_path / "docs" / "intake").mkdir(parents=True)
    (tmp_path / "docs" / "intake" / "synthesis.md").write_text("x", encoding="utf-8")
    assert _warn_if_artifact_missing(WRITE_PROMPT, "ok", tmp_path, expect_written=True) is None


def test_glob_artifact_target_matches_any_file(tmp_path) -> None:
    prompt = "Draft it.\nWrite the output to docs/blueprint*.md.\n"
    assert _warn_if_artifact_missing(prompt, "ok", tmp_path, expect_written=True) == (
        "WARNING: expected artifact docs/blueprint*.md not written"
    )
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "blueprint-v1.md").write_text("x", encoding="utf-8")
    assert _warn_if_artifact_missing(prompt, "ok", tmp_path, expect_written=True) is None


async def test_chain_turn_without_artifact_gets_warning_and_notice(
    registry, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """End to end through the turn service: the record carries both."""
    from open_maestro.context.budget import ContextBudget
    from open_maestro.events.bus import EventBus
    from open_maestro.session.store import SessionStore
    from open_maestro.turns import ConversationState, TurnRequest, TurnSettings
    from open_maestro.turns.records import RunRecordStore
    from open_maestro.turns.service import TurnService

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MAESTRO_MEMORY_BACKEND", "none")
    runtime = PlanRuntime(
        '{"steps": [{"agent_id": "engineer", "purpose": "Write docs/intake/synthesis.md."}]}'
    )
    service = TurnService(
        tmp_path,
        TurnSettings(no_llm_route=True, no_memory=True),
        registry,
        None,
        SessionStore(base_dirs=[tmp_path / ".open-maestro" / "sessions"]),
        None,
        ContextBudget(),
        EventBus(),
        runtime_factory=lambda *_a, **_k: runtime,
    )
    request = TurnRequest(
        text=WRITE_PROMPT, agent_id="engineer", runtime="fake", chain=True, swarm=False
    )
    with patch("open_maestro.runtime.factory.create_runtime", return_value=runtime):
        outcome = await service.run(request, ConversationState())
    assert outcome.error is None, outcome.error
    assert outcome.result is not None and outcome.result.metadata.get("chain") is True
    expected = "expected artifact docs/intake/synthesis.md not written"
    assert outcome.artifact_warning == f"WARNING: {expected}"
    record = RunRecordStore(tmp_path).get(outcome.run_id)
    assert record is not None
    assert expected in record.notices
    assert record.artifact_warning == f"WARNING: {expected}"
