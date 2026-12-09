"""Projects picker routes and project init endpoint (MAE-119, MAE-120; design §7.3, §7.11).

HOME is a per-test temp directory (tests/conftest.py), so ``projects.yaml``,
``ui-servers.yaml`` and ``ui-logs/`` all live under it.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import AsyncIterator
from pathlib import Path
from typing import IO, Any

import pytest

pytest.importorskip("fastapi")

import httpx  # noqa: E402
import yaml  # noqa: E402
from console_session import sign_in  # noqa: E402

from open_maestro.milestones.store import MilestoneStore  # noqa: E402
from open_maestro.ui import consoles  # noqa: E402
from open_maestro.ui.app import create_app  # noqa: E402
from open_maestro.ui.launch import TOKEN_ENV, servers_file  # noqa: E402
from open_maestro.ui.registry import ProjectRegistry, project_id_for  # noqa: E402

TOKEN = "test-token-abc"
PORT = 8765
BASE = f"http://127.0.0.1:{PORT}"


@pytest.fixture
def served(tmp_path: Path) -> Path:
    """Why/What: the (empty) project this console serves. Test: fixture."""
    root = tmp_path / "served"
    root.mkdir()
    return root.resolve()


@pytest.fixture
async def client(served: Path, tmp_path: Path) -> AsyncIterator[httpx.AsyncClient]:
    """Why/What: unauthenticated in-process client. Test: fixture."""
    app = create_app(served, token=TOKEN, port=PORT, static_dir=tmp_path / "static")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=BASE) as c:
        yield c


@pytest.fixture
async def authed(client: httpx.AsyncClient) -> httpx.AsyncClient:
    """Why/What: client after the token -> cookie exchange. Test: fixture."""
    await sign_in(client, TOKEN)
    return client


def _project(tmp_path: Path, name: str, *, initialized: bool = True) -> Path:
    """Why/What: a registered project directory, optionally with the default plan."""
    root = (tmp_path / name).resolve()
    root.mkdir()
    if initialized:
        MilestoneStore(root).load()
    ProjectRegistry().upsert(root)
    return root


def _write_servers(entries: list[dict[str, Any]]) -> None:
    """What: a fake ``ui-servers.yaml``."""
    path = servers_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump({"servers": entries}))


class FakePopen:
    """Why: spawning a real console per test is slow; the route only needs the log line.
    What: records its arguments and, unless ``line`` is None, writes the console line
    to the stdout it was given. Test: used by the spawn tests below.
    """

    calls: list[dict[str, Any]] = []
    line: str | None = "Maestro console: http://127.0.0.1:{port}/#t={token}\n"
    exit_code: int | None = None

    def __init__(self, args: list[str], *, stdout: IO[bytes], env: dict[str, str], **kw: Any):
        self.pid = 424242
        self.terminated = False
        FakePopen.calls.append({"args": args, "env": env, **kw, "proc": self})
        if self.line is not None:
            stdout.write(self.line.format(port=50123, token=env[TOKEN_ENV]).encode())
            stdout.flush()

    def poll(self) -> int | None:
        return self.exit_code

    def terminate(self) -> None:
        self.terminated = True


@pytest.fixture
def fake_popen(monkeypatch: pytest.MonkeyPatch) -> type[FakePopen]:
    """Why/What: patches ``subprocess.Popen`` for spawn tests; fresh state per test."""
    monkeypatch.setattr(FakePopen, "calls", [])
    monkeypatch.setattr(consoles.subprocess, "Popen", FakePopen)
    return FakePopen


async def test_projects_needs_auth(client: httpx.AsyncClient, tmp_path: Path) -> None:
    pid = project_id_for(_project(tmp_path, "a"))
    assert (await client.get("/api/projects")).status_code == 401
    assert (await client.post(f"/api/projects/{pid}/open")).status_code == 401
    assert (await client.post(f"/api/projects/{pid}/pin", json={"pinned": True})).status_code == 401
    assert (await client.post("/api/project/init")).status_code == 401


async def test_list_two_projects_one_missing(authed: httpx.AsyncClient, tmp_path: Path) -> None:
    alpha = _project(tmp_path, "alpha")
    beta = _project(tmp_path, "beta", initialized=False)
    shutil.rmtree(beta)
    body = (await authed.get("/api/projects")).json()
    by_path = {p["path"]: p for p in body["projects"]}
    assert set(by_path) == {str(alpha), str(beta)}
    a, b = by_path[str(alpha)], by_path[str(beta)]
    assert a["id"] == project_id_for(alpha)
    assert a["initialized"] is True and a["missing"] is False
    assert a["summary"]["overall_completion"] == 0
    assert a["live"] is None
    assert b["missing"] is True and b["initialized"] is False and b["summary"] is None


async def test_list_reports_live_server_and_prunes_dead_pid(
    authed: httpx.AsyncClient, tmp_path: Path
) -> None:
    alpha = _project(tmp_path, "alpha")
    dead = subprocess.Popen(["true"])
    dead.wait()
    _write_servers(
        [
            {"pid": dead.pid, "port": 1111, "path": str(alpha), "started": "x"},
            {"pid": os.getpid(), "port": 2222, "path": str(alpha), "started": "y"},
        ]
    )
    [entry] = (await authed.get("/api/projects")).json()["projects"]
    assert entry["live"] == {"port": 2222, "pid": os.getpid()}
    remaining = yaml.safe_load(servers_file().read_text())["servers"]
    assert [s["pid"] for s in remaining] == [os.getpid()]


async def test_pin_sorts_first_and_unknown_is_404(
    authed: httpx.AsyncClient, tmp_path: Path
) -> None:
    first = _project(tmp_path, "first")
    _project(tmp_path, "second")  # newer, so listed first until "first" is pinned
    resp = await authed.post(f"/api/projects/{project_id_for(first)}/pin", json={"pinned": True})
    assert resp.status_code == 200
    assert resp.json()["pinned"] is True
    listed = (await authed.get("/api/projects")).json()["projects"]
    assert listed[0]["path"] == str(first)
    missing = await authed.post("/api/projects/nope-00000000/pin", json={"pinned": True})
    assert missing.status_code == 404
    assert missing.json()["error"] == "unknown_project"


async def test_init_empty_project_then_again(authed: httpx.AsyncClient, served: Path) -> None:
    assert (await authed.get("/api/milestones")).status_code == 404
    resp = await authed.post("/api/project/init")
    assert resp.status_code == 201
    body = resp.json()
    assert body["initialized"] is True and body["already_initialized"] is False
    assert body["epics"] >= 1 and body["milestones"] == 8
    assert (served / ".open-maestro" / "milestones.yaml").is_file()
    assert (served / ".open-maestro" / ".gitignore").read_text().strip() == "*"
    assert (await authed.get("/api/milestones")).status_code == 200
    project = (await authed.get("/api/project")).json()
    assert project["initialized"] is True
    assert project["registry_id"] == project_id_for(served)
    assert [e.id for e in ProjectRegistry().list()] == [project_id_for(served)]

    plan_bytes = (served / ".open-maestro" / "milestones.yaml").read_bytes()
    again = await authed.post("/api/project/init")
    assert again.status_code == 200
    assert again.json()["already_initialized"] is True
    assert again.json()["milestones"] == 8
    assert (served / ".open-maestro" / "milestones.yaml").read_bytes() == plan_bytes


async def test_init_corrupt_plan_is_500(authed: httpx.AsyncClient, served: Path) -> None:
    (served / ".open-maestro").mkdir()
    (served / ".open-maestro" / "milestones.yaml").write_text("schema_version: '1.0'\n")
    resp = await authed.post("/api/project/init")
    assert resp.status_code == 500
    assert resp.json()["error"] == "plan_unreadable"


async def test_open_live_project_returns_existing(
    authed: httpx.AsyncClient, tmp_path: Path, fake_popen: type[FakePopen]
) -> None:
    alpha = _project(tmp_path, "alpha")
    _write_servers([{"pid": os.getpid(), "port": 4321, "path": str(alpha), "started": "x"}])
    resp = await authed.post(f"/api/projects/{project_id_for(alpha)}/open")
    assert resp.status_code == 200
    assert resp.json() == {
        "url": "http://127.0.0.1:4321/",
        "mode": "existing",
        "port": 4321,
        "pid": os.getpid(),
    }
    assert fake_popen.calls == []


async def test_open_spawns_console_in_project_dir(
    authed: httpx.AsyncClient, tmp_path: Path, fake_popen: type[FakePopen]
) -> None:
    alpha = _project(tmp_path, "alpha")
    pid = project_id_for(alpha)
    resp = await authed.post(f"/api/projects/{pid}/open")
    assert resp.status_code == 200
    body = resp.json()
    [call] = fake_popen.calls
    token = call["env"][TOKEN_ENV]
    assert body == {
        "url": f"http://127.0.0.1:50123/#t={token}",
        "mode": "spawned",
        "port": 50123,
        "pid": 424242,
    }
    assert call["cwd"] == alpha
    assert call["start_new_session"] is True
    assert call["args"][-4:] == ["--ui", "--no-browser", "--ui-port", "0"]
    assert not any(token in arg for arg in call["args"])  # token via env, never argv
    log = Path.home() / ".open-maestro" / "ui-logs" / f"{pid}.log"
    assert log.is_file() and (log.stat().st_mode & 0o777) == 0o600


async def test_open_timeout_is_504_with_redacted_tail(
    authed: httpx.AsyncClient,
    tmp_path: Path,
    fake_popen: type[FakePopen],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(fake_popen, "line", "booting #t=secret-ish\nstill booting\n")
    monkeypatch.setattr(consoles, "SPAWN_TIMEOUT_S", 0.3)
    alpha = _project(tmp_path, "alpha")
    resp = await authed.post(f"/api/projects/{project_id_for(alpha)}/open")
    assert resp.status_code == 504
    body = resp.json()
    assert body["error"] == "spawn_timeout"
    assert "still booting" in body["log_tail"]
    assert "secret-ish" not in body["log_tail"]
    assert fake_popen.calls[0]["proc"].terminated is True


async def test_open_child_exits_is_502(
    authed: httpx.AsyncClient,
    tmp_path: Path,
    fake_popen: type[FakePopen],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(fake_popen, "line", "Error: boom\n")
    monkeypatch.setattr(fake_popen, "exit_code", 1)
    alpha = _project(tmp_path, "alpha")
    resp = await authed.post(f"/api/projects/{project_id_for(alpha)}/open")
    assert resp.status_code == 502
    assert resp.json()["error"] == "spawn_failed"
    assert "boom" in resp.json()["log_tail"]


async def test_open_unknown_is_404_and_missing_dir_is_409(
    authed: httpx.AsyncClient, tmp_path: Path, fake_popen: type[FakePopen]
) -> None:
    resp = await authed.post("/api/projects/nope-00000000/open")
    assert resp.status_code == 404
    assert resp.json()["error"] == "unknown_project"
    gone = _project(tmp_path, "gone")
    shutil.rmtree(gone)
    resp = await authed.post(f"/api/projects/{project_id_for(gone)}/open")
    assert resp.status_code == 409
    assert resp.json()["error"] == "project_missing"
    assert fake_popen.calls == []


@pytest.mark.parametrize("initialized", [True, False])
async def test_serve_ui_registers_initialised_project_at_startup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, initialized: bool
) -> None:
    """Why: a console started in a project feeds the picker (MAE-119).
    What: serve_ui upserts the project before serving, only when it has a plan.
    Test: fake uvicorn server records the registry while "serving"."""
    import argparse

    from open_maestro.ui import launch

    root = (tmp_path / "started").resolve()
    root.mkdir()
    if initialized:
        MilestoneStore(root).load()
    monkeypatch.chdir(root)

    class FakeServer:
        started = True
        seen: list[str] | None = None

        async def serve(self, sockets: list[object]) -> None:
            self.seen = [e.path for e in ProjectRegistry().list()]

    fake = FakeServer()
    monkeypatch.setattr(launch, "_build_server", lambda app: fake)
    args = argparse.Namespace(ui_host=None, ui_port=0, no_browser=True)
    assert await launch.serve_ui(args) == 0
    assert fake.seen == ([str(root)] if initialized else [])


@pytest.mark.parametrize("which", ["registered", "unknown"])
async def test_demo_refuses_open_before_any_lookup(
    served: Path,
    tmp_path: Path,
    fake_popen: type[FakePopen],
    monkeypatch: pytest.MonkeyPatch,
    which: str,
) -> None:
    """Why: a hosted visitor must never get a 127.0.0.1 link or a non-demo console
    (h1 MAE-309, DN-h1.5). What: on the demo, open answers 409 ``disabled_in_demo``
    for any id, without reading the registry or spawning anything."""
    from types import SimpleNamespace

    app = create_app(served, token=TOKEN, port=PORT, static_dir=tmp_path / "static")
    app.state.console = SimpleNamespace(demo=True)  # the route reads only .demo
    pid = project_id_for(_project(tmp_path, "proj")) if which == "registered" else "nope"
    lookups: list[str] = []
    monkeypatch.setattr(
        "open_maestro.ui.routes.projects._find", lambda i: lookups.append(i) or None
    )
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=BASE) as c:
        await sign_in(c, TOKEN)
        resp = await c.post(f"/api/projects/{pid}/open")
    assert resp.status_code == 409
    assert resp.json()["error"] == "disabled_in_demo"
    assert lookups == []
    assert fake_popen.calls == []
