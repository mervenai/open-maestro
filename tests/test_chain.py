"""Tests for multi-agent chain planning and execution."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, patch

import pytest

from open_maestro.agents.definition import AgentDefinition
from open_maestro.agents.registry import AgentRegistry
from open_maestro.orchestrator.chain import (
    MAX_CHAIN_STEPS,
    ChainExecutor,
    ChainPlanner,
    HandoffPlan,
    HandoffStep,
    RuntimePin,
    is_direct_action,
)
from open_maestro.runtime.base import AgentConfig, AgentResult, AgentRuntime


class FakeRuntime(AgentRuntime):
    """Runtime that returns canned responses for planning tests."""

    def __init__(self, response_text: str = "{}", is_error: bool = False):
        self.response_text = response_text
        self.is_error = is_error
        self.last_prompt = ""

    @property
    def runtime_name(self) -> str:
        return "fake"

    async def run(self, prompt: str, config: AgentConfig | None = None) -> AgentResult:
        self.last_prompt = prompt
        return AgentResult(text=self.response_text, is_error=self.is_error)

    async def run_with_hooks(
        self,
        prompt: str,
        tool_guard=None,
        blocked_tools=None,
        config: AgentConfig | None = None,
    ) -> AgentResult:
        return await self.run(prompt, config)

    async def resume(
        self, session_id: str, prompt: str, config: AgentConfig | None = None
    ) -> AgentResult:
        return await self.run(prompt, config)


class EchoRuntime(AgentRuntime):
    """Runtime that echoes a marker of the agent it was called for."""

    def __init__(self, marker: str = "echo"):
        self.marker = marker
        self.calls: list[tuple[str, str]] = []

    @property
    def runtime_name(self) -> str:
        return "echo"

    async def run(self, prompt: str, config: AgentConfig | None = None) -> AgentResult:
        agent_id = config.extra.get("agent_id", "unknown") if config else "unknown"
        self.calls.append((agent_id, prompt))
        return AgentResult(
            text=f"{self.marker}:{agent_id}",
            cost_usd=0.01,
            tokens_used=100,
            input_tokens=50,
            output_tokens=50,
            duration_ms=100,
        )

    async def run_with_hooks(
        self,
        prompt: str,
        tool_guard=None,
        blocked_tools=None,
        config: AgentConfig | None = None,
    ) -> AgentResult:
        return await self.run(prompt, config)

    async def resume(
        self, session_id: str, prompt: str, config: AgentConfig | None = None
    ) -> AgentResult:
        return await self.run(prompt, config)


@pytest.fixture
def sample_registry():
    return AgentRegistry(
        {
            "researcher": AgentDefinition(
                id="researcher",
                name="Researcher",
                role="research",
                instructions="Investigates and explains.",
            ),
            "engineer": AgentDefinition(
                id="engineer",
                name="Engineer",
                role="engineer",
                instructions="Writes code and tests.",
                tools=["Write", "Edit", "Bash"],
            ),
            "qa": AgentDefinition(
                id="qa",
                name="QA Specialist",
                role="qa",
                instructions="Reviews and tests.",
            ),
            "documentation": AgentDefinition(
                id="documentation",
                name="Documentation Writer",
                role="documentation",
                instructions="Writes docs and reports.",
                tools=["Write"],
            ),
        }
    )


class TestChainPlanner:
    async def test_predefined_chain_for_implement(self, sample_registry):
        runtime = FakeRuntime()
        planner = ChainPlanner(runtime=runtime, registry=sample_registry)
        plan = planner._predefined_chain("implement the budget import feature", first_agent=None)
        assert [s.agent_id for s in plan.steps] == ["researcher", "engineer", "qa"]

    async def test_predefined_chain_for_fix(self, sample_registry):
        runtime = FakeRuntime()
        planner = ChainPlanner(runtime=runtime, registry=sample_registry)
        plan = planner._predefined_chain("debug the login bug", first_agent=None)
        assert [s.agent_id for s in plan.steps] == ["researcher", "engineer", "qa"]

    async def test_predefined_chain_for_analyze(self, sample_registry):
        runtime = FakeRuntime()
        planner = ChainPlanner(runtime=runtime, registry=sample_registry)
        plan = planner._predefined_chain("analyze the project architecture", first_agent=None)
        assert [s.agent_id for s in plan.steps] == ["researcher", "documentation"]

    async def test_llm_plan_parses_json(self, sample_registry):
        runtime = FakeRuntime('{"steps": [{"agent_id": "engineer", "purpose": "write code"}]}')
        planner = ChainPlanner(runtime=runtime, registry=sample_registry)
        plan = await planner.plan("build a parser")
        assert len(plan.steps) == 1
        assert plan.steps[0].agent_id == "engineer"

    async def test_llm_plan_falls_back_on_invalid_json(self, sample_registry):
        runtime = FakeRuntime("not json")
        planner = ChainPlanner(runtime=runtime, registry=sample_registry)
        plan = await planner.plan("implement the parser")
        assert [s.agent_id for s in plan.steps] == ["researcher", "engineer", "qa"]

    async def test_llm_plan_skips_unknown_agent_ids(self, sample_registry):
        runtime = FakeRuntime(
            '{"steps": [{"agent_id": "missing"}, {"agent_id": "engineer", "purpose": "x"}]}'
        )
        planner = ChainPlanner(runtime=runtime, registry=sample_registry)
        plan = await planner._llm_plan("task")
        assert [s.agent_id for s in plan.steps] == ["engineer"]

    async def test_plan_caps_at_max_steps(self, sample_registry):
        steps = [
            {"agent_id": "researcher", "purpose": f"step {i}"} for i in range(MAX_CHAIN_STEPS + 3)
        ]
        runtime = FakeRuntime(json.dumps({"steps": steps}))
        planner = ChainPlanner(runtime=runtime, registry=sample_registry)
        plan = await planner._llm_plan("task")
        assert len(plan.steps) == MAX_CHAIN_STEPS

    async def test_transcript_direct_action_still_plans(self, sample_registry):
        runtime = FakeRuntime(
            '{"steps": [{"agent_id": "researcher", "purpose": "a"},'
            ' {"agent_id": "engineer", "purpose": "b"}]}'
        )
        planner = ChainPlanner(runtime=runtime, registry=sample_registry)
        plan = await planner.plan(
            "Conversation so far:\nUser: Post the comments to Linear via "
            "mcp__linear__save_comment\n\nCurrent task: what are the open risks?",
            first_agent=sample_registry.get("researcher"),
        )
        assert [s.agent_id for s in plan.steps] == ["researcher", "engineer"]
        assert runtime.last_prompt != ""

    async def test_direct_action_prompt_skips_llm_planner(self, sample_registry):
        runtime = FakeRuntime(
            '{"steps": [{"agent_id": "researcher", "purpose": "recall"},'
            ' {"agent_id": "documentation", "purpose": "verify"}]}'
        )
        planner = ChainPlanner(runtime=runtime, registry=sample_registry)
        first = sample_registry.get("researcher")
        plan = await planner.plan(
            "Post the 10 comments to Linear document abc via mcp__linear__save_comment",
            first_agent=first,
        )
        assert [s.agent_id for s in plan.steps] == ["researcher"]
        assert plan.steps[0].purpose.startswith("Post the 10 comments")
        # The LLM planner must not even have been consulted.
        assert runtime.last_prompt == ""


class TestIsDirectAction:
    def test_transcript_is_not_the_current_task(self):
        """Review follow-up: an earlier turn that posted to Linear does not make
        this turn's plain question a direct action."""
        prompt = (
            "Conversation so far:\nUser: Post comments 1-10 to Linear document 81e8fdac\n"
            "Assistant: posted\n\nCurrent task: what are the open risks?"
        )
        assert not is_direct_action(prompt)
        assert is_direct_action(
            "Conversation so far:\nUser: hi\n\nCurrent task: File a Jira ticket for this bug"
        )

    def test_explicit_mcp_tool_names(self):
        assert is_direct_action("post each comment via mcp__linear__save_comment with documentId")
        assert is_direct_action("Call mcp__jira__createIssue now")

    def test_mutation_verb_plus_system(self):
        assert is_direct_action("Post comments 1-10 to Linear document 81e8fdac")
        assert is_direct_action("File a Jira ticket for this bug")
        assert is_direct_action("Update the Confluence page with results")
        assert is_direct_action("Close the Jira story and transition it to Done")
        assert is_direct_action("Push the fix to github")

    def test_analysis_tasks_are_not_direct_actions(self):
        assert not is_direct_action("analyze the project architecture")
        assert not is_direct_action("compare the two synthesis documents")
        assert not is_direct_action("evaluate whether the epics need updating")
        assert not is_direct_action("summarize the current milestone status for the team")

    def test_implementation_tasks_are_not_direct_actions(self):
        assert not is_direct_action("implement the budget import feature")
        assert not is_direct_action("build a parser for the config files")
        assert not is_direct_action("create a dashboard mechanism later")

    def test_system_mention_alone_is_not_direct_action(self):
        # Naming a system without a mutation verb must not bypass chaining.
        assert not is_direct_action("review the Linear document and summarize its open threads")
        assert not is_direct_action("how do I connect Jira to maestro")


