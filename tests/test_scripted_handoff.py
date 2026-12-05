"""A hand-off on the scripted runtime replays one scripted turn, not two (MAE-199 AC2).

Why: the PM runs a pinned read-only agent first and hands the write to a writer
on the same runtime. An id-selected turn already repeated its result for the
second call; a turn picked by order (a legacy script, or the plain turns of a
chain-aware script) was consumed twice, so the writer replayed the *next* turn
(its files, its awaiting-input batch) and the demo showed the turn played twice.

What: the writer's call carries ``CallSite(ROLE_HANDOFF, writer)``; the scripted
runtime answers it with the turn this instance just replayed, with no side
effects and zero usage (the record sums both calls, MAE-225).

Test: ``pytest tests/test_scripted_handoff.py``.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml

from open_maestro.agents.definition import AgentDefinition
from open_maestro.agents.registry import AgentRegistry
from open_maestro.events.bus import EventBus
from open_maestro.orchestrator.pm import ProjectManager
from open_maestro.runtime.base import ROLE_HANDOFF, AgentConfig, CallSite
from open_maestro.runtime.scripted import FAST_ENV, ScriptedRuntime, reset_cursors
from open_maestro.session.store import SessionStore

WRITE_PROMPT = "Verify the plan. Write the output to docs/plan.md."


def _turn(name: str, cost: float) -> dict[str, Any]:
    return {
        "events": [{"type": "runtime.text", "payload": {"delta": f"{name} text"}}],
        "write_files": [{"path": f"docs/{name}.md", "content": f"# {name}\n"}],
        "result": {"text": name, "tokens_in": 10, "tokens_out": 5, "cost": cost},
    }


def _script(tmp_path: Path, *, supports_chain: bool = False) -> Path:
    body: dict[str, Any] = {"turns": [_turn("first", 0.01), _turn("second", 0.02)]}
    if supports_chain:
        body["supports_chain"] = True
    path = tmp_path / "script.yaml"
    path.write_text(yaml.safe_dump(body, sort_keys=False), encoding="utf-8")
    return path


@pytest.fixture(autouse=True)
def fast(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv(FAST_ENV, "1")
    reset_cursors()
    yield
    reset_cursors()


def _pm(runtime: ScriptedRuntime, tmp_path: Path) -> ProjectManager:
    reader = AgentDefinition(
        id="research", name="Research", role="research", tools=["Read"], blocked_tools=["Write"]
    )
    writer = AgentDefinition(
        id="data-engineer", name="Data", role="engineer", tools=["Read", "Edit", "Write"]
    )
    return ProjectManager(
        runtime=runtime,
        registry=AgentRegistry({"research": reader, "data-engineer": writer}),
        session_store=SessionStore(base_dirs=[tmp_path / "sessions"]),
        event_bus=EventBus(),
        critic_gate=False,
    )


@pytest.mark.parametrize("supports_chain", [False, True], ids=["legacy", "chain-aware"])
async def test_handoff_replays_one_turn(tmp_path: Path, supports_chain: bool) -> None:
    runtime = ScriptedRuntime(script_path=_script(tmp_path, supports_chain=supports_chain))
    result = await _pm(runtime, tmp_path).handle(
        WRITE_PROMPT, agent_id="research", use_memory=False
    )
    steps = result.metadata["steps"]
    assert [s["agent"] for s in steps] == ["research", "data-engineer"]
    assert [s["cost"] for s in steps] == [0.01, 0.0]
    assert result.text.startswith("first")
    assert (tmp_path / "docs" / "first.md").exists()
    assert not (tmp_path / "docs" / "second.md").exists()


async def test_next_turn_after_a_handoff_is_the_next_scripted_turn(tmp_path: Path) -> None:
    """A chain-aware script's shared cursor moved one turn, not two."""
    script = _script(tmp_path, supports_chain=True)
    await _pm(ScriptedRuntime(script_path=script), tmp_path).handle(
        WRITE_PROMPT, agent_id="research", use_memory=False
    )
    nxt = await ScriptedRuntime(script_path=script).run("again")
    assert nxt.text == "second"


async def test_handoff_call_on_a_fresh_instance_takes_a_turn(tmp_path: Path) -> None:
    """Nothing replayed yet on this instance: the call replays as usual."""
    runtime = ScriptedRuntime(script_path=_script(tmp_path))
    config = AgentConfig(call_site=CallSite(ROLE_HANDOFF, "data-engineer"))
    first = await runtime.run("write it", config=config)
    assert (first.text, first.cost_usd) == ("first", 0.01)
