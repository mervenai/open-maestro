"""A read-only step cannot modify project files by any tool (MAE-228, qa-003 D-22).

Round 3: design-001's read-only ``research`` call ran with ``--disallowedTools
Agent,Edit,Task,Write`` but ``--allowedTools Bash,Grep,Read,...``, wrote four
files through Bash heredocs and overwrote ``.open-maestro/milestones.yaml``.

Enforcement: a read-only step's config carries ``permission_mode="read-only"``.
claude-cli and claude-sdk enforce it in the permission layer, not with plan
mode (which only made the model decline, and refuse even ``ls``): ``dontAsk``,
no bare ``Bash`` in the allowlist but scoped read-only ``Bash(...)`` rules,
and deny rules for the edit and delegation tools, interpreters and in-place
writers.
openai-sdk drops every mutating tool. kimi-cli has no equivalent and records a
notice saying so.
"""

from __future__ import annotations

import asyncio
import sys
import types
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
import yaml

from open_maestro.agents.definition import AgentDefinition
from open_maestro.agents.registry import AgentRegistry
from open_maestro.events.bus import EventBus
from open_maestro.mcp.policy import readonly_mcp_tool_names
from open_maestro.orchestrator.chain import ChainExecutor, _Selection
from open_maestro.orchestrator.pm import ProjectManager
from open_maestro.runtime.base import AgentConfig, AgentResult, AgentRuntime
from open_maestro.runtime.claude_cli import ClaudeCLIRuntime
from open_maestro.runtime.claude_sdk import ClaudeSDKRuntime
from open_maestro.runtime.kimi_acp import _refuse_all_tools
from open_maestro.runtime.kimi_cli import KimiCLIRuntime
from open_maestro.runtime.openai_sdk import OpenAISDKRuntime
from open_maestro.runtime.permissions import (
    CLAUDE_READ_ONLY_BASH,
    CLAUDE_READ_ONLY_DENY,
    CLAUDE_READ_ONLY_DISALLOWED,
    is_read_only,
    read_only_allowed_tools,
)
from open_maestro.runtime.tools import ToolRegistry
from open_maestro.security.policy import step_permission_mode
from open_maestro.turns import TurnOutcome, run_id
from open_maestro.turns.records import RunRecord, RunRecorder, RunRecordStore

FIXTURES = Path(__file__).parent / "fixtures" / "stream"
BUNDLED_AGENTS = Path(__file__).resolve().parents[1] / "agents"
READ_ONLY = AgentConfig(
    model="claude-haiku",
    allowed_tools=["Bash", "Grep", "Read", "mcp__mcp-vector-search__search_code"],
    blocked_tools={"Agent", "Edit", "Task", "Write"},
    permission_mode="read-only",
    mcp_servers={"mcpServers": {"mcp-vector-search": {"command": "mvs"}}},
)


@pytest.fixture(autouse=True)
def fresh_bus() -> Iterator[None]:
    EventBus._instance = None
    yield
    EventBus._instance = None


def _flag(args: list[str], name: str) -> list[str]:
    return args[args.index(name) + 1].split(",") if name in args else []


# -- policy: which steps are read-only ---------------------------------------


@pytest.mark.parametrize(
    ("agent_id", "mode", "read_only_turn", "expected"),
    [
        ("research", "allow", False, "read-only"),  # D-22: the research step
        ("research", "yolo", False, "read-only"),  # read-only wins over yolo
        ("code-critic", None, False, "read-only"),
        # The QA family runs tests (pytest, npm test, curl): not read-only.
        ("qa", "allow", False, "allow"),
        ("api-qa", "allow", False, "allow"),
        ("web-qa", None, False, None),
        ("real-user", "allow", False, "allow"),
        ("qa", "allow", True, "read-only"),  # ... unless the turn is read-only
        ("engineer", "allow", False, "allow"),
        ("engineer", None, False, None),
        ("engineer", "allow", True, "read-only"),  # a read-only playbook prompt
        # Edit-restricted agents that write through Bash or MCP by design keep
        # their mode (code review C1): they are not read-only.
        ("imagemagick", "allow", False, "allow"),
        ("ops", "allow", False, "allow"),
        ("clerk-ops", "allow", False, "allow"),
        ("ticketing", "allow", False, "allow"),
        ("security", "allow", False, "allow"),
    ],
)
def test_step_permission_mode(
    agent_id: str, mode: str | None, read_only_turn: bool, expected: str | None
) -> None:
    agent = AgentDefinition.from_markdown(BUNDLED_AGENTS / f"{agent_id}.md")
    assert step_permission_mode(agent, mode, read_only_turn=read_only_turn) == expected