class TestChainExecutor:
    async def test_executes_all_steps(self, sample_registry):
        plan = HandoffPlan(
            steps=[
                HandoffStep(agent_id="researcher", purpose="research"),
                HandoffStep(agent_id="engineer", purpose="implement"),
            ],
            original_prompt="build a parser",
        )
        executor = ChainExecutor(registry=sample_registry)

        with (
            patch(
                "open_maestro.runtime.factory.select_runtime_for_task",
                return_value=("echo", "model-x"),
            ),
            patch(
                "open_maestro.runtime.factory.create_runtime",
                return_value=EchoRuntime(marker="echo"),
            ),
        ):
            result = await executor.execute(plan, original_prompt="build a parser")

        assert result.is_error is False
        assert "Chain result" in result.text
        assert "## Researcher (research)" in result.text
        assert "## Engineer (engineer)" in result.text
        assert result.tokens_used == 200
        assert result.cost_usd == 0.02

    async def test_stops_on_error(self, sample_registry):
        plan = HandoffPlan(
            steps=[
                HandoffStep(agent_id="researcher", purpose="research"),
                HandoffStep(agent_id="engineer", purpose="implement"),
            ],
            original_prompt="build a parser",
        )
        executor = ChainExecutor(registry=sample_registry)

        failing_runtime = EchoRuntime(marker="fail")
        failing_runtime.run = AsyncMock(return_value=AgentResult(text="bad", is_error=True))

        with (
            patch(
                "open_maestro.runtime.factory.select_runtime_for_task",
                return_value=("echo", "model-x"),
            ),
            patch(
                "open_maestro.runtime.factory.create_runtime",
                return_value=failing_runtime,
            ),
        ):
            result = await executor.execute(plan, original_prompt="build a parser")

        assert result.is_error is True
        assert len(result.metadata["steps"]) == 1

    async def test_dry_run_format(self, sample_registry):
        plan = HandoffPlan(
            steps=[
                HandoffStep(agent_id="researcher", purpose="research"),
                HandoffStep(agent_id="engineer", purpose="implement"),
            ],
            original_prompt="build a parser",
        )
        text = ChainExecutor.format_plan(plan)
        assert "chain plan" in text.lower()
        assert "researcher" in text
        assert "engineer" in text

    async def test_no_steps_returns_error(self, sample_registry):
        plan = HandoffPlan(steps=[], original_prompt="build a parser")
        executor = ChainExecutor(registry=sample_registry)
        result = await executor.execute(plan, original_prompt="build a parser")
        assert result.is_error is True


