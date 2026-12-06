"""Admin > Models and the degrade path (e3 S2, MAE-291/292; plan DN-e3.3, DN-e3.5).

A corrupt project ``capabilities.yaml`` must not break ``GET /api/models``,
``GET /api/project`` or an unpinned launch (X-2); the table joins availability,
quota and latency per model (X-3); edits go through ``safe_write`` with
``If-Match``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("sse_starlette")

from ui_console_support import (  # noqa: E402
    console_client,
    console_context,
    init_project,
    wait_run_done,
)

from open_maestro.runtime import factory  # noqa: E402

BAD_YAML = "models:\n  claude-haiku: [\n"


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """Why/What: the initialised fixture project (cwd). Test: fixture."""
    init_project(tmp_path)
    return tmp_path


def _corrupt(root: Path) -> Path:
    path = root / ".open-maestro" / "capabilities.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(BAD_YAML, encoding="utf-8")
    return path


@pytest.fixture
def routable(monkeypatch: pytest.MonkeyPatch) -> None:
    """Why/What: claude-cli looks installed so an unpinned turn can route on a
    machine without backends (the X-2 scratch console has one)."""
    monkeypatch.setattr(factory, "list_runtimes", lambda: {"claude-cli": True})
    monkeypatch.setattr(factory, "is_model_available", lambda runtime, model: True)


def _unpinned(root: Path, **overrides: Any):
    ctx = console_context(root, dry_run=True)
    ctx.default_runtime = None
    for key, value in overrides.items():
        setattr(ctx, key, value)
    return ctx


# --- degrade (MAE-292 AC5, X-2) ----------------------------------------------


async def test_models_answers_with_config_error(project: Path) -> None:
    bad = _corrupt(project)
    async with console_client(project, _unpinned(project)) as (client, _):
        resp = await client.get("/api/models")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["config_error"]["file"] == str(bad)
    assert body["config_error"]["line"] == 3
    assert any(m["id"] == "claude-haiku" for m in body["models"])


async def test_models_has_no_config_error_when_valid(project: Path) -> None:
    async with console_client(project, _unpinned(project)) as (client, _):
        body = (await client.get("/api/models")).json()
    assert body["config_error"] is None


@pytest.mark.parametrize("pin", [None, "claude-haiku", "claude-haiku-4-5-20251001"])
async def test_project_answers_with_a_pin(project: Path, pin: str | None) -> None:
    _corrupt(project)
    ctx = _unpinned(project, default_model=pin)
    async with console_client(project, ctx) as (client, _):
        resp = await client.get("/api/project")
    assert resp.status_code == 200, resp.text


async def test_unpinned_dry_run_launch_degrades(project: Path, routable: None) -> None:
    bad = _corrupt(project)
    async with console_client(project, _unpinned(project)) as (client, app):
        resp = await client.post("/api/runs", json={"text": "summarize the readme", "chain": False})
        assert resp.status_code == 202, resp.text
        record = await wait_run_done(client, app, resp.json()["run_id"])
    assert record["status"] != "aborted", record
    assert record["runtime"] == "claude-cli"
    notices = " ".join(record["notices"])
    assert f"capability file {bad} is invalid" in notices
    assert "backend" not in (record.get("error") or "")


async def test_unpinned_abort_names_the_file_not_the_backend(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With no backend at all the abort still names the invalid file."""
    bad = _corrupt(project)
    monkeypatch.setattr(factory, "list_runtimes", lambda: {})
    async with console_client(project, _unpinned(project)) as (client, app):
        resp = await client.post("/api/runs", json={"text": "summarize the readme", "chain": False})
        assert resp.status_code == 202, resp.text
        record = await wait_run_done(client, app, resp.json()["run_id"])
    events = await client_events(project, record)
    assert f"capability file {bad} is invalid" in events
    assert "Check that a backend is installed" not in events


async def client_events(project: Path, record: dict[str, Any]) -> str:
    """What: the run's error and notice text (the abort lines reach the record)."""
    parts = [record.get("error") or "", record.get("result_text") or ""]
    parts += list(record.get("notices") or [])
    sidecar = project / ".open-maestro" / "runs" / f"{record['id']}.events.jsonl"
    if sidecar.exists():
        parts.append(sidecar.read_text(encoding="utf-8"))
    return "\n".join(parts)


@pytest.mark.parametrize("where", ["body", "console"])
async def test_pinned_launch_is_refused_with_config_error(project: Path, where: str) -> None:
    bad = _corrupt(project)
    ctx = _unpinned(project, default_model="claude-haiku" if where == "console" else None)
    body: dict[str, Any] = {"text": "hi"}
    if where == "body":
        body["model"] = "claude-haiku"
    async with console_client(project, ctx) as (client, _):
        resp = await client.post("/api/runs", json=body)
        preview = await client.post("/api/runs/preview", json=body)
    assert resp.status_code == 422, resp.text
    assert resp.json()["error"] == "config_error"
    assert resp.json()["file"] == str(bad)
    assert preview.status_code == 422 and preview.json()["error"] == "config_error"