def test_read_only_allowlist_swaps_caller_bash_for_scoped_read_only_rules() -> None:
    assert read_only_allowed_tools(["Bash", "Read", "Bash(rm:*)"]) == [
        "Read",
        *CLAUDE_READ_ONLY_BASH,
    ]


def test_read_only_allowlist_adds_no_bash_to_an_agent_without_it() -> None:
    assert read_only_allowed_tools(["Read", "Grep"]) == ["Read", "Grep"]


# -- claude-cli argv -----------------------------------------------------------


@pytest.mark.parametrize("resume", [None, "5139dd89-2f0c-4c8e-9d61-0a7e3b2c4f10"])
def test_claude_cli_read_only_argv(resume: str | None) -> None:
    """D-22 ran on the resume path: a fresh call and a resumed one get the same flags."""
    args = ClaudeCLIRuntime()._build_args("x", resume_session=resume, config=READ_ONLY)
    assert args[args.index("--permission-mode") + 1] == "dontAsk"
    allowed = _flag(args, "--allowedTools")
    assert "Bash" not in allowed  # no blanket pre-approval of shell writes
    assert allowed[:3] == ["Grep", "Read", "mcp__mcp-vector-search__search_code"]
    assert set(CLAUDE_READ_ONLY_BASH) <= set(allowed)  # research keeps git log, ls, ...
    assert "mcp__mcp-vector-search__*" not in allowed  # no wildcard over mutating MCP tools
    # ... but the vetted read-only MCP tools stay (chain steps get them here too).
    assert set(readonly_mcp_tool_names(READ_ONLY.mcp_servers)) <= set(allowed)
    assert not any(name.endswith(("index_project", "save_report")) for name in allowed)
    disallowed = _flag(args, "--disallowedTools")
    assert set(CLAUDE_READ_ONLY_DISALLOWED) <= set(disallowed)
    assert set(CLAUDE_READ_ONLY_DENY) <= set(disallowed)
    assert disallowed == sorted(disallowed)


_CALLER_BASH = [
    ["Bash"],
    [" Bash "],
    ["Bash(*)"],
    ["Bash(rm:*)", "Read"],
    ["Read", "Bash", "Bash(:*)"],
    [],
    None,
]


@pytest.mark.parametrize("allowed", _CALLER_BASH)
def test_no_read_only_claude_cli_argv_has_bare_bash(allowed: list[str] | None) -> None:
    """Review: whatever the caller passes, no read-only argv pre-approves all of Bash."""
    config = AgentConfig(allowed_tools=allowed, permission_mode="read-only")
    args = ClaudeCLIRuntime()._build_args("x", config=config)
    rules = [r.strip() for r in _flag(args, "--allowedTools")]
    assert "Bash" not in rules
    assert [r for r in rules if r.startswith("Bash")] == list(CLAUDE_READ_ONLY_BASH)
    assert "ExitPlanMode" not in args and "ExitPlanMode" not in ",".join(args)
    assert args[args.index("--permission-mode") + 1] != "plan"
    assert "plan" not in args


@pytest.mark.parametrize("allowed", _CALLER_BASH)
def test_no_read_only_claude_sdk_options_have_bare_bash(
    sdk: types.ModuleType, allowed: list[str] | None
) -> None:
    config = AgentConfig(allowed_tools=allowed, permission_mode="read-only")
    options = ClaudeSDKRuntime()._build_options("x", config)
    rules = [r.strip() for r in options.allowed_tools or ()]
    assert "Bash" not in rules
    assert [r for r in rules if r.startswith("Bash")] == list(CLAUDE_READ_ONLY_BASH)
    assert "ExitPlanMode" not in (options.disallowed_tools or ())
    assert options.permission_mode == "dontAsk"


def test_claude_cli_writer_argv_is_unchanged() -> None:
    writer = AgentConfig(
        model="claude-haiku",
        allowed_tools=["Bash", "Edit", "Read", "Write"],
        permission_mode="allow",
        mcp_servers={"mcpServers": {"mcp-vector-search": {"command": "mvs"}}},
    )
    args = ClaudeCLIRuntime()._build_args("x", config=writer)
    assert args[args.index("--permission-mode") + 1] == "acceptEdits"
    assert _flag(args, "--allowedTools") == [
        "Bash",
        "Edit",
        "Read",
        "Write",
        "mcp__mcp-vector-search__*",
    ]
    # MAE-234/MAE-235: a writer's only disallowed rules are the step denies.
    assert _flag(args, "--disallowedTools") == agent_step_deny_rules_sorted(writer)