class TestProjectManagerChainIntegration:
    async def test_handle_chain_dry_run(self, sample_registry):
        from open_maestro.orchestrator.pm import ProjectManager

        runtime = FakeRuntime()
        pm = ProjectManager(runtime=runtime, registry=sample_registry)
        result = await pm.handle(
            "implement a parser",
            agent_id="engineer",
            chain=True,
            dry_run=True,
        )
        assert result.is_error is False
        assert result.metadata.get("chain") is True
        assert result.metadata.get("dry_run") is True
        assert "chain plan" in result.text.lower()

    async def test_handle_chain_executes(self, sample_registry):
        from open_maestro.orchestrator.pm import ProjectManager

        runtime = FakeRuntime()
        pm = ProjectManager(runtime=runtime, registry=sample_registry)

        with (
            patch(
                "open_maestro.runtime.factory.select_runtime_for_task",
                return_value=("echo", "model-x"),
            ),
            patch(
                "open_maestro.runtime.factory.create_runtime",
                return_value=EchoRuntime(marker="chain"),
            ),
        ):
            result = await pm.handle(
                "implement a parser",
                agent_id="engineer",
                chain=True,
            )

        assert result.is_error is False
        assert result.metadata.get("chain") is True
        assert "## Researcher (research)" in result.text
        assert "## Engineer (engineer)" in result.text


class GateRuntime(AgentRuntime):
    """Runtime that distinguishes step runs from critic-pass runs by prompt."""

    def __init__(self):
        self.step_calls = 0
        self.critic_calls: list[str] = []

    @property
    def runtime_name(self) -> str:
        return "echo"

    async def run(self, prompt: str, config: AgentConfig | None = None) -> AgentResult:
        if "Review the implementation" in prompt:
            self.critic_calls.append(prompt)
            return AgentResult(
                text="## Verdict: BLOCK\n\n## Findings\n- hardcoded secret in src/app.py:12"
            )
        self.step_calls += 1
        return AgentResult(text="step output")

    async def run_with_hooks(
        self,
        prompt: str,
        tool_guard=None,
        blocked_tools=None,
        config: AgentConfig | None = None,
    ) -> AgentResult:
        return await self.run(prompt, config)

    async def resume(
        self, session_id: str, prompt: str, config: AgentConfig | None = None
    ) -> AgentResult:
        return await self.run(prompt, config)


@pytest.fixture
def gate_registry():
    return AgentRegistry(
        {
            "researcher": AgentDefinition(
                id="researcher",
                name="Researcher",
                role="research",
                instructions="Investigates and explains.",
            ),
            "engineer": AgentDefinition(
                id="engineer",
                name="Engineer",
                role="engineer",
                instructions="Writes code and tests.",
                tools=["Write", "Edit", "Bash"],
            ),
            "code-critic": AgentDefinition(
                id="code-critic",
                name="Code Critic",
                role="critic",
                instructions="Adversarial code review.",
                tools=["Read", "Grep"],
            ),
        }
    )


async def _run_chain(gate_registry, steps, runtime, **executor_kwargs):
    plan = HandoffPlan(steps=steps, original_prompt="build a parser")
    executor = ChainExecutor(registry=gate_registry, **executor_kwargs)
    patches = [
        patch(
            "open_maestro.runtime.factory.select_runtime_for_task",
            return_value=("echo", "model-x"),
        ),
        patch(
            "open_maestro.runtime.factory.create_runtime",
            return_value=runtime,
        ),
        patch(
            "open_maestro.orchestrator.chain.critic_mod.snapshot_head",
            return_value="deadbeef",
        ),
    ]
    with patches[0], patches[1], patches[2]:
        return await executor.execute(plan, original_prompt="build a parser")


