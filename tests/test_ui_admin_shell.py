"""The e3 Admin scaffolding laid by S0 (MAE-288 AC4; plan §3.2, critique #12).

S1-S4 run in parallel worktrees and must not edit ``ui/app.py``,
``ui/bootstrap.py`` or each other's lines in ``ui/contract.py``. These tests pin
the seams they rely on: the four routers are mounted, the sentinel sections
feed the contract, and ``ConsoleContext`` carries the e3 fields.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import httpx
import pytest
from fastapi import APIRouter

from open_maestro.agents.definition import AgentDefinition
from open_maestro.agents.registry import AgentRegistry
from open_maestro.ui import contract, source_sync
from open_maestro.ui.app import create_app
from open_maestro.ui.console_settings import initial_default
from open_maestro.ui.routes import admin_models, admin_registry, settings, usage

PORT = 8798
TOKEN = "shell-token"
ADMIN_ROUTERS = {"settings": settings, "admin_models": admin_models}
ADMIN_ROUTERS |= {"admin_registry": admin_registry, "usage": usage}


def _registry() -> AgentRegistry:
    return AgentRegistry({"a": AgentDefinition(id="a", name="A", role="r")})


@pytest.mark.parametrize("name", sorted(ADMIN_ROUTERS))
async def test_each_admin_router_is_mounted(
    name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Why: a slice adds a route to its own router and it is served.
    What: a route added to the module's ``router`` before ``create_app`` answers
    under ``/api`` behind the usual guard. Test: this test."""
    module = ADMIN_ROUTERS[name]
    router = APIRouter(prefix="/api")

    @router.get(f"/_probe/{name}")
    async def probe() -> dict[str, str]:
        return {"router": name}

    monkeypatch.setattr(module, "router", router)
    app = create_app(tmp_path, token=TOKEN, port=PORT, static_dir=tmp_path)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url=f"http://127.0.0.1:{PORT}") as c:
        assert (await c.get(f"/api/_probe/{name}")).status_code == 401  # guarded
        await c.post("/api/auth", json={"token": TOKEN})
        response = await c.get(f"/api/_probe/{name}")
    assert response.status_code == 200
    assert response.json() == {"router": name}


def test_the_empty_routers_add_no_routes() -> None:
    """Why: S0 changes no contract (drift check green). What: each router is empty."""
    assert all(not module.router.routes for module in ADMIN_ROUTERS.values())
    assert all(module.router.prefix == "/api" for module in ADMIN_ROUTERS.values())


@pytest.mark.parametrize("n", [1, 2, 3, 4])
def test_sentinel_sections_feed_the_contract(n: int, monkeypatch: pytest.MonkeyPatch) -> None:
    """Why: a slice adds its examples and events only inside its section.
    What: ``_E3_S<n>_EXAMPLES``/``_EVENTS`` exist, are empty on S0 and are
    spread into ``response_examples()``/``event_payloads()``. Test: this test."""
    examples = getattr(contract, f"_E3_S{n}_EXAMPLES")
    events = getattr(contract, f"_E3_S{n}_EVENTS")
    assert examples == {} and events == {}
    assert set(examples) <= set(contract.response_examples())
    assert set(events) <= set(contract.event_payloads())


def test_contract_sections_are_in_order() -> None:
    text = Path(contract.__file__).read_text(encoding="utf-8")
    starts = [text.index(f"# --- e3-S{n} ---") for n in (1, 2, 3, 4)]
    ends = [text.index(f"# --- end e3-S{n} ---") for n in (1, 2, 3, 4)]
    assert starts == sorted(starts) and all(s < e for s, e in zip(starts, ends, strict=True))
    assert ends[-1] < text.index("_EVENT_PAYLOADS: dict")


def test_initial_default_is_the_cli_flag(tmp_path: Path) -> None:
    """Why: S0 keeps today's behaviour; S1 adds the file behind this call."""
    assert initial_default(argparse.Namespace(model="claude-haiku"), tmp_path) == (
        "claude-haiku",
        "cli",
    )
    assert initial_default(argparse.Namespace(model=None), tmp_path) == (None, "none")
    assert initial_default(argparse.Namespace(), tmp_path) == (None, "none")


def test_reload_agents_returns_an_injected_registry() -> None:
    registry = _registry()
    reload = source_sync.make_reload_agents(argparse.Namespace(), registry)
    assert reload() is registry


def test_reload_agents_reloads_without_a_sync(monkeypatch: pytest.MonkeyPatch) -> None:
    from open_maestro.ui import bootstrap

    seen: list[argparse.Namespace] = []
    fresh = _registry()

    def fake_load(args: argparse.Namespace) -> AgentRegistry:
        seen.append(args)
        return fresh

    monkeypatch.setattr(bootstrap, "load_agent_registry", fake_load)
    args = argparse.Namespace(skip_sync=False, agents_dir="/x", skills_dir=None)
    reload = source_sync.make_reload_agents(args, None)
    assert reload() is fresh
    assert seen[0].skip_sync is True and seen[0].agents_dir == "/x"
    assert args.skip_sync is False  # the console's own args are untouched


async def test_console_context_carries_the_e3_fields(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ui_console_support import init_project

    from open_maestro.cli import _build_parser
    from open_maestro.ui.bootstrap import build_console_context

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    init_project(tmp_path)
    mcp = tmp_path / "mcp.json"
    mcp.write_text('{"mcpServers": {"x": {"command": "echo"}}}', encoding="utf-8")
    registry = _registry()
    argv = ["--ui", "--skip-sync", "--no-memory", "--model", "claude-haiku"]
    args = _build_parser().parse_args([*argv, "--mcp-config", str(mcp)])
    ctx = await build_console_context(args, tmp_path, registry=registry)
    assert ctx.default_model == "claude-haiku"
    assert ctx.console_settings_source == "cli"
    assert ctx.mcp_config_path == mcp
    assert ctx.settings.mcp_servers == {"mcpServers": {"x": {"command": "echo"}}}
    assert ctx.reload_agents is not None and ctx.reload_agents() is registry

    bare = await build_console_context(
        _build_parser().parse_args(["--ui", "--skip-sync", "--no-memory"]),
        tmp_path,
        registry=registry,
    )
    assert (bare.default_model, bare.console_settings_source) == (None, "none")
    assert bare.mcp_config_path is None
