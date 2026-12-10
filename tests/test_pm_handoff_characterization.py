"""Characterization of the PM's read-only -> writer hand-off rules (e2.1 S1).

Why: S1 moves the hand-off rules (``_handoff_wanted``, the decision at the
single-agent branch of ``ProjectManager._execute_once`` and
``ProjectManager._select_writer_agent``) into ``orchestrator/preview.py`` so the
Launch sheet can predict them for free (MAE-199, MAE-201). The move must not
change behaviour: this file was written against ``main`` at 487cd84, before the
move, and must pass unchanged after it.

What: pins, for the bundled agents and every software-consulting playbook prompt
(rendered with a fixed date and epic), which agents are read-only, whether the
hand-off is wanted, and which writer is chosen; plus the decision as seen
through ``ProjectManager.handle`` on a stub runtime (one call or two). The
writers were computed with the 487cd84 source of ``pm.py`` on the bundled
agents in id order. Edited once after the move (58aa690): 487cd84 broke score
ties by registry order, which follows the filesystem, so CI picked six other
writers; the expectation is the id-order pick, and since the e2.1 S1 critique
pass the code itself breaks ties by id (``registry.select`` and
``select_writer_agent``), so the table holds for any load order
(:func:`test_writer_pick_ignores_registry_order`).

Test: ``pytest tests/test_pm_handoff_characterization.py``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from open_maestro.agents.definition import AgentDefinition
from open_maestro.agents.loader import AgentLoader
from open_maestro.agents.registry import AgentRegistry
from open_maestro.events.bus import EventBus
from open_maestro.milestones.playbook import (
    PromptTemplate,
    _resolve_artifact_target,
    load_playbook,
)
from open_maestro.orchestrator.pm import ProjectManager, _agent_is_read_only, _handoff_wanted
from open_maestro.runtime.base import AgentConfig, AgentResult, AgentRuntime
from open_maestro.session.store import SessionStore

BUNDLED_AGENTS = Path(__file__).resolve().parents[1] / "agents"
#: Fixed render context, so the pinned writer choice does not move with the clock.
FIXED_CONTEXT = {"date": "2026-12-06", "epic_id": "e1", "epic_name": "Default Track"}

#: Bundled agents that ``_agent_is_read_only`` reports read-only at 487cd84.
READ_ONLY_AGENTS = {
    "api-qa",
    "code-analyzer",
    "code-critic",
    "qa",
    "real-user",
    "research",
    "web-qa",
}

#: prompt id -> (agent_hint, hint is read-only, hand-off wanted (pinned), writer or None)
PLAYBOOK_HANDOFFS: dict[str, tuple[str, bool, bool, str | None]] = {
    "intake-001": ("research", True, True, "data-engineer"),
    "intake-002": ("research", True, True, "javascript-engineer"),
    "intake-003": ("research", True, True, "documentation"),
    "intake-004": ("product-owner", False, True, None),
    "plan-001": ("research", True, True, "data-engineer"),
    "plan-002": ("research", True, True, "data-engineer"),
    "design-001": ("research", True, True, "data-engineer"),
    "design-002": ("documentation", False, True, None),
    # MAE-318: prototype-frame / common-component wording makes design-003 a
    # UI-spec write (web-ui-engineer) rather than a generic JS one.
    "design-003": ("research", True, True, "web-ui-engineer"),
    "design-004": ("documentation", False, True, None),
    "design-005": ("research", True, True, "data-engineer"),
    "design-006": ("research", True, True, "data-engineer"),
    # MAE-317 (2026-12-11): build-001 was a 29-29 keyword tie between data-engineer
    # and java-engineer (broken by id); its verification-ledger block adds a keyword
    # java-engineer matches. qa-002's E2E/m3-ui-checklist block makes it a JS task
    # (javascript-engineer) instead of data-scientist.
    "build-001": ("research", True, True, "java-engineer"),
    "build-002": ("documentation", False, True, None),
    "build-003": ("engineer", False, True, None),
    "build-004": ("local-ops", False, True, None),
    "build-005": ("research", True, True, "data-engineer"),
    "impl-000": ("engineer", False, True, None),
    "impl-001": ("engineer", False, True, None),
    "impl-002": ("web-ui-engineer", False, True, None),
    "impl-003": ("engineer", False, True, None),
    "impl-004": ("engineer", False, True, None),
    "impl-005": ("security", False, True, None),
    "impl-006": ("web-ui-engineer", False, True, None),
    "qa-001": ("qa", True, True, "java-engineer"),
    "qa-002": ("qa", True, True, "javascript-engineer"),
    "qa-003": ("qa", True, True, "ops"),
    "qa-004": ("qa", True, True, "javascript-engineer"),
    "demo-001": ("documentation", False, True, None),
    "qa-000": ("qa", True, True, "data-engineer"),
    # MAE-320: the smoke/conformance readiness block shifts demo-002's
    # keyword handoff from gcp-ops to golang-engineer.
    "demo-002": ("qa", True, True, "golang-engineer"),
    "demo-003": ("documentation", False, True, None),
    "retro-001": ("documentation", False, True, None),
    "retro-002": ("documentation", False, True, None),
    "retro-003": ("documentation", False, True, None),
}


def _bundled_registry(*, reverse: bool = False) -> AgentRegistry:
    """Why: the loader adds agents in filesystem order (APFS and ext4
    differ); the picks must not depend on it (MAE-171 class).
    What: the bundled agents in the loader's order, or in reverse id order.
    Test: the playbook table below."""
    loaded = AgentLoader.load_tiered_dirs(None, None, BUNDLED_AGENTS)
    agents = sorted(loaded.list(), key=lambda a: a.id, reverse=True) if reverse else loaded.list()
    return AgentRegistry({a.id: a for a in agents})


def _rendered(template: PromptTemplate) -> str:
    return template.render(_resolve_artifact_target(template, dict(FIXED_CONTEXT)))


def _playbook_templates(root: Path) -> dict[str, PromptTemplate]:
    playbook = load_playbook(root)
    return {t.id: t for deck in playbook.decks.values() for t in deck.prompts}


def _pm(registry: AgentRegistry, runtime: AgentRuntime, tmp_path: Path) -> ProjectManager:
    return ProjectManager(
        runtime=runtime,
        registry=registry,
        session_store=SessionStore(base_dirs=[tmp_path / "sessions"]),
        event_bus=EventBus(),
        critic_gate=False,
    )


class CountingRuntime(AgentRuntime):
    """Why/What: a stub runtime that counts its calls.
    Test: two calls -> ``calls == 2``."""

    def __init__(self) -> None:
        self.calls = 0

    @property
    def runtime_name(self) -> str:
        return "fake"

    async def run(self, prompt: str, config: AgentConfig | None = None) -> AgentResult:
        self.calls += 1
        return AgentResult(text="ok", session_id="s", cost_usd=0.01)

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


def test_bundled_read_only_agents_are_pinned() -> None:
    registry = _bundled_registry()
    read_only = {a.id for a in registry.list() if _agent_is_read_only(a)}
    assert read_only == READ_ONLY_AGENTS


def test_every_playbook_prompt_is_pinned(tmp_path: Path) -> None:
    assert set(_playbook_templates(tmp_path)) == set(PLAYBOOK_HANDOFFS)


@pytest.mark.parametrize("prompt_id", sorted(PLAYBOOK_HANDOFFS))
def test_playbook_handoff_rules(prompt_id: str, tmp_path: Path) -> None:
    hint, read_only, wanted, writer = PLAYBOOK_HANDOFFS[prompt_id]
    template = _playbook_templates(tmp_path)[prompt_id]
    registry = _bundled_registry()
    text = _rendered(template)
    assert template.agent_hint == hint
    assert _agent_is_read_only(registry.get(hint)) is read_only
    assert _handoff_wanted(text, agent_pinned=True) is wanted
    pm = _pm(registry, CountingRuntime(), tmp_path)
    chosen = pm._select_writer_agent(text) if read_only and wanted else None
    assert (chosen.id if chosen else None) == writer


def test_writer_pick_ignores_registry_order(tmp_path: Path) -> None:
    """Score ties break by agent id in the code, not by load order: every
    playbook prompt gets the same first pick and writer from a registry in
    reverse id order as from the loader's order."""
    texts = [_rendered(t) for t in _playbook_templates(tmp_path).values()]

    def picks(registry: AgentRegistry) -> list[tuple[str, str | None]]:
        pm = _pm(registry, CountingRuntime(), tmp_path)
        return [
            (registry.select(text)[0].id, getattr(pm._select_writer_agent(text), "id", None))
            for text in texts
        ]

    assert picks(_bundled_registry(reverse=True)) == picks(_bundled_registry())