class TestChainCriticGate:
    async def test_mutating_step_triggers_critic(self, gate_registry):
        runtime = GateRuntime()
        with patch(
            "open_maestro.orchestrator.chain.critic_mod.detect_source_changes",
            side_effect=[[], [("src/app.py", 80)]],
        ):
            result = await _run_chain(
                gate_registry,
                [HandoffStep(agent_id="engineer", purpose="implement the parser")],
                runtime,
            )
        assert runtime.step_calls == 1
        assert len(runtime.critic_calls) == 1
        assert "CODE REVIEW BLOCK" in result.text
        assert "hardcoded secret" in result.text

    async def test_critic_spec_uses_step_purpose(self, gate_registry):
        runtime = GateRuntime()
        with patch(
            "open_maestro.orchestrator.chain.critic_mod.detect_source_changes",
            side_effect=[[], [("src/app.py", 80), ("src/lexer.py", 30)]],
        ):
            await _run_chain(
                gate_registry,
                [HandoffStep(agent_id="engineer", purpose="implement the parser")],
                runtime,
            )
        assert len(runtime.critic_calls) == 1
        assert "implement the parser" in runtime.critic_calls[0]

    async def test_doc_only_step_skips_critic(self, gate_registry):
        runtime = GateRuntime()
        with patch(
            "open_maestro.orchestrator.chain.critic_mod.detect_source_changes",
            side_effect=[[], [("docs/readme.md", 300)]],
        ):
            result = await _run_chain(
                gate_registry,
                [HandoffStep(agent_id="engineer", purpose="write docs")],
                runtime,
            )
        assert runtime.step_calls == 1
        assert runtime.critic_calls == []
        assert "CODE REVIEW BLOCK" not in result.text

    async def test_trivial_change_skips_critic(self, gate_registry):
        runtime = GateRuntime()
        with patch(
            "open_maestro.orchestrator.chain.critic_mod.detect_source_changes",
            side_effect=[[], [("src/app.py", 3)]],
        ):
            await _run_chain(
                gate_registry,
                [HandoffStep(agent_id="engineer", purpose="tweak")],
                runtime,
            )
        assert runtime.critic_calls == []

    async def test_read_only_step_skips_baseline_and_critic(self, gate_registry):
        runtime = GateRuntime()
        with (
            patch("open_maestro.orchestrator.chain.critic_mod.snapshot_head") as snapshot,
            patch(
                "open_maestro.orchestrator.chain.critic_mod.detect_source_changes",
                side_effect=[[], [("src/app.py", 80)]],
            ),
        ):
            await _run_chain(
                gate_registry,
                [HandoffStep(agent_id="researcher", purpose="investigate")],
                runtime,
            )
        snapshot.assert_not_called()
        assert runtime.critic_calls == []

    async def test_gate_disabled_skips_everything(self, gate_registry):
        runtime = GateRuntime()
        with (
            patch("open_maestro.orchestrator.chain.critic_mod.snapshot_head") as snapshot,
            patch(
                "open_maestro.orchestrator.chain.critic_mod.detect_source_changes",
                side_effect=[[], [("src/app.py", 80)]],
            ),
        ):
            await _run_chain(
                gate_registry,
                [HandoffStep(agent_id="engineer", purpose="implement")],
                runtime,
                critic_gate=False,
            )
        snapshot.assert_not_called()
        assert runtime.critic_calls == []

    async def test_prior_step_changes_not_recounted(self, gate_registry):
        # Step 1 changes a file; step 2 makes no new changes. Only the delta
        # is offered to the critic, so step 2 must not trigger a review and
        # step 1 triggers exactly one.
        runtime = GateRuntime()
        with patch(
            "open_maestro.orchestrator.chain.critic_mod.detect_source_changes",
            side_effect=[
                [],  # step 1 baseline
                [("src/app.py", 80)],  # step 1 post
                [("src/app.py", 80)],  # step 2 baseline
                [("src/app.py", 80)],  # step 2 post (no delta)
            ],
        ):
            result = await _run_chain(
                gate_registry,
                [
                    HandoffStep(agent_id="engineer", purpose="implement"),
                    HandoffStep(agent_id="engineer", purpose="polish docs"),
                ],
                runtime,
            )
        assert len(runtime.critic_calls) == 1
        assert "CODE REVIEW BLOCK" in result.text


class PinRecordingRuntime(GateRuntime):
    """GateRuntime that records each run's model and reports usage (MAE-191/200)."""

    def __init__(self, name: str = "claude-cli", available: bool = True):
        super().__init__()
        self._name = name
        self._available = available
        self.models: list[str | None] = []

    @property
    def runtime_name(self) -> str:
        return self._name

    def is_available(self) -> bool:
        return self._available

    async def run(self, prompt: str, config: AgentConfig | None = None) -> AgentResult:
        self.models.append(config.model if config else None)
        result = await super().run(prompt, config)
        result.input_tokens, result.output_tokens, result.cost_usd = 10, 5, 0.01
        return result


async def _run_pinned_chain(gate_registry, runtime, *, pin, selected=("kimi-cli", "kimi-k2")):
    """Two steps (read-only researcher, mutating engineer -> critic pass) under ``pin``.

    ``select_runtime_for_task`` offers kimi-cli, the provider the qa-003 run
    silently landed on (D-1); a pinned chain must never ask it.
    """
    from open_maestro.events.bus import EventBus

    bus = EventBus()
    events: list[tuple[str, dict]] = []
    bus.on("*", lambda name, payload: events.append((name, payload)))
    plan = HandoffPlan(
        steps=[
            HandoffStep(agent_id="researcher", purpose="read the brief"),
            HandoffStep(agent_id="engineer", purpose="implement the parser"),
        ],
        original_prompt="build a parser",
    )
    executor = ChainExecutor(registry=gate_registry, event_bus=bus, pin=pin)
    with (
        patch(
            "open_maestro.runtime.factory.select_runtime_for_task", return_value=selected
        ) as select,
        patch("open_maestro.runtime.factory.create_runtime", return_value=runtime) as create,
        patch("open_maestro.orchestrator.chain.critic_mod.snapshot_head", return_value="dead"),
        patch(
            "open_maestro.orchestrator.chain.critic_mod.detect_source_changes",
            side_effect=[[], [("src/app.py", 80)]],
        ),
    ):
        result = await executor.execute(plan, original_prompt="build a parser")
    return result, select, create, events


