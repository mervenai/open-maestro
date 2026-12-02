"""Claude Code subagents stay on the pin, and the record names every model (MAE-217).

qa-003 round 2, D-13: under ``--runtime claude-cli --model claude-haiku`` the
operator's ``~/.claude/agents`` ran through the ``Agent`` tool on Opus 5.5 and
Sonnet 5.5 (51% of the spend) while the record said haiku, and a subagent of a
read-only research step wrote a file. Policy: a pinned turn never spends on a
model outside the pin, and the record never hides spend.

The two ``claude-subagent-*`` stream fixtures are sanitized live captures from
claude 2.1.292: a Haiku turn delegating to a ``model: "sonnet"`` subagent, once
without and once with ``CLAUDE_CODE_SUBAGENT_MODEL{,_FORCE}`` set.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest
import yaml

from open_maestro.agents.definition import AgentDefinition
from open_maestro.agents.registry import AgentRegistry
from open_maestro.events.bus import EventBus
from open_maestro.orchestrator.chain import ChainPlanner, step_record
from open_maestro.orchestrator.pm import ProjectManager
from open_maestro.orchestrator.swarm import SwarmPlanner
from open_maestro.runtime.base import (
    AgentConfig,
    AgentResult,
    AgentRuntime,
    pinned_turn,
    turn_is_pinned,
)
from open_maestro.runtime.claude_cli import (
    SMALL_FAST_MODEL_ENV,
    SUBAGENT_MODEL_ENV,
    SUBAGENT_MODEL_FORCE_ENV,
    ClaudeCLIRuntime,
    subagent_pin_env,
)
from open_maestro.runtime.stream_parse import claude_model_usage, model_key, off_pin_report
from open_maestro.security.policy import SUBAGENT_TOOLS, subagent_block
from open_maestro.turns import TurnOutcome
from open_maestro.turns.records import RunRecord, RunRecorder, RunRecordStore

FIXTURES = Path(__file__).parent / "fixtures" / "stream"
OFF_PIN = FIXTURES / "claude-subagent-off-pin.ndjson"
PINNED = FIXTURES / "claude-subagent-pinned.ndjson"
NO_SUBAGENT = FIXTURES / "claude-read-tool.ndjson"
HAIKU = "claude-haiku-4-5-20251001"  # what --model claude-haiku resolves to


@pytest.fixture(autouse=True)
def fresh_bus():
    EventBus._instance = None
    yield
    EventBus._instance = None


# -- (a) the pin reaches subagents -------------------------------------------


def test_pin_env_only_inside_a_pinned_turn() -> None:
    assert subagent_pin_env(HAIKU) == {}
    with pinned_turn(True):
        assert subagent_pin_env(HAIKU) == {
            SUBAGENT_MODEL_ENV: HAIKU,
            SUBAGENT_MODEL_FORCE_ENV: "1",
            SMALL_FAST_MODEL_ENV: HAIKU,
        }
        assert subagent_pin_env(None) == {}  # no --model, nothing to force
        # The background "small fast" model moves only onto a Haiku-class pin.
        assert subagent_pin_env("claude-sonnet-5-5") == {
            SUBAGENT_MODEL_ENV: "claude-sonnet-5-5",
            SUBAGENT_MODEL_FORCE_ENV: "1",
        }
    with pinned_turn(False):
        assert subagent_pin_env(HAIKU) == {}
    assert not turn_is_pinned()


def _fake_claude(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fixture: Path) -> Path:
    """A ``claude`` on PATH that dumps its env to a file and prints ``fixture``."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    env_dump = tmp_path / "env.txt"
    script = bin_dir / "claude"
    script.write_text(
        "#!/bin/sh\n"
        f'echo "model=${{{SUBAGENT_MODEL_ENV}:-unset}}" > "{env_dump}"\n'
        f'echo "force=${{{SUBAGENT_MODEL_FORCE_ENV}:-unset}}" >> "{env_dump}"\n'
        f'echo "small=${{{SMALL_FAST_MODEL_ENV}:-unset}}" >> "{env_dump}"\n'
        f'cat "{fixture}"\n',
        encoding="utf-8",
    )
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    for name in (SUBAGENT_MODEL_ENV, SUBAGENT_MODEL_FORCE_ENV, SMALL_FAST_MODEL_ENV):
        monkeypatch.delenv(name, raising=False)
    return env_dump