@pytest.mark.parametrize(
    ("prompt", "pinned", "wanted"),
    [
        ("Write the output to docs/plan.md.", False, True),
        ("Write the output to docs/plan.md.", True, True),
        ("Generate release notes for v4.0.2", True, True),
        ("Generate release notes for v4.0.2", False, False),
        ("what is the title of docs/x.md?", True, False),
        ("Conversation so far:\nUser: generate notes\n\nCurrent task: who owns it?", True, False),
        ("summarise README.md", False, False),
    ],
)
def test_handoff_wanted_table(prompt: str, pinned: bool, wanted: bool) -> None:
    assert _handoff_wanted(prompt, agent_pinned=pinned) is wanted


def test_writer_fallbacks(tmp_path: Path) -> None:
    """No task text: the first engineer-role agent; no engineer: the first
    mutating agent; nothing mutating: None."""
    writer = AgentDefinition(id="docs", name="Docs", role="documentation", tools=["Write"])
    engineer = AgentDefinition(id="eng", name="Eng", role="engineer", tools=["Edit"])
    reader = AgentDefinition(id="research", name="R", role="research", tools=["Read"])
    both = AgentRegistry({"docs": writer, "eng": engineer, "research": reader})
    assert _pm(both, CountingRuntime(), tmp_path)._select_writer_agent().id == "eng"
    docs_only = AgentRegistry({"docs": writer, "research": reader})
    assert _pm(docs_only, CountingRuntime(), tmp_path)._select_writer_agent().id == "docs"
    readers = AgentRegistry({"research": reader})
    assert _pm(readers, CountingRuntime(), tmp_path)._select_writer_agent() is None