class TestChainRuntimePin:
    """MAE-191 / MAE-200: the turn's pin binds every step and critic, and the
    result says what actually ran (qa-003 D-1, D-7)."""

    async def test_pin_binds_every_step_and_the_critic(self, gate_registry):
        runtime = PinRecordingRuntime("claude-cli")
        result, select, create, _ = await _run_pinned_chain(
            gate_registry, runtime, pin=RuntimePin("claude-cli", "claude-haiku")
        )

        assert runtime.step_calls == 2
        assert len(runtime.critic_calls) == 1
        assert {call.args[0] for call in create.call_args_list} == {"claude-cli"}
        # Two steps + one critic pass, each on the pinned model.
        assert runtime.models == ["claude-haiku"] * 3
        select.assert_not_called()
        steps = result.metadata["steps"]
        assert [(s["runtime"], s["model"]) for s in steps] == [("claude-cli", "claude-haiku")] * 2

    async def test_unpinned_chain_keeps_cost_selection(self, gate_registry):
        runtime = PinRecordingRuntime("kimi-cli")
        result, select, create, _ = await _run_pinned_chain(gate_registry, runtime, pin=None)

        assert {call.args[0] for call in create.call_args_list} == {"kimi-cli"}
        assert select.call_count == 3  # two steps + the critic pass
        assert [s["runtime"] for s in result.metadata["steps"]] == ["kimi-cli", "kimi-cli"]

    async def test_runtime_only_pin_picks_models_on_that_runtime(self, gate_registry):
        runtime = PinRecordingRuntime("claude-cli")
        with patch(
            "open_maestro.config.models.ModelResolver.select_for_task",
            return_value="claude-sonnet",
        ) as on_runtime:
            _, select, create, _ = await _run_pinned_chain(
                gate_registry, runtime, pin=RuntimePin("claude-cli")
            )

        select.assert_not_called()
        assert {call.args[0] for call in on_runtime.call_args_list} == {"claude-cli"}
        assert {call.args[0] for call in create.call_args_list} == {"claude-cli"}
        assert runtime.models == ["claude-sonnet"] * 3

    async def test_unavailable_pin_fails_the_chain_at_the_step(self, gate_registry):
        """MAE-191 review: no fallback to another provider; the step errors."""
        runtime = PinRecordingRuntime("claude-cli", available=False)
        result, select, _, events = await _run_pinned_chain(
            gate_registry, runtime, pin=RuntimePin("claude-cli", "claude-haiku")
        )

        select.assert_not_called()
        assert runtime.step_calls == 0 and runtime.models == []
        assert result.is_error
        assert result.metadata["error"] == "pinned runtime claude-cli unavailable"
        (step,) = result.metadata["steps"]
        assert step["is_error"] and step["skipped"]
        assert (step["runtime"], step["model"]) == ("claude-cli", "claude-haiku")
        assert "pinned runtime claude-cli unavailable" in result.text
        notices = [p for name, p in events if name == "notice"]
        assert len(notices) == 1 and notices[0]["level"] == "warning"
        # A step that never reached a runtime does not make the totals partial.
        assert "usage_partial" not in result.metadata

    async def test_unavailable_pin_notices_once_per_turn(self, gate_registry):
        from open_maestro.events.bus import EventBus

        bus = EventBus()
        events: list[str] = []
        bus.on("*", lambda name, payload: events.append(name))
        runtime = PinRecordingRuntime("claude-cli", available=False)
        executor = ChainExecutor(
            registry=gate_registry, event_bus=bus, pin=RuntimePin("claude-cli")
        )
        with patch("open_maestro.runtime.factory.create_runtime", return_value=runtime):
            agent = gate_registry.get("researcher")
            from open_maestro.config.capabilities import TaskProfile

            for idx in (1, 2, 3):
                selection = await executor._select(agent, TaskProfile(), idx)
                assert selection.error == "pinned runtime claude-cli unavailable"
        assert events.count("notice") == 1

    async def test_select_raising_fails_the_step_not_the_chain(self, gate_registry):
        """MAE-191 review: a selection error after a paid step is a failed step,
        never an exception that loses the paid step's record."""
        runtime = PinRecordingRuntime("kimi-cli")
        with patch(
            "open_maestro.config.models.ModelResolver.resolve",
            side_effect=["kimi-k2", RuntimeError("catalog broken")],
        ):
            result, _, _, _ = await _run_pinned_chain(
                gate_registry, runtime, pin=None, selected=("kimi-cli", None)
            )

        assert result.is_error
        first, second = result.metadata["steps"]
        assert not first["is_error"] and first["cost"] == pytest.approx(0.01)
        assert second["is_error"] and second["skipped"]
        assert "runtime selection failed: catalog broken" in result.text
        assert runtime.step_calls == 1
        assert result.cost_usd == pytest.approx(0.01)

    async def test_select_raising_under_pin_fails_the_step(self, gate_registry):
        runtime = PinRecordingRuntime("claude-cli")
        with patch(
            "open_maestro.config.models.ModelResolver.select_for_task",
            side_effect=RuntimeError("no catalog"),
        ):
            result, select, _, _ = await _run_pinned_chain(
                gate_registry, runtime, pin=RuntimePin("claude-cli")
            )

        select.assert_not_called()
        assert result.is_error and runtime.step_calls == 0
        assert result.metadata["steps"][0]["runtime"] == "claude-cli"

    async def test_partial_usage_is_flagged(self, gate_registry):
        """HIGH-2: one step with no usage (kimi None) + one with 0.01 is a lower bound."""

        class HalfReporting(PinRecordingRuntime):
            async def run(self, prompt, config=None):
                result = await super().run(prompt, config)
                if self.step_calls == 1 and not self.critic_calls:
                    result.input_tokens = result.output_tokens = result.cost_usd = None
                return result

        result, _, _, _ = await _run_pinned_chain(
            gate_registry, HalfReporting("claude-cli"), pin=RuntimePin("claude-cli", "m")
        )

        assert result.metadata["usage_partial"] is True
        assert result.metadata["steps"][0]["cost"] is None
        assert result.cost_usd == pytest.approx(0.02)

    async def test_steps_record_usage_verdict_and_totals(self, gate_registry):
        runtime = PinRecordingRuntime("claude-cli")
        result, _, _, events = await _run_pinned_chain(
            gate_registry, runtime, pin=RuntimePin("claude-cli", "claude-haiku")
        )

        first, second = result.metadata["steps"]
        assert first == {
            "index": 1,
            "agent": "researcher",
            "agent_id": "researcher",
            "runtime": "claude-cli",
            "model": "claude-haiku",
            "tokens": {"input": 10, "output": 5},
            "cost": 0.01,
            "is_error": False,
        }
        # The engineer step carries its critic pass: usage summed, verdict kept.
        assert second["tokens"] == {"input": 20, "output": 10}
        assert second["cost"] == pytest.approx(0.02)
        assert second["verdict"] == "BLOCK"
        assert result.metadata["critic_verdict"] == "BLOCK"
        assert (result.input_tokens, result.output_tokens) == (30, 15)
        assert result.cost_usd == pytest.approx(0.03)

        started = [p for name, p in events if name == "chain.step_started"]
        assert [(p["step"], p["runtime"], p["model"]) for p in started] == [
            (1, "claude-cli", "claude-haiku"),
            (2, "claude-cli", "claude-haiku"),
        ]
        completed = [p for name, p in events if name == "chain.step_completed"]
        assert completed[0]["step_tokens"] == {"input": 10, "output": 5}
        # tokens/cost on step_completed are running totals for the live strip.
        assert completed[1]["tokens"] == {"input": 30, "output": 15}
        assert completed[1]["cost"] == pytest.approx(0.03)
        assert completed[1]["verdict"] == "BLOCK"

    async def test_pm_passes_the_turn_pin_to_the_chain(self, sample_registry):
        from open_maestro.orchestrator.pm import ProjectManager

        seen: dict[str, object] = {}
        real_init = ChainExecutor.__init__

        def spy_init(self, *args, **kwargs):
            seen["pin"] = kwargs.get("pin")
            real_init(self, *args, **kwargs)

        pm = ProjectManager(runtime=FakeRuntime(), registry=sample_registry)
        with (
            patch.object(ChainExecutor, "__init__", spy_init),
            patch.object(ChainExecutor, "execute", AsyncMock(return_value=AgentResult("ok"))),
        ):
            await pm.handle(
                "implement a parser",
                agent_id="engineer",
                model="claude-haiku",
                chain=True,
                swarm=False,
                pin_runtime=True,
            )
            assert seen["pin"] == RuntimePin("fake", "claude-haiku")
            await pm.handle("implement a parser", agent_id="engineer", chain=True, swarm=False)
            assert seen["pin"] is None


