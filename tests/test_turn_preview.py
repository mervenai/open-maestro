"""Launch sheet = Run detail for every playbook prompt (e2.1 X-2, MAE-199, MAE-201).

Why: the 2026-12-03 rehearsal's sheet said "one agent" and Run detail then
showed research -> data-engineer. The preview is only worth showing if it is
what runs, so this pins it for every software-consulting playbook prompt.

What: a console over the bundled agents and the bundled playbook, with a stub
runtime: for each prompt, ``POST /api/runs/preview`` (chain off, as on the
sheet for a read-only prompt), then ``POST /api/runs`` with the same body; the
preview's mode and agents equal the record's ``steps[].agent`` (or its one
``agent``). Plus the pure function on the bundled registry: design-001 is the
QA observable (research -> data-engineer), and chain off runs one step (MAE-201
AC2). X-2 is claimed for playbook prompts only; Ask previews are "expected".

Test: ``pytest tests/test_turn_preview.py``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from open_maestro.agents.loader import AgentLoader
from open_maestro.agents.registry import AgentRegistry
from open_maestro.milestones.playbook import load_playbook
from open_maestro.orchestrator.preview import (
    DIRECT_ACTION_REASON,
    PreviewPins,
    preview_turn,
)
from open_maestro.runtime.base import AgentConfig, AgentResult, AgentRuntime

pytest.importorskip("fastapi")
pytest.importorskip("sse_starlette")
# The console exactly as ``--ui --demo`` builds it (fixtures).
from test_demo_mode import _run, demo_console, fast  # noqa: E402,F401

BUNDLED_AGENTS = Path(__file__).resolve().parents[1] / "agents"
STUB = "stub"


def _registry() -> AgentRegistry:
    """Why/What: the bundled agents in id order: score ties break by registry
    order, which otherwise follows the filesystem (see the characterization
    test). Test: helper."""
    loaded = AgentLoader.load_tiered_dirs(None, None, BUNDLED_AGENTS)
    return AgentRegistry({a.id: a for a in sorted(loaded.list(), key=lambda a: a.id)})


def _prompts(root: Path) -> list[Any]:
    playbook = load_playbook(root)
    return [t for deck in playbook.decks.values() for t in deck.prompts]


class StubRuntime(AgentRuntime):
    """Why/What: answers every call at once with a fixed result and no files.
    Test: run() -> "ok"."""

    @property
    def runtime_name(self) -> str:
        return STUB

    def is_available(self) -> bool:
        return True

    async def run(self, prompt: str, config: AgentConfig | None = None) -> AgentResult:
        return AgentResult(text="ok", session_id="stub-session", cost_usd=0.001)

    async def run_with_hooks(
        self,
        prompt: str,
        tool_guard: Any = None,
        blocked_tools: set[str] | None = None,
        config: AgentConfig | None = None,
    ) -> AgentResult:
        return await self.run(prompt, config)

    async def resume(
        self, session_id: str, prompt: str, config: AgentConfig | None = None
    ) -> AgentResult:
        return await self.run(prompt, config)


def test_design_001_previews_the_research_to_data_engineer_handoff(tmp_path: Path) -> None:
    """MAE-199 AC1: the QA observable on the bundled agents."""
    (template,) = [t for t in _prompts(tmp_path) if t.id == "design-001"]
    text = template.render({"date": "2026-12-06", "epic_id": "e1", "epic_name": "Claims"})
    preview = preview_turn(
        text, template.agent_hint, True, False, _registry(), PreviewPins(runtime="claude-cli")
    )
    assert preview.mode == "handoff"
    assert [(s.agent, s.role, s.runtime) for s in preview.steps] == [
        ("research", "research", "claude-cli"),
        ("data-engineer", "writer", "claude-cli"),
    ]
    assert not preview.expected


def test_chain_off_is_one_agent_on_the_confirmed_runtime() -> None:
    """MAE-201 AC2: a non-hand-off prompt with chain off is one step, pinned."""
    preview = preview_turn(
        "Summarise the release notes.",
        "documentation",
        False,
        False,
        _registry(),
        PreviewPins(runtime="claude-cli", model="claude-haiku"),
    )
    assert preview.mode == "single"
    assert [(s.agent, s.role, s.runtime, s.model) for s in preview.steps] == [
        ("documentation", "single", "claude-cli", "claude-haiku")
    ]


def test_direct_action_forces_chain_off() -> None:
    preview = preview_turn(
        "Post these comments to Linear via mcp__linear__save_comment",
        "engineer",
        False,
        True,
        _registry(),
        PreviewPins(),
    )
    assert (preview.chain, preview.chain_forced_off) == (False, True)
    assert preview.chain_forced_reason == DIRECT_ACTION_REASON


def test_chain_none_follows_the_repl_default() -> None:
    on = preview_turn("Build it.", "engineer", False, None, _registry(), PreviewPins())
    off = preview_turn("Build it.", "engineer", True, None, _registry(), PreviewPins())
    assert (on.mode, on.steps[0].role) == ("chain", "planned")
    assert off.mode == "single"


@pytest.fixture
async def stub_console(tmp_path: Path) -> Any:
    pytest.importorskip("fastapi")
    pytest.importorskip("sse_starlette")
    from ui_console_support import console_client

    from open_maestro.session.store import SessionStore
    from open_maestro.turns.models import TurnSettings
    from open_maestro.ui.bootstrap import ConsoleContext
    from open_maestro.ui.init import initialize_project

    initialize_project(tmp_path)
    ctx = ConsoleContext(
        project_root=tmp_path,
        settings=TurnSettings(no_llm_route=True, no_memory=True),
        registry=_registry(),
        session_store=SessionStore(base_dirs=[tmp_path / ".open-maestro" / "sessions"]),
        default_runtime=STUB,
    )
    async with console_client(tmp_path, ctx) as (client, app):
        app.state.runs.runtime_factory = lambda name, config=None: StubRuntime()
        yield client, app


async def test_every_playbook_preview_equals_the_executed_run(
    tmp_path: Path, stub_console: Any
) -> None:
    """X-2: for every software-consulting prompt, mode + agents previewed =
    the agents the run records."""
    client, app = stub_console
    mismatches = []
    templates = _prompts(tmp_path)
    assert len(templates) >= 30
    for template in templates:
        answers = {i["name"]: "the claims service" for i in template.inputs or []}
        body = {"prompt_id": template.id, "input_answers": answers, "chain": False}
        resp = await client.post("/api/runs/preview", json=body)
        assert resp.status_code == 200, (template.id, resp.text)
        preview = resp.json()
        launched = await client.post("/api/runs", json=body)
        assert launched.status_code == 202, (template.id, launched.text)
        await app.state.runs.wait_idle(timeout=15)
        record = (await client.get(f"/api/runs/{launched.json()['run_id']}")).json()
        ran = [s["agent"] for s in record["steps"]] or [record["agent"]]
        shown = [s["agent"] for s in preview["steps"]]
        mode = "handoff" if len(ran) == 2 else "single"
        if (preview["mode"], shown) != (mode, ran) or record["status"] != "completed":
            mismatches.append((template.id, preview["mode"], shown, ran, record["status"]))
    assert mismatches == [], "\n".join(map(str, mismatches))


async def test_demo_sheet_previews_what_design_001_runs(demo_console: Any) -> None:  # noqa: F811
    """S1 QA observable on the console ``--ui --demo`` builds: design-001
    previews research -> data-engineer and the launch records exactly that."""
    client, app, _root = demo_console
    preview = (await client.post("/api/runs/preview", json={"prompt_id": "design-001"})).json()
    assert preview["mode"] == "handoff"
    assert [s["agent"] for s in preview["steps"]] == ["research", "data-engineer"]
    assert preview["chain_forced_off"] is True  # the demo script does not chain
    record = await _run(client, app, {"prompt_id": "design-001"})
    assert [s["agent"] for s in record["steps"]] == ["research", "data-engineer"]