def agent_step_deny_rules_sorted(config: AgentConfig | None) -> list[str]:
    from open_maestro.runtime.permissions import agent_step_deny_rules

    return sorted(agent_step_deny_rules(config))


def test_read_only_step_without_allowlist_gets_read_only_bash_and_denies() -> None:
    args = ClaudeCLIRuntime()._build_args("x", config=AgentConfig(permission_mode="read-only"))
    assert _flag(args, "--allowedTools") == list(CLAUDE_READ_ONLY_BASH)
    assert args[args.index("--permission-mode") + 1] == "dontAsk"
    assert set(CLAUDE_READ_ONLY_DISALLOWED) <= set(_flag(args, "--disallowedTools"))


# -- claude-sdk options ----------------------------------------------------------


@dataclass
class _Options:
    system_prompt: str = ""
    model: str | None = None
    cwd: str | None = None
    extra_args: dict[str, Any] | None = None
    env: dict[str, str] = field(default_factory=dict)
    max_turns: int | None = None
    allowed_tools: list[str] | None = None
    disallowed_tools: list[str] | None = None
    permission_mode: str | None = None
    mcp_servers: dict[str, Any] | None = None
    setting_sources: list[str] | None = None  # MAE-241: always sent
    add_dirs: list[str] | None = None  # MAE-241: the project's CLAUDE.md


@pytest.fixture
def sdk() -> Iterator[types.ModuleType]:
    mod = types.ModuleType("claude_agent_sdk")
    mod.ClaudeAgentOptions = _Options  # type: ignore[attr-defined]
    with patch.dict(sys.modules, {"claude_agent_sdk": mod}):
        yield mod


def test_claude_sdk_read_only_options(sdk: types.ModuleType) -> None:
    options = ClaudeSDKRuntime()._build_options("x", READ_ONLY)
    assert options.permission_mode == "dontAsk"
    assert options.allowed_tools[:3] == ["Grep", "Read", "mcp__mcp-vector-search__search_code"]
    assert "Bash" not in options.allowed_tools
    assert set(readonly_mcp_tool_names(READ_ONLY.mcp_servers)) <= set(options.allowed_tools)
    assert set(CLAUDE_READ_ONLY_DISALLOWED) <= set(options.disallowed_tools or ())
    assert set(CLAUDE_READ_ONLY_DENY) <= set(options.disallowed_tools or ())


def test_claude_sdk_writer_options_keep_bash(sdk: types.ModuleType) -> None:
    options = ClaudeSDKRuntime()._build_options(
        "x", AgentConfig(allowed_tools=["Bash", "Write"], permission_mode="allow")
    )
    assert options.permission_mode == "acceptEdits"
    assert options.allowed_tools == ["Bash", "Write"]
    assert options.disallowed_tools == agent_step_deny_rules_sorted(None)


# -- other runtimes ------------------------------------------------------------


def test_openai_sdk_read_only_step_gets_no_mutating_tool() -> None:
    runtime = OpenAISDKRuntime(model="gpt-4o-mini", tool_registry=ToolRegistry.default())
    _, writer_tools = runtime._select_tools(AgentConfig())
    assert {"Bash", "Write"} <= set(writer_tools)
    _, tools = runtime._select_tools(AgentConfig(permission_mode="read-only"))
    assert "Bash" not in tools and "Write" not in tools
    assert "Read" in tools


def test_openai_sdk_read_only_step_gets_only_vetted_mcp_tools() -> None:
    runtime = OpenAISDKRuntime(model="gpt-4o-mini", tool_registry=ToolRegistry({}))
    servers = {"mcpServers": {"mcp-vector-search": {"command": "mvs"}}}

    class _McpTool:
        def __init__(self, name: str) -> None:
            self.name = name

        def to_openai_schema(self) -> dict[str, Any]:
            return {"type": "function", "function": {"name": self.name}}

    extra = [
        _McpTool("mcp__mcp-vector-search__search_code"),
        _McpTool("mcp__mcp-vector-search__index_project"),
    ]
    _, writer = runtime._select_tools(AgentConfig(mcp_servers=servers), extra_tools=extra)
    assert set(writer) == {t.name for t in extra}
    _, tools = runtime._select_tools(
        AgentConfig(mcp_servers=servers, permission_mode="read-only"), extra_tools=extra
    )
    assert set(tools) == {"mcp__mcp-vector-search__search_code"}


async def test_refuse_all_tools_guard() -> None:
    assert await _refuse_all_tools("ReadFile", {}) is False