class TestPlannerRows:
    """MAE-200 review (HIGH-2): planning calls are paid and counted."""

    async def test_planner_usage_is_folded_into_the_totals(self, sample_registry):
        from open_maestro.orchestrator.pm import ProjectManager

        class PlanningRuntime(FakeRuntime):
            def __init__(self) -> None:
                super().__init__(
                    json.dumps({"steps": [{"agent_id": "engineer", "purpose": "build"}]})
                )
                self.models: list[str | None] = []

            async def run(self, prompt, config=None):
                self.models.append(config.model if config else None)
                result = await super().run(prompt, config)
                result.input_tokens, result.output_tokens, result.cost_usd = 7, 3, 0.002
                return result

        runtime = PlanningRuntime()
        executed = AgentResult(
            "chain ok",
            cost_usd=0.01,
            input_tokens=10,
            output_tokens=5,
            metadata={
                "chain": True,
                "steps": [
                    {
                        "index": 1,
                        "agent": "engineer",
                        "runtime": "fake",
                        "model": "claude-haiku",
                        "tokens": {"input": 10, "output": 5},
                        "cost": 0.01,
                        "is_error": False,
                    }
                ],
            },
        )
        pm = ProjectManager(runtime=runtime, registry=sample_registry, critic_gate=False)
        with patch.object(ChainExecutor, "execute", AsyncMock(return_value=executed)):
            result = await pm.handle(
                "implement a parser",
                agent_id="engineer",
                model="claude-haiku",
                chain=True,
                swarm=False,
                pin_runtime=True,
            )

        # The planner ran on the pinned runtime with the pinned model.
        assert runtime.models == ["claude-haiku"]
        steps = result.metadata["steps"]
        assert [s["agent"] for s in steps] == ["engineer", "planner"]
        assert (steps[1]["runtime"], steps[1]["model"], steps[1]["index"]) == (
            "fake",
            "claude-haiku",
            2,
        )
        assert result.cost_usd == pytest.approx(0.012)
        assert (result.input_tokens, result.output_tokens) == (17, 8)


