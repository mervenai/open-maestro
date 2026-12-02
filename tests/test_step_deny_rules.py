"""Agents cannot write Maestro's state or change git history unasked (MAE-234, MAE-235).

qa-003 round 4: design-001's writer subagent ``Edit``ed
``.open-maestro/milestones.yaml`` (D-25), and intake-001's writer subagent ran
``git add && git commit`` in the client repository (D-26). Every Claude step,
writers included, now carries deny rules for both; Claude Code subagents run
with the parent's permission rules, so the rules reach them too.
"""

from __future__ import annotations

import sys
import types
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from open_maestro.agents.definition import AgentDefinition
from open_maestro.agents.registry import AgentRegistry
from open_maestro.config.capabilities import TaskProfile
from open_maestro.events.bus import EventBus
from open_maestro.orchestrator.chain import ChainExecutor, _Selection
from open_maestro.orchestrator.pm import ProjectManager
from open_maestro.runtime.base import AgentConfig, AgentResult, AgentRuntime
from open_maestro.runtime.claude_cli import ClaudeCLIRuntime
from open_maestro.runtime.claude_sdk import ClaudeSDKRuntime
from open_maestro.runtime.permissions import (
    CLAUDE_GIT_WRITE_DENY,
    CLAUDE_STATE_DIR_DENY,
    STATE_DIR_NOTICE,
    agent_step_deny_rules,
    read_only_tool_flags,
    with_state_dir_notice,
)
from open_maestro.security.policy import PermissionPolicy, evaluate

BUNDLED_AGENTS = Path(__file__).resolve().parents[1] / "agents"
WRITER = AgentConfig(
    model="claude-haiku",
    allowed_tools=["Bash", "Edit", "Read", "Write"],
    blocked_tools={"WebFetch"},
    permission_mode="allow",
)
READ_ONLY = AgentConfig(
    model="claude-haiku",
    allowed_tools=["Bash", "Grep", "Read"],
    blocked_tools={"Agent", "Edit", "Task", "Write"},
    permission_mode="read-only",
)


@pytest.fixture(autouse=True)
def fresh_bus() -> Iterator[None]:
    EventBus._instance = None
    yield
    EventBus._instance = None


def _flag(args: list[str], name: str) -> list[str]:
    return args[args.index(name) + 1].split(",")


# -- the rules ----------------------------------------------------------------------


# MAE-234 round 3: the protected state files, by name; awaiting-input.yaml is
# left writable for the bundle-execution kickoff handoff.
PROTECTED = (
    "milestones.yaml",
    "milestones.yaml.*",
    "milestones.state.json",
    "runs/**",
    "gates/**",
    "sessions/**",
    "reviews/**",
    "dashboards/**",
    "agents/**",
    "run.lock",
    "prompt_history.yaml",
    "prompt_inputs.yaml",
    "config.yaml",
    "playbook.yaml",
    "capabilities.yaml",
    "models.yaml",
    "mcp.json",
    "mcp.yaml",
    "dashboard_publish_history.yaml",
    "resume-log.md",
    ".gitignore",
    "todos.json",
)


def test_state_dir_rules_name_every_file_tool_and_the_shell() -> None:
    assert set(CLAUDE_STATE_DIR_DENY) == {
        *(
            f"{tool}(.open-maestro/{path})"
            for tool in ("Edit", "Write", "MultiEdit", "NotebookEdit")
            for path in PROTECTED
        ),
        "Bash(*.open-maestro*)",
    }


def test_state_dir_rules_leave_the_awaiting_input_marker_writable() -> None:
    """No rule names the marker and none covers the whole directory."""
    assert not [rule for rule in CLAUDE_STATE_DIR_DENY if "awaiting-input" in rule]
    assert not [rule for rule in CLAUDE_STATE_DIR_DENY if rule.endswith(".open-maestro/**)")]