async def test_pinned_claude_turn_sets_the_subagent_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env_dump = _fake_claude(tmp_path, monkeypatch, PINNED)
    with pinned_turn(True):
        await ClaudeCLIRuntime().run("hi", AgentConfig(model="claude-haiku"))
    assert env_dump.read_text().split() == [f"model={HAIKU}", "force=1", f"small={HAIKU}"]


async def test_unpinned_claude_turn_leaves_the_env_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env_dump = _fake_claude(tmp_path, monkeypatch, PINNED)
    await ClaudeCLIRuntime().run("hi", AgentConfig(model="claude-haiku"))
    assert env_dump.read_text().split() == ["model=unset", "force=unset", "small=unset"]


class _PinProbe(AgentRuntime):
    """Records whether each call ran inside a pinned turn."""

    def __init__(self) -> None:
        self.pinned: list[bool] = []
        self.configs: list[AgentConfig | None] = []

    @property
    def runtime_name(self) -> str:
        return "claude-cli"

    async def run(self, prompt: str, config: AgentConfig | None = None) -> AgentResult:
        self.pinned.append(turn_is_pinned())
        self.configs.append(config)
        return AgentResult(text="ok")

    async def run_with_hooks(self, prompt, tool_guard=None, blocked_tools=None, config=None):
        return await self.run(prompt, config)

    async def resume(self, session_id, prompt, config=None):
        return await self.run(prompt, config)


def test_sdk_handoff_gets_the_pin_env_too() -> None:
    """claude-cli hands guarded calls to the Agent SDK when an API key is set."""
    pytest.importorskip("claude_agent_sdk")
    from open_maestro.runtime.claude_sdk import ClaudeSDKRuntime

    config = AgentConfig(model="claude-haiku")
    with pinned_turn(True):
        options = ClaudeSDKRuntime()._build_options("x", config)
    assert options.env[SUBAGENT_MODEL_FORCE_ENV] == "1"
    assert options.env[SUBAGENT_MODEL_ENV] == options.model  # the SDK's own --model
    unpinned = ClaudeSDKRuntime()._build_options("x", config).env
    assert SUBAGENT_MODEL_ENV not in unpinned and SUBAGENT_MODEL_FORCE_ENV not in unpinned


async def test_pin_reaches_chain_steps_and_parallel_workers() -> None:
    """Chain steps (and swarm workers, which run under asyncio.gather) see the pin."""
    import asyncio
    from unittest.mock import patch

    from open_maestro.config.capabilities import TaskProfiler
    from open_maestro.orchestrator.chain import ChainExecutor, _Selection

    runtime = _PinProbe()
    agent = AgentDefinition(id="engineer", name="Engineer", role="engineer", tools=["Write"])
    executor = ChainExecutor(AgentRegistry({"engineer": agent}), critic_gate=False)
    profile = TaskProfiler.from_prompt("x")

    async def step(idx: int) -> None:
        await executor._run_agent(
            agent, "x", idx=idx, profile=profile, selection=_Selection("claude-cli", "m")
        )

    with patch.object(ChainExecutor, "_make_runtime", return_value=runtime):
        with pinned_turn(True):
            await step(1)
            await asyncio.gather(step(2), step(3))
        await step(4)
    assert runtime.pinned == [True, True, True, False]


@pytest.mark.parametrize("pin", [True, False])
async def test_pm_handle_scopes_the_pin_to_the_turn(pin: bool) -> None:
    runtime = _PinProbe()
    agent = AgentDefinition(id="engineer", name="Engineer", role="engineer", tools=["Write"])
    pm = ProjectManager(runtime=runtime, registry=AgentRegistry({"engineer": agent}))
    await pm.handle("write the file", agent_id="engineer", pin_runtime=pin)
    assert runtime.pinned == [pin]
    assert not turn_is_pinned()  # restored after the turn


# -- (b) read-only steps cannot delegate -------------------------------------


