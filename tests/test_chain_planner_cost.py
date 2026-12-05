"""Chain planner cost (MAE-221, e2.1 S6a): sealed call, shortlist, prompt size.

MAE-233/241 made the planner call sealed (no tools, one turn, own system
prompt, no operator settings). What stayed was prompt size: it listed every
registry agent (47 shipped agents, 11.7 KB for plan-001, 13.3 KB for
design-001 before S6a). The planner now lists the top 12 of
``AgentRegistry.select(task)`` plus the agents the fallback template can name.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from open_maestro.agents.registry import AgentRegistry
from open_maestro.orchestrator.chain import PLANNER_SHORTLIST_SIZE, ChainPlanner
from open_maestro.runtime.base import AgentConfig, AgentResult, AgentRuntime
from open_maestro.runtime.claude_cli import ClaudeCLIRuntime

REPO = Path(__file__).resolve().parent.parent
PLAYBOOK = REPO / "src/open_maestro/milestones/playbooks/software-consulting.yaml"
#: Bytes of the planner prompt before S6a, whole registry (measured at 487cd84).
BEFORE = {"plan-001": 11752, "design-001": 13313}
#: Bound after S6a: measured 5.8 KB / 7.8 KB; fails well before the old size.
MAX_PROMPT_BYTES = 9000
#: Agents the 2026-12-03 rehearsals' planners chose: plan-001 planned one
#: ``research`` step (its writer handoff took an engineer); design-001
#: planned ``research`` then ``data-engineer``.
REHEARSAL_AGENTS = {"plan-001": {"research"}, "design-001": {"research", "data-engineer"}}
TEMPLATE_ROLES = {"research", "qa", "documentation"}


class CapturingRuntime(AgentRuntime):
    """Why/What: keeps the planner's prompt and config; answers a one-step plan.
    Test: used by every test here."""

    def __init__(self) -> None:
        self.prompts: list[str] = []
        self.configs: list[AgentConfig | None] = []

    @property
    def runtime_name(self) -> str:
        return "fake"

    async def run(self, prompt: str, config: AgentConfig | None = None) -> AgentResult:
        self.prompts.append(prompt)
        self.configs.append(config)
        return AgentResult(text='{"steps": [{"agent_id": "research", "purpose": "p"}]}')

    async def run_with_hooks(self, prompt, tool_guard=None, blocked_tools=None, config=None):
        return await self.run(prompt, config)

    async def resume(self, session_id: str, prompt: str, config=None) -> AgentResult:
        return await self.run(prompt, config)


def _playbook_prompt(prompt_id: str) -> str:
    def walk(node: Any) -> str | None:
        if isinstance(node, dict):
            if node.get("id") == prompt_id and "prompt" in node:
                return str(node["prompt"])
            node = list(node.values())
        if isinstance(node, list):
            return next((hit for hit in map(walk, node) if hit), None)
        return None

    found = walk(yaml.safe_load(PLAYBOOK.read_text(encoding="utf-8")))
    assert found, prompt_id
    return found.replace("{epic_name}", "Claims Intake").replace("{date}", "2026-12-03")


@pytest.fixture(scope="module")
def registry() -> AgentRegistry:
    return AgentRegistry.from_directory(REPO / "agents")


async def _planned(registry: AgentRegistry, tmp_path: Path, prompt: str) -> CapturingRuntime:
    runtime = CapturingRuntime()
    planner = ChainPlanner(runtime=runtime, registry=registry, project_root=tmp_path)
    await planner._llm_plan(prompt)
    return runtime


async def test_planner_command_line_is_sealed(registry, tmp_path) -> None:
    runtime = await _planned(registry, tmp_path, _playbook_prompt("plan-001"))
    config = runtime.configs[0]
    assert config is not None
    args = ClaudeCLIRuntime()._build_args(runtime.prompts[0], config=config, stream_json=False)
    assert args[args.index("--tools") + 1] == ""
    assert args[args.index("--max-turns") + 1] == "1"
    assert "--system-prompt-file" in args
    assert "--setting-sources=" in args
    assert "--strict-mcp-config" in args and "--disable-slash-commands" in args
    assert not {"--mcp-config", "--resume"} & set(args)


@pytest.mark.parametrize("prompt_id", ["plan-001", "design-001"])
async def test_shortlist_is_bounded_and_keeps_the_rehearsal_agents(
    registry, tmp_path, prompt_id
) -> None:
    prompt = _playbook_prompt(prompt_id)
    planner = ChainPlanner(runtime=CapturingRuntime(), registry=registry, project_root=tmp_path)
    ids = {a.id for a in planner.shortlist(prompt)}
    top = {a.id for a in registry.select(prompt)[:PLANNER_SHORTLIST_SIZE]}
    template = {a.id for a in registry.list() if a.role in TEMPLATE_ROLES}
    assert top <= ids
    # Beyond the top 12: template-role agents and the one project engineer.
    assert len(ids - top - template) <= 1
    assert len(ids) < len(registry.list())
    assert REHEARSAL_AGENTS[prompt_id] <= ids


@pytest.mark.parametrize("prompt_id", ["plan-001", "design-001"])
async def test_planner_prompt_is_smaller_than_the_whole_registry(
    registry, tmp_path, prompt_id
) -> None:
    runtime = await _planned(registry, tmp_path, _playbook_prompt(prompt_id))
    size = len(runtime.prompts[0].encode("utf-8"))
    assert size <= MAX_PROMPT_BYTES < BEFORE[prompt_id]
    assert runtime.prompts[0].count("- id: ") < len(registry.list())
