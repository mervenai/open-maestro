"""Auth, body cap, path handling, If-Match and writer rules over every e3 route
(e3 S6, MAE-298; plan DN-e3.3, DN-e3.10; guard from ``ui/auth.py``).

The e3 route inventory is :data:`E3_ROUTES` (11 routes: S1 settings, S2
models/capabilities/quota, S3 agents/sources/skills/MCP/sync, S4 usage);
``test_inventory_matches_the_app`` fails when a route is added under
``/api/admin``, ``/api/console`` or ``/api/usage`` without a row here.

For each route: 401 without the session cookie, 403 for a foreign ``Host``,
403 for a foreign ``Origin`` (another site or another loopback port) on a
mutation, 413 for a mutation body over 64 KiB. Path ids (``{model_id}``,
``{kind}/{name}``) are registry keys only: traversal, absolute, NUL and
300-character ids answer 404/422 and never reach ``open``/``stat``. Both
PATCH routes need ``If-Match`` (428) and refuse a stale tag (409 ``drift``).
Both writers keep the ``safe_write`` rules from the route: writes land only
in the project's ``.open-maestro/`` with its ``.gitignore``, a symlinked file
is refused, a tracked file needs ``confirm_tracked``.

No network: availability probes are stubbed; git runs only on local repos.
"""

from __future__ import annotations

import builtins
import contextlib
import os
import subprocess
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from console_session import sign_in

pytest.importorskip("fastapi")
pytest.importorskip("sse_starlette")

from ui_console_support import PORT, TOKEN, console_context, init_project  # noqa: E402

from open_maestro.mcp.config import SERVERS_NOT_AN_OBJECT  # noqa: E402
from open_maestro.runtime import availability  # noqa: E402
from open_maestro.runtime import quota as quota_mod  # noqa: E402
from open_maestro.ui.app import close_console, create_app  # noqa: E402
from open_maestro.ui.auth import MAX_BODY_BYTES, SESSION_HEADER  # noqa: E402

#: (method, path as sent, JSON body) for every route e3 added.
E3_ROUTES: tuple[tuple[str, str, dict[str, Any] | None], ...] = (
    ("GET", "/api/console/settings", None),
    ("PATCH", "/api/console/settings", {"default_model": "claude-haiku"}),
    ("GET", "/api/admin/models", None),
    ("PATCH", "/api/admin/capabilities/claude-haiku", {"relative_cost": 2.0}),
    ("POST", "/api/admin/quota/clear", None),
    ("GET", "/api/admin/agents", None),
    ("GET", "/api/admin/sources", None),
    ("GET", "/api/admin/skills", None),
    ("GET", "/api/admin/mcp", None),
    ("POST", "/api/admin/sources/agents/team/sync", None),
    ("GET", "/api/usage", None),
)
#: The same routes as OpenAPI templates (``test_inventory_matches_the_app``).
E3_TEMPLATES = {
    ("GET", "/api/console/settings"),
    ("PATCH", "/api/console/settings"),
    ("GET", "/api/admin/models"),
    ("PATCH", "/api/admin/capabilities/{model_id}"),
    ("POST", "/api/admin/quota/clear"),
    ("GET", "/api/admin/agents"),
    ("GET", "/api/admin/sources"),
    ("GET", "/api/admin/skills"),
    ("GET", "/api/admin/mcp"),
    ("POST", "/api/admin/sources/{kind}/{name}/sync"),
    ("GET", "/api/usage"),
}
MUTATIONS = tuple(r for r in E3_ROUTES if r[0] != "GET")
IDS = [f"{m} {p}" for m, p, _ in E3_ROUTES]
MUTATION_IDS = [f"{m} {p}" for m, p, _ in MUTATIONS]
BASE = f"http://127.0.0.1:{PORT}"
#: A marker no real file name contains; every hostile id carries it.
MARK = "zqPATHmark"
HOSTILE_IDS = {
    "dotdot": f"..%2F..%2F{MARK}",
    "dotdot-raw-segment": f"..{MARK}..",
    "absolute": f"%2Ftmp%2F{MARK}",
    "nul": f"{MARK}%00",
    "nul-suffix-known": "claude-haiku%00",
    "backslash": f"..%5C..%5C{MARK}",
    "long-300": MARK + "x" * 290,
}


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(availability, "_ollama_models", lambda *a, **k: set())
    monkeypatch.setattr(availability, "_probe_url", lambda *a, **k: False)
    quota_mod.clear()
    yield
    quota_mod.clear()


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    root.mkdir()
    init_project(root)
    return root


