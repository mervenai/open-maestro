"""Console start-up context (``ui/bootstrap.py``, design §7.1): built from the
parsed CLI flags without touching the REPL's own start-up."""

from __future__ import annotations

from pathlib import Path

import pytest
from test_interactive_golden import AGENTS

from open_maestro.agents.registry import AgentRegistry
from open_maestro.cli import _build_parser
from open_maestro.events.bus import EventBus
from open_maestro.sources import config as source_config
from open_maestro.ui import bootstrap
from open_maestro.ui.bootstrap import NoAgentsError, build_console_context


def _agents(tmp_path: Path) -> Path:
    agents = tmp_path / "agents"
    agents.mkdir()
    for name, text in AGENTS.items():
        (agents / f"{name}.md").write_text(text, encoding="utf-8")
    return agents


async def test_context_from_cli_flags(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Why: ``maestro --ui`` builds its turn collaborators once from the same
    flags as the REPL. What: --skip-sync never syncs sources; --no-memory never
    creates a memory client; --runtime/--model/--agent become request defaults;
    TurnSettings copies the flags; the bus is the singleton. Test: this test."""
    monkeypatch.setattr(source_config, "sync_source", lambda *a, **k: pytest.fail("synced"))
    monkeypatch.setattr(
        bootstrap, "create_memory_client", lambda **k: pytest.fail("memory created")
    )
    args = _build_parser().parse_args(
        [
            "--ui",
            "--skip-sync",
            "--no-memory",
            "--agents-dir",
            str(_agents(tmp_path)),
            "--runtime",
            "scripted",
            "--model",
            "smart",
            "--agent",
            "analyst",
            "--max-turns",
            "3",
        ]
    )
    ctx = await build_console_context(args, tmp_path)
    assert ctx.memory is None
    assert {"analyst", "engineer"} <= {a.id for a in ctx.registry.list()}
    assert (ctx.default_runtime, ctx.default_model, ctx.default_agent) == (
        "scripted",
        "smart",
        "analyst",
    )
    assert ctx.settings.max_turns == 3 and ctx.settings.no_memory is True
    assert ctx.bus is EventBus()
    assert ctx.project_root == tmp_path


async def test_no_agents_is_an_error(tmp_path: Path) -> None:
    """What: an empty agent registry raises NoAgentsError (``--ui`` exits 1).
    Test: this test."""
    args = _build_parser().parse_args(["--ui", "--skip-sync", "--no-memory"])
    with pytest.raises(NoAgentsError):
        await build_console_context(args, tmp_path, registry=AgentRegistry({}))


async def test_memory_failure_degrades_to_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Why: R-7: memory must never block or break start-up.
    What: a client whose ensure_initialized raises -> None; disabled -> None.
    Test: this test."""

    class Broken:
        async def ensure_initialized(self) -> bool:
            raise RuntimeError("backend down")

    monkeypatch.setattr(bootstrap, "create_memory_client", lambda **k: Broken())
    assert await bootstrap.open_memory(tmp_path, disabled=False) is None
    assert await bootstrap.open_memory(tmp_path, disabled=True) is None
