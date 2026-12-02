"""Chain planner: tool-less call, recorded fallback, language-aware engineer
(MAE-233 / D-24, MAE-208 / D-9).

qa-003 round 4: the planner loaded the operator's ``~/.claude``, answered with a
tool call, hit ``--max-turns 1`` and returned ``is_error``; ``chain.py`` fell
back silently to research -> engineer -> critic, whose engineer slot took the
registry's first engineer (``visual-basic-engineer``) for a Python project.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest

from open_maestro.agents.definition import AgentDefinition
from open_maestro.agents.registry import AgentRegistry
from open_maestro.orchestrator.chain import ChainPlanner
from open_maestro.runtime.base import AgentConfig, AgentResult, AgentRuntime
from open_maestro.runtime.claude_cli import ClaudeCLIRuntime
from open_maestro.runtime.openai_sdk import OpenAISDKRuntime


class RecordingRuntime(AgentRuntime):
    """Why/What: returns a canned planner reply and keeps the config it got.
    Test: used by every planner test here."""

    def __init__(self, text: str = "{}", *, is_error: bool = False, raises: bool = False):
        self.text, self.is_error, self.raises = text, is_error, raises
        self.configs: list[AgentConfig | None] = []

    @property
    def runtime_name(self) -> str:
        return "fake"

    async def run(self, prompt: str, config: AgentConfig | None = None) -> AgentResult:
        self.configs.append(config)
        if self.raises:
            raise RuntimeError("claude exited 1")
        return AgentResult(text=self.text, is_error=self.is_error)

    async def run_with_hooks(self, prompt, tool_guard=None, blocked_tools=None, config=None):
        return await self.run(prompt, config)

    async def resume(self, session_id: str, prompt: str, config=None) -> AgentResult:
        return await self.run(prompt, config)


def _agent(agent_id: str, role: str, **kw: Any) -> AgentDefinition:
    return AgentDefinition(
        id=agent_id, name=agent_id.replace("-", " ").title(), role=role, instructions="x", **kw
    )


@pytest.fixture
def registry() -> AgentRegistry:
    """Registry order as in the UAT: visual-basic-engineer is the first engineer."""
    writer = {"tools": ["Write", "Edit", "Bash"]}
    return AgentRegistry(
        {
            a.id: a
            for a in [
                _agent("research", "research"),
                _agent("visual-basic-engineer", "engineer", **writer),
                _agent("php-engineer", "engineer", **writer),
                _agent("python-engineer", "engineer", **writer),
                _agent("engineer", "engineer", **writer),
                _agent("code-critic", "qa"),
            ]
        }
    )


def _project(tmp_path: Path, *files: str) -> Path:
    for name in files:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x\n", encoding="utf-8")
    return tmp_path


# -- the planner call is tool-less ------------------------------------------------


async def test_planner_call_has_no_tools_and_asks_for_json_only(registry, tmp_path) -> None:
    runtime = RecordingRuntime('{"steps": [{"agent_id": "research", "purpose": "p"}]}')
    planner = ChainPlanner(runtime=runtime, registry=registry, project_root=tmp_path)
    await planner.plan("analyze the intake brief")
    config = runtime.configs[0]
    assert config is not None and config.no_tools is True
    assert config.max_turns == 1
    assert "JSON plan only" in config.system_prompt
    assert "no tools" in config.system_prompt.lower()


def test_claude_cli_planner_argv_has_no_tools_and_no_operator_config() -> None:
    config = AgentConfig(
        system_prompt="plan", max_turns=1, no_tools=True, permission_mode="read-only"
    )
    args = ClaudeCLIRuntime()._build_args("task", config=config, stream_json=False)
    assert args[args.index("--tools") + 1] == ""
    assert "--strict-mcp-config" in args
    assert "--setting-sources=" in args
    assert "--disable-slash-commands" in args
    assert "--mcp-config" not in args
    assert args[args.index("--max-turns") + 1] == "1"


def test_claude_cli_normal_step_keeps_its_tools() -> None:
    args = ClaudeCLIRuntime()._build_args(
        "task", config=AgentConfig(allowed_tools=["Read"]), stream_json=False
    )
    assert "--tools" not in args
    # MAE-241: a normal step drops the operator's settings too, but keeps the
    # project's CLAUDE.md through --add-dir (the planner gets neither).
    assert "--setting-sources=" in args
    assert any(a.startswith("--add-dir=") for a in args)


def test_openai_sdk_planner_gets_no_tool_schemas() -> None:
    runtime = OpenAISDKRuntime(api_key="x", base_url="http://127.0.0.1:1/v1")
    schemas, mapping = runtime._select_tools(AgentConfig(no_tools=True))
    assert schemas == [] and mapping == {}


def test_claude_sdk_planner_options_have_no_tools() -> None:
    pytest.importorskip("claude_agent_sdk")
    from open_maestro.runtime.claude_sdk import ClaudeSDKRuntime

    options = ClaudeSDKRuntime()._build_options("t", AgentConfig(no_tools=True))
    assert options.tools == []
    assert options.strict_mcp_config is True
    assert options.setting_sources == []


# -- a failed planner is recorded, not silent -------------------------------------


@pytest.mark.parametrize(
    ("runtime", "reason"),
    [
        (RecordingRuntime("Error: max turns reached", is_error=True), "returned an error"),
        (RecordingRuntime("I'll use ToolSearch first."), "not a JSON plan"),
        (RecordingRuntime(raises=True), "claude exited 1"),
        (RecordingRuntime('{"steps": [{"agent_id": "ghost"}]}'), "no known agent"),
    ],
)
async def test_failed_planner_emits_a_notice_and_uses_the_default_sequence(
    registry, tmp_path, runtime: RecordingRuntime, reason: str
) -> None:
    bus = AsyncMock()
    planner = ChainPlanner(runtime=runtime, registry=registry, event_bus=bus, project_root=tmp_path)
    plan = await planner.plan("implement the parser")
    assert [s.agent_id for s in plan.steps][0] == "research"
    notices = [c.args[1] for c in bus.emit.await_args_list if c.args[0] == "notice"]
    assert len(notices) == 1
    assert notices[0]["level"] == "warning"
    message = notices[0]["message"]
    assert message.startswith("chain planner failed: ")
    assert reason in message
    assert "; using default sequence (its engineer matches the language with the most" in message


async def test_successful_planner_emits_no_notice(registry, tmp_path) -> None:
    bus = AsyncMock()
    runtime = RecordingRuntime('{"steps": [{"agent_id": "research", "purpose": "p"}]}')
    planner = ChainPlanner(runtime=runtime, registry=registry, event_bus=bus, project_root=tmp_path)
    await planner.plan("implement the parser")
    assert not [c for c in bus.emit.await_args_list if c.args[0] == "notice"]


async def test_project_manager_routes_the_fallback_notice_to_its_bus(registry) -> None:
    """Why/What: the run record collects ``notice`` events from the PM's bus, so
    the PM must hand its bus to the planner. Test: a chain dry run whose planner
    replies with prose emits the notice there."""
    from open_maestro.events.bus import EventBus
    from open_maestro.orchestrator.pm import ProjectManager

    bus = EventBus()
    seen: list[dict[str, Any]] = []

    def handler(_event: str, payload: dict[str, Any]) -> None:
        seen.append(payload)

    bus.on("notice", handler)
    try:
        pm = ProjectManager(
            runtime=RecordingRuntime("Let me check the tools."), registry=registry, event_bus=bus
        )
        result = await pm.handle(
            "implement a parser", agent_id="engineer", chain=True, dry_run=True
        )
    finally:
        bus.off("notice", handler)
    assert result.metadata.get("chain") is True
    assert [p["message"] for p in seen] == [
        "chain planner failed: the reply was not a JSON plan; using default sequence "
        "(its engineer matches the language with the most source files, "
        "unless the task names a language)"
    ]


# -- the fallback engineer fits the project (MAE-208) -----------------------------


async def test_fallback_engineer_for_a_python_project_is_python_engineer(
    registry, tmp_path
) -> None:
    root = _project(tmp_path, "src/app/main.py", "src/app/util.py", "tests/test_main.py")
    planner = ChainPlanner(
        runtime=RecordingRuntime(is_error=True), registry=registry, project_root=root
    )
    plan = await planner.plan("implement the claims export")
    assert [s.agent_id for s in plan.steps] == ["research", "python-engineer", "code-critic"]


async def test_fallback_engineer_without_source_is_the_generic_engineer(registry, tmp_path) -> None:
    root = _project(tmp_path, "docs/brief.md", "README.md")
    planner = ChainPlanner(
        runtime=RecordingRuntime(is_error=True), registry=registry, project_root=root
    )
    plan = await planner.plan("write the intake synthesis to docs/intake/synthesis.md")
    assert "visual-basic-engineer" not in [s.agent_id for s in plan.steps]
    assert "engineer" in [s.agent_id for s in plan.steps]


async def test_visual_basic_engineer_only_for_a_project_with_vb_files(registry, tmp_path) -> None:
    root = _project(tmp_path, "Module1.vb", "Form1.vb")
    planner = ChainPlanner(
        runtime=RecordingRuntime(is_error=True), registry=registry, project_root=root
    )
    plan = await planner.plan("fix the rounding bug")
    assert plan.steps[1].agent_id == "visual-basic-engineer"


async def test_language_named_in_the_task_is_eligible(registry, tmp_path) -> None:
    root = _project(tmp_path, "app.py")
    planner = ChainPlanner(
        runtime=RecordingRuntime(is_error=True), registry=registry, project_root=root
    )
    plan = await planner.plan("implement the PHP webhook endpoint")
    assert plan.steps[1].agent_id == "php-engineer"


# -- review follow-ups: assets, .cls, fallback without "engineer" ------------------


def _registry(*agents: AgentDefinition) -> AgentRegistry:
    return AgentRegistry({a.id: a for a in agents})


async def test_apex_cls_project_is_not_visual_basic(registry, tmp_path) -> None:
    """Why/What: Salesforce Apex uses ``.cls``; it must not elect the VB engineer."""
    root = _project(tmp_path, *(f"force-app/classes/C{i}.cls" for i in range(5)))
    planner = ChainPlanner(
        runtime=RecordingRuntime(is_error=True), registry=registry, project_root=root
    )
    plan = await planner.plan("fix the rounding bug")
    assert plan.steps[1].agent_id == "engineer"


async def test_python_backend_with_static_js_gets_python_engineer(tmp_path) -> None:
    """Why/What: 30 served ``static/`` scripts (and minified bundles, ``.d.ts``)
    must not outvote three Python modules."""
    writer = {"tools": ["Write", "Edit", "Bash"]}
    reg = _registry(
        _agent("research", "research"),
        _agent("javascript-engineer", "engineer", **writer),
        _agent("python-engineer", "engineer", **writer),
        _agent("code-critic", "qa"),
    )
    root = _project(
        tmp_path,
        "app/main.py",
        "app/models.py",
        "app/views.py",
        *(f"app/static/js/lib{i}.js" for i in range(30)),
        *(f"web/vendor{i}.min.js" for i in range(10)),
        *(f"types/t{i}.d.ts" for i in range(10)),
        "public/sw.js",
    )
    planner = ChainPlanner(runtime=RecordingRuntime(is_error=True), registry=reg, project_root=root)
    plan = await planner.plan("implement the claims export")
    assert plan.steps[1].agent_id == "python-engineer"


async def test_ts_monorepo_backend_task_stays_typescript_unless_python_is_named(tmp_path) -> None:
    """Why/What: the count-based rule: the most-files language wins unless the
    task names one ("backend api" names none)."""
    writer = {"tools": ["Write", "Edit", "Bash"]}
    reg = _registry(
        _agent("research", "research"),
        _agent("python-engineer", "engineer", **writer),
        _agent("typescript-engineer", "engineer", **writer),
        _agent("code-critic", "qa"),
    )
    root = _project(
        tmp_path,
        *(f"packages/web/src/c{i}.tsx" for i in range(8)),
        *(f"packages/api/src/r{i}.ts" for i in range(8)),
        "scripts/seed.py",
    )
    planner = ChainPlanner(runtime=RecordingRuntime(is_error=True), registry=reg, project_root=root)
    assert (await planner.plan("fix the backend api")).steps[1].agent_id == "typescript-engineer"
    named = await planner.plan("fix the Python backend api")
    assert named.steps[1].agent_id == "python-engineer"


def test_rust_src_bin_is_counted_but_top_level_bin_is_not(tmp_path) -> None:
    from open_maestro.orchestrator.engineer_pick import project_languages

    root = _project(
        tmp_path, "src/bin/cli.rs", "src/bin/tool.rs", *(f"bin/gen{i}.py" for i in range(5))
    )
    assert project_languages(root) == ["rust"]


async def test_without_generic_engineer_the_fallback_is_an_engineer_named_agent(tmp_path) -> None:
    """Why/What: no ``engineer`` id -> the first language-less ``*engineer*``
    agent, never imagemagick or data-scientist (role engineer, wrong job)."""
    writer = {"tools": ["Write", "Edit", "Bash"]}
    reg = _registry(
        _agent("research", "research"),
        _agent("imagemagick", "engineer", **writer),
        _agent("data-scientist", "engineer", **writer),
        _agent("refactoring-engineer", "engineer", **writer),
        _agent("code-critic", "qa"),
    )
    root = _project(tmp_path, "README.md")
    planner = ChainPlanner(runtime=RecordingRuntime(is_error=True), registry=reg, project_root=root)
    plan = await planner.plan("implement the parser")
    assert plan.steps[1].agent_id == "refactoring-engineer"


async def test_reused_planner_does_not_report_a_stale_failure(registry, tmp_path) -> None:
    bus = AsyncMock()
    planner = ChainPlanner(
        runtime=RecordingRuntime("not json"),
        registry=registry,
        event_bus=bus,
        project_root=tmp_path,
    )
    await planner.plan("implement the parser")
    assert planner.failure is not None
    planner.runtime = RecordingRuntime('{"steps": [{"agent_id": "research", "purpose": "p"}]}')
    await planner.plan("implement the parser")
    assert planner.failure is None