@pytest.mark.parametrize(
    ("role", "tools", "blocked"),
    [
        ("research", ["Read", "Write"], True),  # read-only role, whatever its tools
        ("qa", ["Read", "Grep", "Bash"], True),  # code-critic's role
        ("documentation", ["Read", "Grep"], True),  # declared tools, none mutating
        ("engineer", ["Read", "Write"], False),
        ("engineer", [], False),  # no tool list: may use every tool
    ],
)
def test_subagent_block_by_role(role: str, tools: list[str], blocked: bool) -> None:
    agent = AgentDefinition(id="a", name="A", role=role, tools=tools)
    assert subagent_block(agent) == (SUBAGENT_TOOLS if blocked else frozenset())


_BUNDLED_AGENTS = Path(__file__).resolve().parents[1] / "agents"


@pytest.mark.parametrize(
    ("agent_id", "blocked"),
    [
        ("research", True),
        ("code-critic", True),  # role qa
        ("security", True),  # keeps Bash, blocks Write/Edit
        ("clerk-ops", True),  # keeps Bash, blocks Write/Edit
        ("engineer", False),
        ("javascript-engineer", False),
        ("documentation", False),  # writes docs
    ],
)
def test_subagent_block_on_the_bundled_agents(agent_id: str, blocked: bool) -> None:
    agent = AgentDefinition.from_markdown(_BUNDLED_AGENTS / f"{agent_id}.md")
    assert bool(subagent_block(agent)) is blocked


async def test_read_only_role_gets_agent_disallowed() -> None:
    runtime = _PinProbe()
    agent = AgentDefinition(id="research", name="Research", role="research", tools=["Read"])
    pm = ProjectManager(runtime=runtime, registry=AgentRegistry({"research": agent}))
    await pm.handle("synthesize the brief", agent_id="research")
    (config,) = runtime.configs
    assert config is not None and SUBAGENT_TOOLS <= set(config.blocked_tools or ())
    args = ClaudeCLIRuntime()._build_args("x", config=config)
    disallowed = args[args.index("--disallowedTools") + 1].split(",")
    # Both names reach claude: "Agent" (2.1.x) and its legacy name "Task".
    assert {"Agent", "Task"} <= set(disallowed)
    assert disallowed == sorted(disallowed)


async def test_read_only_prompt_blocks_delegation_for_a_writer_too() -> None:
    runtime = _PinProbe()
    agent = AgentDefinition(id="engineer", name="Engineer", role="engineer", tools=["Write"])
    pm = ProjectManager(runtime=runtime, registry=AgentRegistry({"engineer": agent}))
    await pm.handle("review the plan", agent_id="engineer", read_only=True)
    assert SUBAGENT_TOOLS <= set(runtime.configs[-1].blocked_tools or ())


async def test_writer_role_may_still_delegate() -> None:
    runtime = _PinProbe()
    agent = AgentDefinition(id="engineer", name="Engineer", role="engineer", tools=["Write"])
    pm = ProjectManager(runtime=runtime, registry=AgentRegistry({"engineer": agent}))
    await pm.handle("write the file", agent_id="engineer")
    assert not SUBAGENT_TOOLS & set(runtime.configs[-1].blocked_tools or ())


@pytest.mark.parametrize("planner_cls", [ChainPlanner, SwarmPlanner])
async def test_planners_cannot_delegate(planner_cls: type) -> None:
    runtime = _PinProbe()
    agent = AgentDefinition(id="engineer", name="Engineer", role="engineer")
    planner = planner_cls(runtime=runtime, registry=AgentRegistry({"engineer": agent}))
    await planner.plan("do a thing")
    assert SUBAGENT_TOOLS <= set(runtime.configs[-1].blocked_tools or ())


# -- (c) the stream's model report --------------------------------------------


def test_model_key_folds_dates_and_context_suffixes() -> None:
    assert model_key(HAIKU) == model_key("claude-haiku-4-5") == model_key("Claude-Haiku-4-5[1m]")
    assert model_key("claude-sonnet-5-5") != model_key("claude-haiku-4-5")