@pytest.mark.parametrize(
    ("prompt", "agent_id", "dry_run", "calls", "handoff_from"),
    [
        ("Verify the plan. Write the output to docs/plan.md.", "research", False, 2, "research"),
        ("what is the title of docs/x.md?", "research", False, 1, None),
        ("Write the output to docs/plan.md.", "javascript-engineer", False, 1, None),
        ("Write the output to docs/plan.md.", "research", True, 0, None),
    ],
)
async def test_handle_decision(
    prompt: str,
    agent_id: str,
    dry_run: bool,
    calls: int,
    handoff_from: str | None,
    tmp_path: Path,
) -> None:
    """The decision at the single-agent branch: read-only selected agent AND
    hand-off wanted AND not a dry run -> two calls (analysis, writer)."""
    reader = AgentDefinition(
        id="research", name="Research", role="research", tools=["Read"], blocked_tools=["Write"]
    )
    writer = AgentDefinition(
        id="javascript-engineer", name="JS", role="engineer", tools=["Read", "Edit", "Write"]
    )
    registry = AgentRegistry({"research": reader, "javascript-engineer": writer})
    runtime = CountingRuntime()
    result = await _pm(registry, runtime, tmp_path).handle(
        prompt, agent_id=agent_id, use_memory=False, dry_run=dry_run
    )
    assert runtime.calls == calls
    assert result.metadata.get("handoff_from") == handoff_from