def test_git_rules_cover_the_common_invocation_forms() -> None:
    """Review follow-up: ``git -C . commit``, ``/usr/bin/git push``, ``command
    git``, history rewrites and ``gh`` writes are denied as well."""
    assert {
        "Bash(git * commit*)",
        "Bash(git * push*)",
        "Bash(*/git commit*)",
        "Bash(*/git push*)",
        "Bash(command git*)",
        "Bash(gh pr:*)",
        "Bash(gh api:*)",
        "Bash(git merge:*)",
        "Bash(git rebase:*)",
        "Bash(git cherry-pick:*)",
        "Bash(git tag:*)",
        "Bash(git reset --hard*)",
    } <= set(CLAUDE_GIT_WRITE_DENY)


def test_git_rules_are_dropped_only_for_an_agent_that_allows_git_writes() -> None:
    assert set(CLAUDE_GIT_WRITE_DENY) <= set(agent_step_deny_rules(None))
    assert set(CLAUDE_GIT_WRITE_DENY) <= set(agent_step_deny_rules(AgentConfig()))
    allowed = agent_step_deny_rules(AgentConfig(allow_git_write=True))
    assert not set(CLAUDE_GIT_WRITE_DENY) & set(allowed)
    assert set(CLAUDE_STATE_DIR_DENY) <= set(allowed)


# -- claude-cli argv ------------------------------------------------------------------


def test_claude_cli_writer_argv_denies_state_dir_and_git_writes() -> None:
    args = ClaudeCLIRuntime()._build_args("x", config=WRITER)
    disallowed = _flag(args, "--disallowedTools")
    for path in PROTECTED:
        assert f"Edit(.open-maestro/{path})" in disallowed
    assert "Edit(.open-maestro/**)" not in disallowed
    assert not [rule for rule in disallowed if "awaiting-input" in rule]
    assert "Bash(*.open-maestro*)" in disallowed
    assert "Bash(git commit:*)" in disallowed
    assert "Bash(git push:*)" in disallowed
    assert disallowed == sorted({"WebFetch", *agent_step_deny_rules(WRITER)})
    # The writer keeps its own allowlist and mode.
    assert _flag(args, "--allowedTools") == ["Bash", "Edit", "Read", "Write"]
    assert args[args.index("--permission-mode") + 1] == "acceptEdits"


def test_claude_cli_read_only_argv_is_unchanged_except_the_additions() -> None:
    args = ClaudeCLIRuntime()._build_args("x", config=READ_ONLY)
    allowed, before = read_only_tool_flags(
        READ_ONLY.allowed_tools, READ_ONLY.blocked_tools, READ_ONLY.mcp_servers
    )
    assert _flag(args, "--allowedTools") == allowed
    assert _flag(args, "--disallowedTools") == sorted({*before, *agent_step_deny_rules(None)})


def test_claude_cli_call_without_config_still_denies() -> None:
    args = ClaudeCLIRuntime()._build_args("x")
    assert _flag(args, "--disallowedTools") == sorted(agent_step_deny_rules(None))


def test_claude_cli_git_writer_keeps_git_but_not_the_state_dir() -> None:
    config = AgentConfig(allowed_tools=["Bash"], allow_git_write=True)
    disallowed = _flag(ClaudeCLIRuntime()._build_args("x", config=config), "--disallowedTools")
    assert not [rule for rule in disallowed if rule.startswith("Bash(git ")]
    assert "Edit(.open-maestro/milestones.yaml)" in disallowed


# -- claude-sdk options ---------------------------------------------------------------


@dataclass
class _Options:
    system_prompt: str = ""
    model: str | None = None
    cwd: str | None = None
    extra_args: dict[str, Any] | None = None
    env: dict[str, str] | None = None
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


def test_claude_sdk_writer_options_deny_state_dir_and_git_writes(sdk: types.ModuleType) -> None:
    options = ClaudeSDKRuntime()._build_options("x", WRITER)
    assert options.disallowed_tools == sorted({"WebFetch", *agent_step_deny_rules(WRITER)})
    assert options.allowed_tools == ["Bash", "Edit", "Read", "Write"]