@pytest.fixture
async def app(project: Path) -> Any:
    application = create_app(project, token=TOKEN, port=PORT, console=console_context(project))
    yield application
    await close_console(application)


def _client(app: Any) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=BASE)


@contextlib.asynccontextmanager
async def _authed(app: Any) -> AsyncIterator[httpx.AsyncClient]:
    async with _client(app) as client:
        await sign_in(client, TOKEN)
        yield client


def _route_table(routes: Any, prefix: str = "") -> Iterator[tuple[str, set[str]]]:
    """What: ``(path, methods)`` for every route the app serves, descending into
    included routers (FastAPI 0.165 keeps them as ``_IncludedRouter``); a route
    without methods (a websocket, a mount) reads ``{"OTHER"}``."""
    for route in routes:
        inner = getattr(route, "original_router", None)
        if inner is not None:
            yield from _route_table(inner.routes, prefix + route.include_context.prefix)
        else:
            methods = set(getattr(route, "methods", None) or {"OTHER"}) - {"HEAD"}
            yield prefix + str(getattr(route, "path", "")), methods


def test_inventory_matches_the_app(project: Path) -> None:
    """Why: a new e3-area route without a row here would escape every test below.
    What: reads the router table (``app.routes``), so a route hidden from
    OpenAPI (``include_in_schema=False``) or the bare prefix itself is pinned
    too (critique #11)."""
    app = create_app(project, token="t", port=PORT, static_dir=project)
    prefixes = ("/api/admin", "/api/console", "/api/usage")
    found = {
        (method, path)
        for path, methods in _route_table(app.routes)
        if any(path == p or path.startswith(p + "/") for p in prefixes)
        for method in methods
    }
    assert found == E3_TEMPLATES
    assert len(E3_ROUTES) == len(E3_TEMPLATES) == 11


# --- (1) 401 without the cookie, (2) 403 Host / Origin, (3) 413 -------------------


@pytest.mark.parametrize(("method", "path", "body"), E3_ROUTES, ids=IDS)
async def test_no_cookie_is_401(app: Any, method: str, path: str, body: Any) -> None:
    async with _client(app) as client:
        resp = await client.request(method, path, json=body, headers={"Origin": BASE})
    assert (resp.status_code, resp.json()["error"]) == (401, "unauthorized")


@pytest.mark.parametrize(("method", "path", "body"), E3_ROUTES, ids=IDS)
@pytest.mark.parametrize(
    "host", ["evil.example", f"evil.example:{PORT}", f"127.0.0.1:{PORT + 1}", "localhost"]
)
async def test_foreign_host_is_403(app: Any, method: str, path: str, body: Any, host: str) -> None:
    """DNS rebinding: a Host other than this console's loopback address."""
    async with _authed(app) as client:
        resp = await client.request(method, path, json=body, headers={"Host": host})
    assert (resp.status_code, resp.json()["error"]) == (403, "forbidden_host")


@pytest.mark.parametrize(("method", "path", "body"), MUTATIONS, ids=MUTATION_IDS)
@pytest.mark.parametrize(
    "origin",
    [
        "https://evil.example",
        f"http://127.0.0.1:{PORT + 1}",
        f"http://localhost:{PORT + 1}",
        "null",
    ],
)
async def test_foreign_origin_on_a_mutation_is_403(
    app: Any, method: str, path: str, body: Any, origin: str
) -> None:
    """CSRF: even with the cookie, a mutation from another origin is refused
    before the route runs (the project directory is not touched)."""
    state = app.state.project_root / ".open-maestro"
    before = sorted(p.name for p in state.iterdir())
    async with _authed(app) as client:
        resp = await client.request(method, path, json=body, headers={"Origin": origin})
    assert (resp.status_code, resp.json()["error"]) == (403, "forbidden_origin")
    assert sorted(p.name for p in state.iterdir()) == before