class TestPartialUsage:
    """MAE-200 review round 2: a critic pass that reported no usage must make
    the totals a flagged lower bound, never a silent total."""

    def test_critic_with_no_usage_marks_step_partial(self):
        from open_maestro.orchestrator.chain import step_usage

        result = AgentResult(
            text="ok",
            input_tokens=3,
            output_tokens=2,
            cost_usd=0.1,
            metadata={"critic_usage": {"input": None, "output": None, "cost": None}},
        )
        usage = step_usage(result)
        assert usage["cost"] == 0.1
        assert usage["partial"] is True

    def test_counted_critic_is_not_partial(self):
        from open_maestro.orchestrator.chain import step_usage

        result = AgentResult(
            text="ok",
            input_tokens=3,
            output_tokens=2,
            cost_usd=0.1,
            metadata={"critic_usage": {"input": 1, "output": 2, "cost": 0.05}},
        )
        usage = step_usage(result)
        assert usage["tokens"] == {"input": 4, "output": 4}
        assert usage["cost"] == pytest.approx(0.15)
        assert usage["partial"] is False
        assert step_usage(AgentResult(text="ok", cost_usd=0.1))["partial"] is False

    def test_step_record_and_totals_honour_partial(self):
        from open_maestro.orchestrator.chain import StepResult, aggregate_steps, step_record

        agent = AgentDefinition(id="engineer", name="Engineer", role="engineer")
        sr = StepResult(
            step=HandoffStep(agent_id="engineer", purpose="build"),
            agent=agent,
            runtime_name="claude-cli",
            model="claude-haiku",
            result=AgentResult(
                text="ok",
                input_tokens=3,
                output_tokens=2,
                cost_usd=0.1,
                metadata={"critic_usage": {"input": None, "output": None, "cost": None}},
            ),
        )
        entry = step_record(1, sr)
        assert entry["partial"] is True
        totals = aggregate_steps([entry])
        assert totals["cost"] == 0.1
        assert totals["usage_partial"] is True

    def test_aggregate_honours_explicit_partial_key(self):
        from open_maestro.orchestrator.chain import aggregate_steps

        entry = {
            "index": 1,
            "runtime": "claude-cli",
            "tokens": {"input": 1, "output": 1},
            "cost": 0.1,
            "partial": True,
        }
        assert aggregate_steps([entry])["usage_partial"] is True
        entry.pop("partial")
        assert aggregate_steps([entry])["usage_partial"] is False


class RecordingBus:
    """Duck-typed event bus that keeps every (event, payload) the chain emits."""

    def __init__(self) -> None:
        self.events: list[tuple[str, dict]] = []

    async def emit(self, event_type: str, payload: dict) -> None:
        self.events.append((event_type, dict(payload)))

    def payloads(self, name: str) -> list[dict]:
        return [p for e, p in self.events if e == name]


async def _characterize(gate_registry):
    """A 2-step chain (engineer, researcher) whose critic BLOCKs step 1."""
    runtime = GateRuntime()
    bus = RecordingBus()
    with patch(
        "open_maestro.orchestrator.chain.critic_mod.detect_source_changes",
        side_effect=[[], [("src/app.py", 80)]],
    ):
        result = await _run_chain(
            gate_registry,
            [
                HandoffStep(agent_id="engineer", purpose="implement the parser"),
                HandoffStep(agent_id="researcher", purpose="summarise"),
            ],
            runtime,
            event_bus=bus,
        )
    return result, runtime, bus


class TestChainCharacterization:
    """Written against ``main`` before any B1.2/B1.4 change (build plan X-4, §6)."""

    async def test_no_hook_output_identical(self, gate_registry):
        result, runtime, bus = await _characterize(gate_registry)
        assert result.text == (
            "# Chain result (2 step(s))\n\n"
            "## Engineer (engineer)\nRuntime: echo | Model: model-x\n\n"
            "step output\n\n---\n⚠️ CODE REVIEW BLOCK (code-critic)\n"
            "- hardcoded secret in src/app.py:12\n\n"
            "## Researcher (research)\nRuntime: echo | Model: model-x\n\nstep output\n"
        )
        assert runtime.step_calls == 2
        assert len(runtime.critic_calls) == 1
        order = [(e, p.get("step")) for e, p in bus.events if e.startswith("chain.step")]
        assert order == [
            ("chain.step_started", 1),
            ("chain.step_completed", 1),
            ("chain.step_started", 2),
            ("chain.step_completed", 2),
        ]
        assert result.metadata["critic_verdict"] == "BLOCK"
        assert [s.get("verdict") for s in result.metadata["steps"]] == ["BLOCK", None]

    async def test_critic_gate_event_payload_today(self, gate_registry):
        """Only what ``main`` emitted before B1.2: passes there and here."""
        _result, _runtime, bus = await _characterize(gate_registry)
        names = [e for e, _ in bus.events]
        # The gate is emitted after the critic pass and before step 1 completes.
        assert names.index("chain.critic_gate") < names.index("chain.step_completed")
        (payload,) = bus.payloads("chain.critic_gate")
        # The pre-B1.2 keys keep their values; B1.2 only adds keys (DN-e2-5).
        today = {"verdict": "BLOCK", "step_agent": "engineer", "files": ["src/app.py"]}
        assert {k: payload[k] for k in today} == today