def test_off_pin_subagent_fixture_is_reported() -> None:
    usage = claude_model_usage(OFF_PIN.read_text(encoding="utf-8"))
    assert usage["subagent_calls"] == 1
    assert usage["models_seen"] == ["claude-haiku-4-5", "claude-sonnet-5-5"]
    # modelUsage attributes total_cost_usd (0.1294714) per model.
    assert usage["model_usage"]["claude-sonnet-5-5"]["cost"] == pytest.approx(0.052434)
    report = off_pin_report(usage, HAIKU)
    assert report["off_pin_models"] == {"claude-sonnet-5-5": pytest.approx(0.052434)}
    assert "subagent_models_unknown" not in report


def test_forced_subagent_fixture_stays_on_the_pin() -> None:
    report = off_pin_report(claude_model_usage(PINNED.read_text(encoding="utf-8")), HAIKU)
    assert report == {"models_seen": ["claude-haiku-4-5"]}


def test_no_subagent_fixture_is_clean() -> None:
    usage = claude_model_usage(NO_SUBAGENT.read_text(encoding="utf-8"))
    assert usage["subagent_calls"] == 0
    report = off_pin_report(usage, HAIKU)
    assert "off_pin_models" not in report and "subagent_models_unknown" not in report


def test_subagent_without_model_info_is_unknown() -> None:
    """An older CLI: an Agent call, no modelUsage, no resolvedModel."""
    stream = "\n".join(
        [
            '{"type":"assistant","message":{"model":"claude-haiku-4-5","content":'
            '[{"type":"tool_use","id":"t1","name":"Agent","input":{"prompt":"x"}}]}}',
            '{"type":"user","message":{"content":[{"type":"tool_result","tool_use_id":"t1"}]}}',
            '{"type":"result","total_cost_usd":0.5,"usage":{"input_tokens":1}}',
        ]
    )
    report = off_pin_report(claude_model_usage(stream), HAIKU)
    assert report["subagent_models_unknown"] is True
    assert "off_pin_models" not in report