@pytest.mark.parametrize(("method", "path", "body"), MUTATIONS, ids=MUTATION_IDS)
async def test_a_body_over_64_kib_is_413(app: Any, method: str, path: str, body: Any) -> None:
    headers = {"Origin": BASE, "Content-Type": "application/json", "If-Match": '"x"'}
    async with _authed(app) as client:
        over = await client.request(
            method, path, content=b" " * (MAX_BODY_BYTES + 1), headers=headers
        )
    assert (over.status_code, over.json()["error"]) == (413, "payload_too_large")


@pytest.mark.parametrize(("method", "path", "body"), MUTATIONS, ids=MUTATION_IDS)
async def test_a_chunked_body_without_a_length_is_413(
    app: Any, method: str, path: str, body: Any
) -> None:
    """The guard refuses a body it cannot size up front (no Content-Length)."""

    async def chunks() -> AsyncIterator[bytes]:
        yield b"{}"

    headers = {"Origin": BASE, "Content-Type": "application/json", "If-Match": '"x"'}
    async with _authed(app) as client:
        resp = await client.request(method, path, content=chunks(), headers=headers)
    assert "content-length" not in {k.lower() for k in resp.request.headers}
    assert (resp.status_code, resp.json()["error"]) == (413, "payload_too_large")


@pytest.mark.parametrize(("method", "path", "body"), MUTATIONS, ids=MUTATION_IDS)
async def test_a_mutation_without_origin_needs_the_session_header(
    app: Any, method: str, path: str, body: Any
) -> None:
    """Scan V4-13 (Medium, carried CS-01), fixed by MAE-179 (#129): a valid
    cookie with no ``Origin`` and no ``X-Maestro-Session`` (a cookie replayed by
    another local process) is refused 401 ``session_mismatch``; with the secret
    and no ``Origin`` the mutation reaches the route, as the AC allows."""
    headers = {"If-Match": '"x"'}
    async with _authed(app) as client:
        secret = client.headers.pop(SESSION_HEADER)
        replay = await client.request(method, path, json=body, headers=headers)
        assert (replay.status_code, replay.json()["error"]) == (401, "session_mismatch")
        owner = await client.request(
            method, path, json=body, headers={**headers, SESSION_HEADER: secret}
        )
    assert owner.status_code not in (401, 403, 413), owner.text


# --- (6) path ids are registry keys, never file paths -------------------------------


