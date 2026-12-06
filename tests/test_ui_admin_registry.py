"""Admin › Agents, Sources & skills and MCP (e3 S3, MAE-293; DN-e3.4, DN-e3.8,
DN-e3.10): route shapes, provenance and masking.

The project is the test's working directory and HOME is per-test (conftest).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml
from ui_console_support import console_client, console_context, init_project

from open_maestro.agents.loader import AgentLoader
from open_maestro.mcp.config import load_mcp_config
from open_maestro.ui.app import create_app
from open_maestro.ui.routes.admin_registry import MODEL_NOTE

ADMIN_GETS = ("/api/admin/agents", "/api/admin/sources", "/api/admin/skills", "/api/admin/mcp")
DEMO_MCP = (
    Path(__file__).resolve().parents[1]
    / "src/open_maestro/ui/demo/fixture-project/dot-open-maestro/mcp.json"
)
DEMO_SECRET = "demo-secret-not-real"
TOKEN_SECRET = "glpat-" + "Zz9Yy8Xx7Ww6Vv5Uu4"


@pytest.fixture
def project(tmp_path: Path) -> Path:
    init_project(tmp_path)
    return tmp_path


def _write_sources(sources: list[dict[str, Any]]) -> Path:
    path = Path.home() / ".open-maestro" / "sources.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump({"sources": sources}), encoding="utf-8")
    return path


def _with_mcp(project: Path, path: Path) -> Any:
    return console_context(project, mcp_servers=load_mcp_config(path)), path


async def test_agents_show_origin_declared_model_and_the_fallback_note(project: Path) -> None:
    """MAE-293 AC1: id, name, role, origin, skills and the declared model with
    the DN-e3.4 note; the path is relative to its tier."""
    async with console_client(project) as (client, _app):
        body = (await client.get("/api/admin/agents")).json()
    rows = {row["id"]: row for row in body["agents"]}
    assert list(rows) == sorted(rows)
    analyst = rows["analyst"]
    assert analyst["origin"] == "project"  # console_context loads the fixture as the project tier
    assert analyst["path"] == "analyst.md"
    assert analyst["model_note"] == MODEL_NOTE
    assert set(analyst) >= {"name", "role", "declared_model", "skills", "tools", "read_only"}


async def test_an_agent_built_in_code_has_no_origin(project: Path) -> None:
    from open_maestro.agents.definition import AgentDefinition
    from open_maestro.agents.registry import AgentRegistry

    ctx = console_context(project)
    ctx.registry = AgentRegistry({"x": AgentDefinition(id="x", name="X", role="qa")})
    async with console_client(project, ctx) as (client, _app):
        row = (await client.get("/api/admin/agents")).json()["agents"][0]
    assert (row["origin"], row["path"], row["declared_model"]) == (None, None, "default")


async def test_sources_mask_the_url_and_report_last_sync(project: Path) -> None:
    """MAE-293 AC2: the URL is ``scheme://host/path`` (no userinfo, no query)."""
    _write_sources(
        [
            {
                "name": "team",
                "kind": "agents",
                "url": f"https://oauth2:{TOKEN_SECRET}@git.example.com/org/agents.git"
                f"?private_token={TOKEN_SECRET}",
                "ref": "main",
                "subdir": "agents",
                "last_sync": "2026-12-01T10:00:00+00:00",
                "last_remote_head": "abc123",
            },
            {"name": "kit", "kind": "skills", "url": f"https://{TOKEN_SECRET}@h.example/k.git"},
        ]
    )
    async with console_client(project) as (client, _app):
        resp = await client.get("/api/admin/sources")
    assert TOKEN_SECRET not in resp.text
    body = resp.json()
    assert body["sync_enabled"] is True and body["sync_disabled_reason"] is None
    assert body["deadline_seconds"] == 60.0
    team, kit = body["sources"]
    assert team["url"] == "https://git.example.com/org/agents.git"
    assert (team["ref"], team["subdir"], team["last_remote_head"]) == ("main", "agents", "abc123")
    assert team["last_sync"].startswith("2026-12-01T10:00:00")
    assert team["stale"] is True and team["checked_out"] is False
    assert team["sync"] == {
        "state": "idle",
        "job_id": None,
        "started_at": None,
        "finished_at": None,
        "message": None,
        "agents_reloaded": False,
    }
    assert kit["url"] == "https://h.example/k.git" and kit["ref"] is None


async def test_skills_list_id_name_tags_and_origin(project: Path, tmp_path: Path) -> None:
    skills = tmp_path / "proj-skills"
    skills.mkdir()
    (skills / "review.md").write_text("---\nid: review\nname: Review\ntags: [qa]\n---\nx\n")
    ctx = console_context(project)
    ctx.registry = AgentLoader.load_tiered_dirs(
        project.parent / f"{project.name}-agents",
        None,
        project / "none",
        project_skills_dir=skills,
        bundled_skills_dir=project / "none",
    )
    async with console_client(project, ctx) as (client, _app):
        body = (await client.get("/api/admin/skills")).json()
    assert body == {
        "skills": [{"id": "review", "name": "Review", "tags": ["qa"], "origin": "project"}]
    }