class _FakeProcess:
    def __init__(self, stdout: bytes) -> None:
        self.stdout = asyncio.StreamReader()
        self.stdout.feed_data(stdout)
        self.stdout.feed_eof()
        self.stderr = asyncio.StreamReader()
        self.stderr.feed_eof()
        self.returncode = 0

    async def wait(self) -> int:
        return 0

    def kill(self) -> None:  # pragma: no cover
        pass


async def _invoke(runtime: Any, fixture: str, config: AgentConfig) -> AgentResult:
    data = (FIXTURES / fixture).read_bytes()

    async def fake_exec(*_args: str, **_kwargs: object) -> _FakeProcess:
        return _FakeProcess(data)

    with patch("asyncio.create_subprocess_exec", fake_exec):
        result: AgentResult = await runtime._invoke("hi", config=config)
    return result


async def test_kimi_cli_read_only_step_records_a_notice(tmp_path: Path) -> None:
    seen: list[tuple[str, dict[str, Any]]] = []
    EventBus().on("*", lambda name, payload: seen.append((name, payload)))
    config = AgentConfig(cwd=str(tmp_path), permission_mode="read-only")
    await _invoke(KimiCLIRuntime(cwd=str(tmp_path)), "kimi-session.ndjson", config)
    notices = [p["message"] for name, p in seen if name == "notice"]
    assert len(notices) == 1
    assert notices[0].startswith("read-only not enforceable on kimi-cli")


async def test_kimi_cli_writer_step_has_no_notice(tmp_path: Path) -> None:
    seen: list[str] = []
    EventBus().on("*", lambda name, payload: seen.append(name))
    await _invoke(KimiCLIRuntime(cwd=str(tmp_path)), "kimi-session.ndjson", AgentConfig())
    assert "notice" not in seen


# -- a read-only step that tried to write ----------------------------------------


async def test_attempted_bash_write_is_recorded_as_permission_denied(tmp_path: Path) -> None:
    """A read-only research step tried the D-22 heredoc; the stream's refusal
    becomes a ``runtime.permission_denied`` event and a record denial."""
    store = RunRecordStore(tmp_path)
    record = RunRecord(id="RO1", runtime="claude-cli", model="claude-haiku")
    bus = EventBus()
    with RunRecorder(store, bus, record) as recorder:
        token = run_id.set("RO1")
        try:
            result = await _invoke(
                ClaudeCLIRuntime(cwd=str(tmp_path)), "claude-read-only-bash-write.ndjson", READ_ONLY
            )
        finally:
            run_id.reset(token)
        recorder.outcome = TurnOutcome(
            run_id="RO1", result=result, runtime="claude-cli", model="claude-haiku", executed=True
        )
    data = yaml.safe_load(store.path("RO1").read_text(encoding="utf-8"))
    (denial,) = data["permission_denials"]
    assert denial["tool"] == "Bash"
    assert "milestones.yaml" in denial["input_summary"]


# -- the orchestrator passes read-only to the runtime -----------------------------


class _Probe(AgentRuntime):
    def __init__(self) -> None:
        self.configs: list[AgentConfig | None] = []

    @property
    def runtime_name(self) -> str:
        return "claude-cli"

    async def run(self, prompt: str, config: AgentConfig | None = None) -> AgentResult:
        self.configs.append(config)
        return AgentResult(text="ok")

    async def run_with_hooks(self, prompt, tool_guard=None, blocked_tools=None, config=None):
        return await self.run(prompt, config)

    async def resume(self, session_id, prompt, config=None):
        return await self.run(prompt, config)


async def test_pm_runs_the_bundled_research_agent_read_only() -> None:
    runtime = _Probe()
    agent = AgentDefinition.from_markdown(BUNDLED_AGENTS / "research.md")
    pm = ProjectManager(runtime=runtime, registry=AgentRegistry({"research": agent}))
    await pm.handle("analyse the brief", agent_id="research", permission_mode="allow")
    (config,) = runtime.configs
    assert is_read_only(config)
    args = ClaudeCLIRuntime()._build_args("x", config=config)
    assert args[args.index("--permission-mode") + 1] == "dontAsk"
    assert "Bash" not in _flag(args, "--allowedTools")