async def test_runtime_attaches_the_report(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_claude(tmp_path, monkeypatch, OFF_PIN)
    result = await ClaudeCLIRuntime().run("hi", AgentConfig(model="claude-haiku"))
    assert result.cost_usd == pytest.approx(0.1294714)  # subagent spend included
    assert result.metadata["models_seen"] == ["claude-haiku-4-5", "claude-sonnet-5-5"]
    assert set(result.metadata["off_pin_models"]) == {"claude-sonnet-5-5"}


# -- (c) the run record --------------------------------------------------------


def _finalize(tmp_path: Path, meta: dict[str, Any], *, pinned: bool = True) -> dict[str, Any]:
    pin = ("claude-cli", "claude-haiku") if pinned else (None, None)
    record = RunRecord(id="R1", runtime=pin[0], model=pin[1])
    store = RunRecordStore(tmp_path)
    result = AgentResult(text="done", cost_usd=1.17, input_tokens=72, metadata=meta)
    with RunRecorder(store, EventBus(), record) as recorder:
        recorder.outcome = TurnOutcome(
            run_id="R1",
            result=result,
            runtime="claude-cli",
            model="claude-haiku",
            executed=True,
        )
    return yaml.safe_load(store.path("R1").read_text(encoding="utf-8"))


def test_pinned_single_agent_off_pin_spend_is_a_mismatch(tmp_path: Path) -> None:
    data = _finalize(
        tmp_path,
        {
            "models_seen": ["claude-haiku-4-5", "claude-opus-5-5"],
            "off_pin_models": {"claude-opus-5-5": 1.1171},
        },
    )
    assert data["runtime_mismatch"] is True
    assert data["models_seen"] == ["claude-haiku-4-5", "claude-opus-5-5"]
    (notice,) = data["notices"]
    assert "claude-opus-5-5 $1.1171" in notice and "pinned model claude-haiku" in notice
    assert data["cost"] == pytest.approx(1.17)  # the total is not reduced


def test_chain_steps_off_pin_are_summed_per_model(tmp_path: Path) -> None:
    def step(i: int, **extra: Any) -> dict[str, Any]:
        return {"index": i, "agent": f"a{i}", "runtime": "claude-cli", "model": "claude-haiku"}

    steps = [
        {**step(1), "models_seen": ["claude-haiku-4-5", "claude-opus-5-5"]},
        {**step(2), "models_seen": ["claude-haiku-4-5"]},
        {**step(3), "models_seen": ["claude-haiku-4-5", "claude-opus-5-5"]},
    ]
    steps[0]["off_pin_models"] = {"claude-opus-5-5": 0.34}
    steps[2]["off_pin_models"] = {"claude-opus-5-5": 0.22}
    data = _finalize(tmp_path, {"chain": True, "steps": steps})
    assert data["runtime_mismatch"] is True
    assert data["models_seen"] == ["claude-haiku-4-5", "claude-opus-5-5"]
    assert "claude-opus-5-5 $0.5600" in data["notices"][0]
    assert data["steps"][0]["models_seen"] == ["claude-haiku-4-5", "claude-opus-5-5"]


def test_unknown_subagent_model_marks_usage_partial(tmp_path: Path) -> None:
    data = _finalize(tmp_path, {"subagent_models_unknown": True, "models_seen": ["claude-haiku"]})
    assert data["subagent_models"] == "unknown"
    assert data["usage_partial"] is True
    assert data["runtime_mismatch"] is False


def test_clean_run_has_no_alarm(tmp_path: Path) -> None:
    data = _finalize(tmp_path, {"models_seen": ["claude-haiku-4-5"]})
    assert data["models_seen"] == ["claude-haiku-4-5"]
    assert (data["runtime_mismatch"], data["usage_partial"], data["notices"]) == (False, False, [])
    assert data["subagent_models"] is None


def test_unpinned_off_model_spend_is_a_notice_not_a_mismatch(tmp_path: Path) -> None:
    data = _finalize(tmp_path, {"off_pin_models": {"claude-opus-5-5": None}}, pinned=False)
    assert data["runtime_mismatch"] is False
    assert "claude-opus-5-5 cost unknown" in data["notices"][0]


def test_step_record_carries_the_report() -> None:
    from open_maestro.orchestrator.chain import pass_result

    agent = AgentDefinition(id="research", name="R", role="research")
    result = AgentResult(
        text="x",
        cost_usd=0.5,
        input_tokens=1,
        output_tokens=1,
        metadata={
            "models_seen": ["claude-haiku-4-5", "claude-opus-5-5"],
            "off_pin_models": {"claude-opus-5-5": 0.3},
        },
    )
    row = step_record(1, pass_result("research", agent, "claude-cli", "claude-haiku", result))
    assert row["off_pin_models"] == {"claude-opus-5-5": 0.3}
    assert "partial" not in row
    unknown = AgentResult(text="x", cost_usd=0.5, metadata={"subagent_models_unknown": True})
    row = step_record(2, pass_result("research", agent, "claude-cli", "claude-haiku", unknown))
    assert row["partial"] is True and row["subagent_models_unknown"] is True


# -- claude too old for the subagent pin ---------------------------------------


@pytest.mark.parametrize(
    ("output", "warned"),
    [("2.0.77 (Claude Code)", True), ("2.1.292 (Claude Code)", False), ("garbage", False)],
)
def test_old_claude_warns_once(
    output: str, warned: bool, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from open_maestro.runtime import claude_version

    calls: list[list[str]] = []

    def fake_run(argv: list[str], **_kw: Any) -> Any:
        calls.append(argv)
        return type("P", (), {"stdout": output, "returncode": 0})()

    claude_version._claude_version.cache_clear()
    claude_version.warn_if_claude_predates_pin.cache_clear()
    monkeypatch.setattr(claude_version.subprocess, "run", fake_run)
    with caplog.at_level("WARNING", logger=claude_version.__name__):
        claude_version.warn_if_claude_predates_pin()
        claude_version.warn_if_claude_predates_pin()
    claude_version._claude_version.cache_clear()
    claude_version.warn_if_claude_predates_pin.cache_clear()
    assert calls == [["claude", "--version"]]  # probed once per process
    assert len([r for r in caplog.records if "2.1.0" in r.getMessage()]) == (1 if warned else 0)