async def test_mcp_projection_hides_every_value(project: Path, tmp_path: Path) -> None:
    """MAE-293 AC3: stdio and http servers through the allowlist; no env,
    argument, header or URL secret in the body; the file is named."""
    path = tmp_path / "mcp.json"
    path.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "tracker": {
                        "command": "/opt/bin/tracker-mcp",
                        "args": ["--api-key", TOKEN_SECRET, f"--token={TOKEN_SECRET}"],
                        "env": {"TRACKER_TOKEN": TOKEN_SECRET},
                    },
                    "remote": {
                        "type": "http",
                        "url": f"https://u:{TOKEN_SECRET}@mcp.example/hook/{TOKEN_SECRET}?k={TOKEN_SECRET}",
                        "headers": {"Authorization": f"Bearer {TOKEN_SECRET}"},
                    },
                    "broken": "not a mapping",
                }
            }
        ),
        encoding="utf-8",
    )
    ctx, ctx.mcp_config_path = _with_mcp(project, path)
    async with console_client(project, ctx) as (client, _app):
        resp = await client.get("/api/admin/mcp")
    assert TOKEN_SECRET not in resp.text
    body = resp.json()
    assert body["file"] == str(path) and body["differs_from_running"] is False
    servers = {s["name"]: s for s in body["servers"]}
    assert servers["broken"]["invalid"] is True
    tracker = servers["tracker"]
    assert tracker["command"] == "tracker-mcp" and tracker["env_keys"] == ["TRACKER_TOKEN"]
    assert tracker["flags"] == ["--api-key", "--token"] and tracker["values_hidden"] == 2
    remote = servers["remote"]
    assert remote["type"] == "http" and remote["header_names"] == ["Authorization"]
    assert remote["url"] == "https://mcp.example/…"


async def test_mcp_flags_a_file_changed_since_start(project: Path, tmp_path: Path) -> None:
    path = tmp_path / "mcp.json"
    path.write_text('{"mcpServers": {"a": {"command": "a"}}}', encoding="utf-8")
    ctx, ctx.mcp_config_path = _with_mcp(project, path)
    path.write_text('{"mcpServers": {"a": {"command": "a"}, "b": {"command": "b"}}}')
    async with console_client(project, ctx) as (client, _app):
        body = (await client.get("/api/admin/mcp")).json()
    assert body["differs_from_running"] is True
    assert [s["name"] for s in body["servers"]] == ["a", "b"]


async def test_mcp_without_a_file(project: Path) -> None:
    async with console_client(project) as (client, _app):
        body = (await client.get("/api/admin/mcp")).json()
    assert body == {
        "file": None,
        "servers": [],
        "differs_from_running": False,
        "config_error": None,
    }


async def test_home_file_is_shown_with_a_tilde(project: Path) -> None:
    path = Path.home() / ".open-maestro" / "mcp.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"x": {"command": "x"}}', encoding="utf-8")
    ctx, ctx.mcp_config_path = _with_mcp(project, path)
    async with console_client(project, ctx) as (client, _app):
        body = (await client.get("/api/admin/mcp")).json()
    assert body["file"] == "~/.open-maestro/mcp.json"


async def test_no_admin_get_returns_the_demo_secrets(project: Path) -> None:
    """MAE-293 AC4: the demo ``mcp.json`` dummy secrets reach no admin GET."""
    _write_sources([{"name": "d", "kind": "agents", "url": f"https://{DEMO_SECRET}@h/x.git"}])
    ctx, ctx.mcp_config_path = _with_mcp(project, DEMO_MCP)
    ctx.demo = True
    async with console_client(project, ctx) as (client, _app):
        for url in ADMIN_GETS:
            resp = await client.get(url)
            assert resp.status_code == 200, url
            assert DEMO_SECRET not in resp.text, url
        mcp = (await client.get("/api/admin/mcp")).json()
        sources = (await client.get("/api/admin/sources")).json()
    assert [s["name"] for s in mcp["servers"]] == ["demo-http", "demo-tracker"]
    assert (sources["sync_enabled"], sources["sync_disabled_reason"]) == (False, "disabled in demo")


@pytest.mark.parametrize("url", ADMIN_GETS)
async def test_admin_gets_need_a_console(project: Path, url: str) -> None:
    import httpx
    from console_session import sign_in

    app = create_app(project, token="t", port=8797, static_dir=project)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8797") as c:
        await sign_in(c, "t")
        resp = await c.get(url)
    assert resp.status_code == 503