def test_claude_sdk_read_only_options_add_the_rules(sdk: types.ModuleType) -> None:
    options = ClaudeSDKRuntime()._build_options("x", READ_ONLY)
    _, before = read_only_tool_flags(
        READ_ONLY.allowed_tools, READ_ONLY.blocked_tools, READ_ONLY.mcp_servers
    )
    assert options.disallowed_tools == sorted({*before, *agent_step_deny_rules(None)})


def test_claude_sdk_git_writer_keeps_git(sdk: types.ModuleType) -> None:
    options = ClaudeSDKRuntime()._build_options("x", AgentConfig(allow_git_write=True))
    assert "Bash(git commit:*)" not in options.disallowed_tools
    assert "Edit(.open-maestro/milestones.yaml)" in options.disallowed_tools


def test_allow_git_write_is_not_forwarded_as_an_sdk_option(sdk: types.ModuleType) -> None:
    """``_Options`` has no such field: passing it would raise TypeError."""
    ClaudeSDKRuntime()._build_options("x", AgentConfig(allow_git_write=True))


# -- agent frontmatter ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("agent_id", "allowed"),
    [
        ("version-control", True),
        ("ops", True),
        ("vercel-ops", True),
        ("engineer", False),
        ("local-ops", False),
        ("aws-ops", False),
        ("gcp-ops", False),
        ("digitalocean-ops", False),
        ("clerk-ops", False),
    ],
)
def test_only_version_control_agents_declare_git_writes(agent_id: str, allowed: bool) -> None:
    agent = AgentDefinition.from_markdown(BUNDLED_AGENTS / f"{agent_id}.md")
    assert agent.allow_git_write is allowed
    assert AgentConfig(**agent.to_config()).allow_git_write is allowed


def test_allow_git_write_survives_extends() -> None:
    base = AgentDefinition(id="b", name="b", role="ops", allow_git_write=True)
    child = AgentDefinition(id="c", name="c", role="ops")
    assert AgentDefinition.merge(base, child).allow_git_write is True


# -- in-process tool guard (runtimes that call evaluate) --------------------------------


@pytest.mark.parametrize(
    ("tool", "tool_input"),
    [
        ("Edit", {"file_path": "/p/.open-maestro/milestones.yaml"}),
        ("Write", {"file_path": ".open-maestro/milestones.yaml"}),
        ("NotebookEdit", {"notebook_path": ".open-maestro/runs/x.ipynb"}),
        ("Edit", {"file_path": "/p/.open-maestro/milestones.yaml.sha256"}),
        ("Write", {"file_path": "/p/.open-maestro/sessions/s1.json"}),
        ("Write", {"file_path": "/p/.open-maestro/config.yaml"}),
        ("Write", {"file_path": "/p/.open-maestro/x/../milestones.yaml"}),
        ("Write", {"file_path": "/p/.open-maestro/Milestones.YAML"}),
        ("Bash", {"command": "cat > .open-maestro/awaiting-input.yaml <<EOF\nq: 1\nEOF"}),
        ("Bash", {"command": "cp plan.yaml .open-maestro/milestones.yaml"}),
        ("Bash", {"command": "cd .open-maestro && ls"}),
    ],
)
async def test_guard_denies_state_dir_writes_in_every_mode(
    tool: str, tool_input: dict[str, Any]
) -> None:
    for mode in ("allow", "yolo"):
        assert not await evaluate(tool, tool_input, None, PermissionPolicy(mode=mode))


@pytest.mark.parametrize(
    ("tool", "tool_input"),
    [
        ("Read", {"file_path": ".open-maestro/milestones.yaml"}),
        ("Edit", {"file_path": "docs/open-maestro.md"}),
        ("Bash", {"command": "ls docs"}),
        ("Bash", {"command": 'grep -rn ".open-maestro" docs/'}),
        ("Bash", {"command": "cat <<EOF > docs/a.md\nsee .open-maestro/milestones.yaml\nEOF"}),
    ],
)
async def test_guard_allows_reads_and_lookalike_paths(
    tool: str, tool_input: dict[str, Any]
) -> None:
    assert await evaluate(tool, tool_input, None, PermissionPolicy())