@pytest.fixture
def fs_spy(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Why: proves a hostile id never reaches the filesystem.
    What: records every path given to ``open``, ``os.open``, ``os.stat`` and
    ``os.lstat`` (pass-through)."""
    seen: list[str] = []

    def wrap(fn: Any) -> Any:
        def spy(path: Any, *args: Any, **kwargs: Any) -> Any:
            seen.append(os.fsdecode(path) if isinstance(path, str | bytes | os.PathLike) else "")
            return fn(path, *args, **kwargs)

        return spy

    monkeypatch.setattr(builtins, "open", wrap(builtins.open))
    for name in ("open", "stat", "lstat"):
        monkeypatch.setattr(os, name, wrap(getattr(os, name)))
    return seen


@pytest.mark.parametrize("hostile", list(HOSTILE_IDS.values()), ids=list(HOSTILE_IDS))
async def test_a_hostile_model_id_is_never_a_path(
    app: Any, fs_spy: list[str], hostile: str
) -> None:
    async with _authed(app) as client:
        etag = (await client.get("/api/admin/models")).json()["project_file"]["etag"]
        fs_spy.clear()
        resp = await client.patch(
            f"/api/admin/capabilities/{hostile}",
            json={"relative_cost": 2.0},
            headers={"Origin": BASE, "If-Match": f'"{etag}"'},
        )
    assert resp.status_code in (404, 405, 422), resp.text
    assert [p for p in fs_spy if MARK in p or "\x00" in p] == []
    if resp.json().get("error") == "unknown_model":  # the route ran: the spy saw its reads
        assert any(p.endswith("capabilities.yaml") for p in fs_spy)


@pytest.mark.parametrize("hostile", list(HOSTILE_IDS.values()), ids=list(HOSTILE_IDS))
@pytest.mark.parametrize("where", ["kind", "name"])
async def test_a_hostile_source_id_is_never_a_path(
    app: Any, fs_spy: list[str], hostile: str, where: str
) -> None:
    kind, name = (hostile, "team") if where == "kind" else ("agents", hostile)
    async with _authed(app) as client:
        fs_spy.clear()
        resp = await client.post(f"/api/admin/sources/{kind}/{name}/sync", headers={"Origin": BASE})
    assert resp.status_code in (404, 405), resp.text
    assert len(resp.content) < 1024  # an echoed id is cut (kind[:64])
    assert [p for p in fs_spy if MARK in p or "\x00" in p] == []
    assert not (Path.home() / ".open-maestro" / "sources").exists()
    if resp.status_code == 404 and resp.json().get("error") == "unknown_source":
        assert any(p.endswith("sources.yaml") for p in fs_spy)  # the route ran: the spy saw it


# --- (7) If-Match on every PATCH ------------------------------------------------------

PATCHES = {
    "settings": ("/api/console/settings", {"default_model": "claude-haiku"}, None),
    "capability": ("/api/admin/capabilities/claude-haiku", {"relative_cost": 2.5}, "project_file"),
}


async def _etag_of(client: httpx.AsyncClient, kind: str) -> str:
    if kind == "settings":
        value: str = (await client.get("/api/console/settings")).json()["etag"]
    else:
        value = (await client.get("/api/admin/models")).json()["project_file"]["etag"]
    return value


@pytest.mark.parametrize("kind", sorted(PATCHES))
@pytest.mark.parametrize(
    "if_match", [None, "", '""', "  "], ids=["absent", "empty", "quotes", "ws"]
)
async def test_every_patch_needs_if_match(app: Any, kind: str, if_match: str | None) -> None:
    url, body, _ = PATCHES[kind]
    headers = {"Origin": BASE} | ({"If-Match": if_match} if if_match is not None else {})
    state = app.state.project_root / ".open-maestro"
    before = sorted(p.name for p in state.iterdir())
    async with _authed(app) as client:
        resp = await client.patch(url, json=body, headers=headers)
    assert (resp.status_code, resp.json()["error"]) == (428, "precondition_required")
    assert sorted(p.name for p in state.iterdir()) == before


@pytest.mark.parametrize("kind", sorted(PATCHES))
async def test_every_patch_refuses_a_stale_tag_with_typed_drift(app: Any, kind: str) -> None:
    url, body, _ = PATCHES[kind]
    async with _authed(app) as client:
        tag = await _etag_of(client, kind)
        target = (
            app.state.project_root
            / ".open-maestro"
            / ("console.yaml" if kind == "settings" else "capabilities.yaml")
        )
        target.write_text("# changed by hand\n" if kind == "capability" else "version: 1\n")
        resp = await client.patch(url, json=body, headers={"Origin": BASE, "If-Match": f'"{tag}"'})
    assert (resp.status_code, resp.json()["error"]) == (409, "drift")
    assert target.read_text() in ("# changed by hand\n", "version: 1\n")


# --- (8) safe_write invariants from the route -----------------------------------------


def _tree(*roots: Path) -> dict[str, bytes]:
    out: dict[str, bytes] = {}
    for root in roots:
        for path in root.rglob("*"):
            if path.is_file() and not path.is_symlink():
                out[str(path)] = path.read_bytes()
    return out


@pytest.mark.parametrize("kind", sorted(PATCHES))
async def test_a_write_lands_only_in_the_project_state_dir(
    app: Any, tmp_path: Path, kind: str
) -> None:
    url, body, _ = PATCHES[kind]
    root: Path = app.state.project_root
    state = root / ".open-maestro"
    (state / ".gitignore").unlink(missing_ok=True)
    before = _tree(tmp_path, Path.home())
    async with _authed(app) as client:
        tag = await _etag_of(client, kind)
        resp = await client.patch(url, json=body, headers={"Origin": BASE, "If-Match": f'"{tag}"'})
    assert resp.status_code == 200, resp.text
    after = _tree(tmp_path, Path.home())
    changed = {p for p in after.keys() | before.keys() if after.get(p) != before.get(p)}
    assert changed, "the write changed nothing"
    assert all(Path(p).parent == state for p in changed), sorted(changed)
    assert (state / ".gitignore").is_file()  # written before the file (ensure_state_gitignore)


@pytest.mark.parametrize("kind", sorted(PATCHES))
async def test_a_symlinked_target_is_refused(app: Any, tmp_path: Path, kind: str) -> None:
    url, body, _ = PATCHES[kind]
    state: Path = app.state.project_root / ".open-maestro"
    outside = tmp_path / "outside.yaml"
    outside.write_text("models: {}\n" if kind == "capability" else "version: 1\n")
    name = "console.yaml" if kind == "settings" else "capabilities.yaml"
    (state / name).unlink(missing_ok=True)
    (state / name).symlink_to(outside)
    original = outside.read_bytes()
    async with _authed(app) as client:
        resp = await client.patch(url, json=body, headers={"Origin": BASE, "If-Match": '"x"'})
    assert (resp.status_code, resp.json()["error"]) == (409, "symlink_refused"), resp.text
    assert outside.read_bytes() == original
    assert (state / name).is_symlink()


@pytest.mark.parametrize("kind", sorted(PATCHES))
async def test_a_tracked_file_needs_confirm_tracked(app: Any, kind: str) -> None:
    url, body, _ = PATCHES[kind]
    root: Path = app.state.project_root
    name = "console.yaml" if kind == "settings" else "capabilities.yaml"
    target = root / ".open-maestro" / name
    target.write_text("version: 1\n" if kind == "settings" else "models: {}\n")
    git = ["git", "-c", "user.email=t@e", "-c", "user.name=T"]
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run([*git, "-C", str(root), "add", "-f", str(target)], check=True)
    subprocess.run([*git, "-C", str(root), "commit", "-qm", "track"], check=True)
    original = target.read_bytes()
    async with _authed(app) as client:
        tag = await _etag_of(client, kind)
        headers = {"Origin": BASE, "If-Match": f'"{tag}"'}
        refused = await client.patch(url, json=body, headers=headers)
        assert (refused.status_code, refused.json()["error"]) == (409, "tracked_by_git")
        assert target.read_bytes() == original
        confirmed = await client.patch(url, json={**body, "confirm_tracked": True}, headers=headers)
    assert confirmed.status_code == 200, confirmed.text
    assert target.read_bytes() != original


async def test_a_malformed_mcp_file_keeps_the_mcp_view_up(project: Path) -> None:
    """Scan V4-04: ``{"mcpServers": 5}`` made GET /api/admin/mcp a 500."""
    path = project / ".open-maestro" / "mcp.json"
    path.write_text('{"mcpServers": 5}', encoding="utf-8")
    ctx = console_context(project)
    ctx.mcp_config_path = path
    application = create_app(project, token=TOKEN, port=PORT, console=ctx)
    try:
        async with _authed(application) as client:
            resp = await client.get("/api/admin/mcp")
    finally:
        await close_console(application)
    assert resp.status_code == 200, resp.text
    assert resp.json()["servers"] == []
    assert resp.json()["config_error"]["message"] == SERVERS_NOT_AN_OBJECT