@pytest.mark.parametrize("unit", ["a=", "a,", "a:", "a= b, c: "])
async def test_a_huge_agent_description_does_not_stall_the_agents_view(
    project: Path, unit: str
) -> None:
    """Scan V4-14 (critique #1): an 80 KB description of ``a=`` made one
    ``GET /api/admin/agents`` take 4.7 s on the event loop; now well under 0.5 s."""
    import time

    from open_maestro.agents.definition import AgentDefinition
    from open_maestro.agents.registry import AgentRegistry
    from open_maestro.ui.masking import MAX_TEXT_CHARS

    ctx = console_context(project)
    description = unit * (80_000 // len(unit))
    ctx.registry = AgentRegistry(
        {"x": AgentDefinition(id="x", name="X", role="qa", description=description)}
    )
    async with console_client(project, ctx) as (client, _app):
        start = time.perf_counter()
        resp = await client.get("/api/admin/agents")
        elapsed = time.perf_counter() - start
    assert resp.status_code == 200
    assert elapsed < 0.5, elapsed
    assert len(resp.json()["agents"][0]["description"]) <= MAX_TEXT_CHARS + 16


@pytest.mark.parametrize("body", ["- 1\n", "sources: 5\n", "sources: [\n"])
async def test_a_bad_sources_file_is_a_config_error_not_a_500(project: Path, body: str) -> None:
    """Critique #3: a list root or ``sources: 5`` raised in ``SourceRegistry.load``."""
    from open_maestro.sources.config import BAD_SHAPE, UNPARSABLE

    path = Path.home() / ".open-maestro" / "sources.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    async with console_client(project) as (client, _app):
        resp = await client.get("/api/admin/sources")
    assert resp.status_code == 200, resp.text
    assert resp.json()["sources"] == []
    assert resp.json()["config_error"] == {
        "file": "~/.open-maestro/sources.yaml",
        "line": None,
        "message": UNPARSABLE if body.endswith("[\n") else BAD_SHAPE,
    }
    assert path.read_text(encoding="utf-8") == body


async def test_skipped_sources_are_reported_and_kept(project: Path) -> None:
    from open_maestro.sources.config import SKIPPED

    path = _write_sources(
        [
            {"name": "team/../../x", "kind": "agents", "url": "https://h.example/x.git"},
            {"name": "ok", "kind": "agents", "url": "https://h.example/ok.git"},
        ]
    )
    async with console_client(project) as (client, _app):
        body = (await client.get("/api/admin/sources")).json()
    assert [row["name"] for row in body["sources"]] == ["ok"]
    assert body["config_error"]["message"] == SKIPPED.format(count=1)
    assert "team/../../x" in path.read_text(encoding="utf-8")


async def test_a_malformed_mcp_file_is_named_and_not_replaced(project: Path) -> None:
    """Critique #10: a broken ``.open-maestro/mcp.json`` answered ``servers: []``
    with no reason, and the resolver used ``.mcp.json`` instead."""
    from open_maestro.mcp.config import NOT_PARSABLE

    (project / ".mcp.json").write_text('{"fallback": {"command": "uvx"}}', encoding="utf-8")
    broken = project / ".open-maestro" / "mcp.json"
    broken.parent.mkdir(exist_ok=True)
    broken.write_text('{\n "srv": {nope', encoding="utf-8")
    async with console_client(project) as (client, _app):
        body = (await client.get("/api/admin/mcp")).json()
    assert body["servers"] == []
    assert body["file"] == str(broken)
    assert body["config_error"] == {"file": str(broken), "line": 2, "message": NOT_PARSABLE}
    assert "fallback" not in json.dumps(body)


async def test_a_valid_mcp_file_has_no_config_error(project: Path) -> None:
    (project / ".mcp.json").write_text('{"fetch": {"command": "uvx"}}', encoding="utf-8")
    async with console_client(project) as (client, _app):
        body = (await client.get("/api/admin/mcp")).json()
    assert body["config_error"] is None and [s["name"] for s in body["servers"]] == ["fetch"]


@pytest.mark.parametrize(
    "name", ["team%2F..%2F..%2F..%2Fvictim", "%2E%2E", "team%5C..%5Cvictim", "team"]
)
async def test_sync_now_of_a_traversing_source_removes_nothing(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    """Critique #6: route-level V4-02. A traversing entry in ``sources.yaml`` is
    skipped at load and kept in the file; Sync now of it (any encoding) is 404 or
    405, and of the valid neighbour it never touches the victim directory."""
    import os

    bin_dir = tmp_path / "fakebin"
    bin_dir.mkdir()
    (bin_dir / "git").write_text("#!/bin/sh\necho 'fatal: offline' >&2\nexit 128\n")
    (bin_dir / "git").chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    home = Path.home()
    (home / ".open-maestro" / "sources" / "agents-team" / ".git").mkdir(parents=True)
    victim = home / "victim"
    victim.mkdir()
    (victim / "keep.txt").write_text("precious")
    path = _write_sources(
        [
            {"name": "team/../../../victim", "kind": "agents", "url": "https://h.invalid/x.git"},
            {"name": "team", "kind": "agents", "url": "https://h.invalid/team.git"},
        ]
    )
    async with console_client(project) as (client, app):
        resp = await client.post(f"/api/admin/sources/agents/{name}/sync")
        if name == "team":
            assert resp.status_code == 202, resp.text
            await app.state.source_sync.wait()
        else:
            assert resp.status_code in (404, 405), resp.text
    assert (victim / "keep.txt").read_text() == "precious"
    assert "team/../../../victim" in path.read_text(encoding="utf-8")