@pytest.mark.parametrize(
    ("agent_id", "bare_bash"),
    [("qa", True), ("web-qa", True), ("research", False), ("code-critic", False)],
)
async def test_pm_argv_bare_bash_only_for_the_qa_family(agent_id: str, bare_bash: bool) -> None:
    """Review: qa keeps Bash (pytest, npm test); research and code-critic do not."""
    runtime = _Probe()
    agent = AgentDefinition.from_markdown(BUNDLED_AGENTS / f"{agent_id}.md")
    pm = ProjectManager(runtime=runtime, registry=AgentRegistry({agent_id: agent}))
    await pm.handle("check the change", agent_id=agent_id, permission_mode="allow")
    config = runtime.configs[-1]
    assert config is not None
    args = ClaudeCLIRuntime()._build_args("x", config=config)
    assert ("Bash" in _flag(args, "--allowedTools")) is bare_bash
    # Either way the step may not delegate (MAE-217).
    assert {"Agent", "Task"} <= set(_flag(args, "--disallowedTools"))


async def test_pm_resumed_research_step_is_read_only_too() -> None:
    runtime = _Probe()
    agent = AgentDefinition.from_markdown(BUNDLED_AGENTS / "research.md")
    pm = ProjectManager(runtime=runtime, registry=AgentRegistry({"research": agent}))
    await pm.handle("analyse the brief", agent_id="research", session_id="s-1", resume=True)
    assert is_read_only(runtime.configs[-1])


async def test_chain_step_of_a_read_only_turn_is_read_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Code review I1: a writer step inside a read-only turn's chain."""
    from open_maestro.config.capabilities import TaskProfile

    probe = _Probe()
    executor = ChainExecutor(registry=AgentRegistry({}))
    monkeypatch.setattr(executor, "_make_runtime", lambda name: probe)
    writer = AgentDefinition.from_markdown(BUNDLED_AGENTS / "engineer.md")
    research = AgentDefinition.from_markdown(BUNDLED_AGENTS / "research.md")
    selection = _Selection("claude-cli", "claude-haiku")
    for agent, mode in ((writer, "read-only"), (writer, "allow"), (research, "allow")):
        await executor._run_agent(
            agent, "x", idx=1, profile=TaskProfile(), permission_mode=mode, selection=selection
        )
    assert [c.permission_mode if c else None for c in probe.configs] == [
        "read-only",
        "allow",
        "read-only",
    ]


async def test_pm_passes_read_only_to_the_chain(monkeypatch: pytest.MonkeyPatch) -> None:
    """Code review I1: pm hands a read-only turn's mode to the chain executor."""
    seen: dict[str, Any] = {}

    async def fake_execute(self: ChainExecutor, plan: Any, **kwargs: Any) -> AgentResult:
        seen.update(kwargs)
        return AgentResult(text="done", metadata={"chain": True})

    monkeypatch.setattr(ChainExecutor, "execute", fake_execute)
    agent = AgentDefinition.from_markdown(BUNDLED_AGENTS / "engineer.md")
    pm = ProjectManager(runtime=_Probe(), registry=AgentRegistry({"engineer": agent}))
    await pm.handle(
        "review the design", agent_id="engineer", read_only=True, chain=True, swarm=False
    )
    assert seen["permission_mode"] == "read-only"


async def test_pm_writer_keeps_its_mode() -> None:
    runtime = _Probe()
    agent = AgentDefinition.from_markdown(BUNDLED_AGENTS / "engineer.md")
    pm = ProjectManager(runtime=runtime, registry=AgentRegistry({"engineer": agent}))
    await pm.handle("write the file", agent_id="engineer", permission_mode="allow")
    assert runtime.configs[-1] is not None
    assert runtime.configs[-1].permission_mode == "allow"


# -- planner, swarm planner and router calls are read-only -------------------------


async def test_planner_swarm_planner_and_router_calls_are_read_only() -> None:
    """Review item 3: the LLM planning and routing calls only read."""
    from open_maestro.orchestrator.chain import ChainPlanner
    from open_maestro.orchestrator.router import LLMTaskRouter
    from open_maestro.orchestrator.swarm import SwarmPlanner

    research = AgentDefinition.from_markdown(BUNDLED_AGENTS / "research.md")
    registry = AgentRegistry({"research": research})
    probe = _Probe()
    await ChainPlanner(registry=registry, runtime=probe)._llm_plan("plan it")
    await SwarmPlanner(registry=registry, runtime=probe)._llm_plan("split it")
    await LLMTaskRouter(runtime=probe)._llm_select("route it", [research])
    assert len(probe.configs) >= 3
    for config in probe.configs:
        assert is_read_only(config)
        args = ClaudeCLIRuntime()._build_args("x", config=config)
        assert "Bash" not in _flag(args, "--allowedTools")
        assert {"Agent", "Task", "Write", "Edit"} <= set(_flag(args, "--disallowedTools"))