async def test_guard_allows_the_awaiting_input_marker_and_denies_the_plan() -> None:
    """MAE-234 round 3: the kickoff handoff writes the marker with Write; the
    plan stays refused, in yolo mode too."""
    for mode in ("allow", "yolo"):
        policy = PermissionPolicy(mode=mode)
        marker = {"file_path": "/p/.open-maestro/awaiting-input.yaml"}
        plan = {"file_path": "/p/.open-maestro/milestones.yaml"}
        assert await evaluate("Write", marker, None, policy)
        assert not await evaluate("Write", plan, None, policy)


@pytest.mark.parametrize(
    ("command", "denied"),
    [
        ("git commit -m x", True),
        ("git add a && git commit -m y", True),
        ("git push origin main", True),
        ("git reset --hard HEAD~1", True),
        ("git checkout -- src/a.py", True),
        ("git checkout main", False),
        ("git status", False),
        ("git log --grep commit", False),
        ("echo git commitment", False),
        ("git -C . commit -m x", True),
        ("/usr/bin/git push", True),
        ("command git push", True),
        ("git rebase main", True),
        ("gh pr create --fill", True),
        ('grep -r "git push" docs/', False),
        ("cat <<EOF > notes.md\nrun git push\nEOF", False),
    ],
)
async def test_guard_denies_git_writes_unless_the_agent_allows_them(
    command: str, denied: bool
) -> None:
    engineer = AgentDefinition(id="e", name="e", role="engineer")
    vcs = AgentDefinition(id="v", name="v", role="ops", allow_git_write=True)
    tool_input = {"command": command}
    assert await evaluate("Bash", tool_input, engineer, PermissionPolicy()) is not denied
    assert await evaluate("Bash", tool_input, vcs, PermissionPolicy())


# -- MAE-234 (c): writers are told -------------------------------------------------------


def test_state_dir_notice_is_added_once() -> None:
    once = with_state_dir_notice("You write code.")
    assert once.endswith(STATE_DIR_NOTICE)
    assert with_state_dir_notice(once) == once


def test_state_dir_notice_leaves_an_empty_prompt_empty() -> None:
    """claude-cli would otherwise replace Claude Code's default system prompt."""
    assert with_state_dir_notice(None) == ""
    assert with_state_dir_notice("") == ""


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


@pytest.mark.parametrize(("agent_id", "told"), [("engineer", True), ("research", False)])
async def test_pm_tells_writer_steps_only(agent_id: str, told: bool) -> None:
    runtime = _Probe()
    agent = AgentDefinition.from_markdown(BUNDLED_AGENTS / f"{agent_id}.md")
    pm = ProjectManager(runtime=runtime, registry=AgentRegistry({agent_id: agent}))
    await pm.handle("do the work", agent_id=agent_id, permission_mode="allow")
    config = runtime.configs[-1]
    assert config is not None
    assert (STATE_DIR_NOTICE in (config.system_prompt or "")) is told


async def test_chain_tells_writer_steps_only(monkeypatch: pytest.MonkeyPatch) -> None:
    probe = _Probe()
    executor = ChainExecutor(registry=AgentRegistry({}))
    monkeypatch.setattr(executor, "_make_runtime", lambda name: probe)
    selection = _Selection("claude-cli", "claude-haiku")
    for agent_id in ("engineer", "research"):
        agent = AgentDefinition.from_markdown(BUNDLED_AGENTS / f"{agent_id}.md")
        await executor._run_agent(
            agent, "x", idx=1, profile=TaskProfile(), permission_mode="allow", selection=selection
        )
    told = [STATE_DIR_NOTICE in (c.system_prompt or "") for c in probe.configs if c]
    assert told == [True, False]