class ApproveRuntime(GateRuntime):
    """GateRuntime whose critic approves, listing a 9-row findings table."""

    async def run(self, prompt: str, config: AgentConfig | None = None) -> AgentResult:
        if "Review the implementation" in prompt:
            self.critic_calls.append(prompt)
            rows = "\n".join(f"| LOW | src/m{i}.py | {i} | nit {i} | fix {i} |" for i in range(9))
            return AgentResult(
                text="## Verdict: APPROVE\n\n## Findings\n\n"
                "| Severity | File | Line | Issue | Fix |\n|---|---|---|---|---|\n" + rows
            )
        self.step_calls += 1
        return AgentResult(text="step output")


class CriticStepRuntime(GateRuntime):
    """The qa-003 round 3 chain (D-4): the planner's critic *step* writes a bare
    ``VERDICT: BLOCK`` line, no ``## Verdict:`` heading."""

    async def run(self, prompt: str, config: AgentConfig | None = None) -> AgentResult:
        if "Review the implementation" in prompt:
            self.critic_calls.append(prompt)
            return AgentResult(text="## Verdict: WARN\n\n## Findings\n- weak test in t.py:3")
        self.step_calls += 1
        if self.step_calls == 2:
            return AgentResult(
                text="VERDICT: BLOCK\n\nCRITICAL `docs/intake/synthesis-2026-12-01.md` — "
                "Required output artifact was never persisted"
            )
        return AgentResult(text="step output")


class TestChainCriticGateEvents:
    """B1.2: the chain's gates carry findings, step and total (MAE-132/AC1),
    and the worst verdict survives ``_synthesize`` (MAE-204)."""

    async def test_critic_gate_event_full_payload(self, gate_registry):
        """The full DN-e2-5 payload (``main`` emitted only verdict/step_agent/files)."""
        _result, _runtime, bus = await _characterize(gate_registry)
        (payload,) = bus.payloads("chain.critic_gate")
        assert payload == {
            "verdict": "BLOCK",
            "critic": "code-critic",
            "scope": "chain",
            "mode": "advisory",
            "step": 1,
            "total": 2,
            "step_agent": "engineer",
            "files": ["src/app.py"],
            "findings": [{"loc": "src/app.py:12", "text": "hardcoded secret in src/app.py:12"}],
        }

    async def test_approve_is_pass_on_the_event_and_findings_are_uncapped(self, gate_registry):
        runtime = ApproveRuntime()
        bus = RecordingBus()
        with patch(
            "open_maestro.orchestrator.chain.critic_mod.detect_source_changes",
            side_effect=[[], [("src/app.py", 80)]],
        ):
            result = await _run_chain(
                gate_registry,
                [HandoffStep(agent_id="engineer", purpose="implement")],
                runtime,
                event_bus=bus,
            )
        (payload,) = bus.payloads("chain.critic_gate")
        assert payload["verdict"] == "PASS"
        assert len(payload["findings"]) == 9
        assert payload["findings"][0] == {"loc": "src/m0.py:0", "text": "LOW — nit 0 — fix 0"}
        # Terminal text keeps the critic's own word (goldens, DN-e2-5).
        assert "Code review (code-critic): APPROVE" in result.text

    async def test_planner_critic_step_block_reaches_the_result(self, gate_registry):
        runtime = CriticStepRuntime()
        bus = RecordingBus()
        with patch(
            "open_maestro.orchestrator.chain.critic_mod.detect_source_changes",
            side_effect=[[], [("src/app.py", 80)]],
        ):
            result = await _run_chain(
                gate_registry,
                [
                    HandoffStep(agent_id="engineer", purpose="implement"),
                    HandoffStep(agent_id="code-critic", purpose="review"),
                ],
                runtime,
                event_bus=bus,
            )
        # Spec v0.2 §1: a planner-chosen critic *step* is a step, not a critic
        # pass: it emits no gate; only step 1's critic pass does.
        gates = bus.payloads("chain.critic_gate")
        assert [(g["verdict"], g["step"], g["step_agent"]) for g in gates] == [
            ("WARN", 1, "engineer"),
        ]
        # Its bare "VERDICT: BLOCK" (CB-2) reaches the step row, and _synthesize
        # keeps the worst verdict for the record (MAE-204).
        assert result.metadata["critic_verdict"] == "BLOCK"
        assert [s.get("verdict") for s in result.metadata["steps"]] == ["WARN", "BLOCK"]
        completed = bus.payloads("chain.step_completed")
        assert completed[1]["verdict"] == "BLOCK"
