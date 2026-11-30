"""Console server app: auth, Host/Origin checks, project and milestone reads,
static SPA / fallback page (MAE-117, MAE-118, MAE-131; design §7.10, §7.11)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import pytest

pytest.importorskip("fastapi")

import httpx  # noqa: E402

from open_maestro.milestones.store import MilestoneStore  # noqa: E402
from open_maestro.turns.lock import RunLock  # noqa: E402
from open_maestro.ui.app import create_app  # noqa: E402
from open_maestro.ui.auth import cookie_name  # noqa: E402

TOKEN = "test-token-abc"
PORT = 8765
BASE = f"http://127.0.0.1:{PORT}"


def _client(project: Path, static_dir: Path) -> httpx.AsyncClient:
    """Why/What: an in-process client whose Host header matches the app's port.
    Test: used by every test below."""
    app = create_app(project, token=TOKEN, port=PORT, static_dir=static_dir)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=BASE)


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """Why/What: an empty project directory (no .open-maestro). Test: fixture."""
    root = tmp_path / "proj"
    root.mkdir()
    return root


@pytest.fixture
def static_dir(tmp_path: Path) -> Path:
    """Why/What: a static dir with no SPA build in it. Test: fixture."""
    return tmp_path / "static"


@pytest.fixture
async def client(project: Path, static_dir: Path) -> AsyncIterator[httpx.AsyncClient]:
    """Why/What: unauthenticated client. Test: fixture."""
    async with _client(project, static_dir) as c:
        yield c


@pytest.fixture
async def authed(client: httpx.AsyncClient) -> httpx.AsyncClient:
    """Why/What: client after the token -> cookie exchange. Test: fixture."""
    resp = await client.post("/api/auth", json={"token": TOKEN})
    assert resp.status_code == 204
    return client


async def test_health_needs_no_auth(client: httpx.AsyncClient) -> None:
    resp = await client.get("/api/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert isinstance(body["version"], str)


async def test_project_without_cookie_is_401(client: httpx.AsyncClient) -> None:
    resp = await client.get("/api/project")
    assert resp.status_code == 401
    assert resp.json()["error"] == "unauthorized"


async def test_unknown_api_path_without_cookie_is_401(client: httpx.AsyncClient) -> None:
    assert (await client.get("/api/nope")).status_code == 401


async def test_auth_with_wrong_token_is_401(client: httpx.AsyncClient) -> None:
    resp = await client.post("/api/auth", json={"token": "wrong"})
    assert resp.status_code == 401
    assert resp.json()["error"] == "bad_token"
    assert "set-cookie" not in resp.headers
    assert (await client.get("/api/project")).status_code == 401


async def test_auth_with_malformed_body_is_401(client: httpx.AsyncClient) -> None:
    resp = await client.post("/api/auth", content=b"not json")
    assert resp.status_code == 401


async def test_auth_with_right_token_sets_strict_httponly_cookie(
    client: httpx.AsyncClient,
) -> None:
    resp = await client.post("/api/auth", json={"token": TOKEN})
    assert resp.status_code == 204
    cookie = resp.headers["set-cookie"]
    assert cookie.startswith(f"{cookie_name(PORT)}=")
    lowered = cookie.lower()
    assert "httponly" in lowered
    assert "samesite=strict" in lowered
    assert "path=/" in lowered
    # The cookie is a fresh session id, never the token itself.
    assert TOKEN not in cookie
    assert (await client.get("/api/project")).status_code == 200


async def test_token_is_single_use(client: httpx.AsyncClient) -> None:
    """Why: design §7.10 calls the launch token one-time; a token that leaks
    after the browser used it (shell history, screen share) must be worthless.
    What: the first exchange -> 204; a second exchange with the same token ->
    401 bad_token and no new cookie; the first session keeps working."""
    first = await client.post("/api/auth", json={"token": TOKEN})
    assert first.status_code == 204
    second = await client.post("/api/auth", json={"token": TOKEN})
    assert second.status_code == 401
    assert second.json()["error"] == "bad_token"
    assert "set-cookie" not in second.headers
    assert (await client.get("/api/project")).status_code == 200


async def test_spent_token_from_a_fresh_client_gets_no_session(
    project: Path, static_dir: Path
) -> None:
    """Why: the replay a single-use token prevents comes from a different
    browser/client that has no cookie yet.
    What: client A exchanges; client B (same app, no cookies) replays the token
    -> 401 and B still cannot read /api/project; A still can."""
    app = create_app(project, token=TOKEN, port=PORT, static_dir=static_dir)
    transport = httpx.ASGITransport(app=app)
    async with (
        httpx.AsyncClient(transport=transport, base_url=BASE) as a,
        httpx.AsyncClient(transport=transport, base_url=BASE) as b,
    ):
        assert (await a.post("/api/auth", json={"token": TOKEN})).status_code == 204
        replay = await b.post("/api/auth", json={"token": TOKEN})
        assert replay.status_code == 401
        assert "relaunch" in replay.json()["detail"].lower()
        assert (await b.get("/api/project")).status_code == 401
        assert (await a.get("/api/project")).status_code == 200


async def test_wrong_token_does_not_spend_the_real_one(client: httpx.AsyncClient) -> None:
    """Why: a failed guess must not burn the launch token (that would let any
    local page lock the operator out). What: wrong -> 401, then right -> 204."""
    assert (await client.post("/api/auth", json={"token": "wrong"})).status_code == 401
    assert (await client.post("/api/auth", json={"token": TOKEN})).status_code == 204


async def test_forged_cookie_is_401(client: httpx.AsyncClient) -> None:
    client.cookies.set(cookie_name(PORT), TOKEN)
    assert (await client.get("/api/project")).status_code == 401


async def test_no_cors_headers(authed: httpx.AsyncClient) -> None:
    resp = await authed.get("/api/project", headers={"Origin": "http://evil.example"})
    assert resp.status_code == 200
    assert not any(h.lower().startswith("access-control-") for h in resp.headers)


@pytest.mark.parametrize("host", ["evil.example:1", f"evil.example:{PORT}", "127.0.0.1:1"])
async def test_foreign_host_is_403(authed: httpx.AsyncClient, host: str) -> None:
    resp = await authed.get("/api/project", headers={"Host": host})
    assert resp.status_code == 403
    assert resp.json()["error"] == "forbidden_host"
    # Even unauthenticated and static paths are refused (DNS rebinding).
    assert (await authed.get("/api/health", headers={"Host": host})).status_code == 403
    assert (await authed.get("/", headers={"Host": host})).status_code == 403


async def test_localhost_host_is_allowed(client: httpx.AsyncClient) -> None:
    resp = await client.get("/api/health", headers={"Host": f"localhost:{PORT}"})
    assert resp.status_code == 200


@pytest.mark.parametrize("origin", ["http://evil.example", "null", f"http://127.0.0.1:{PORT + 1}"])
async def test_mismatched_origin_on_post_is_403(client: httpx.AsyncClient, origin: str) -> None:
    resp = await client.post("/api/auth", json={"token": TOKEN}, headers={"Origin": origin})
    assert resp.status_code == 403
    assert resp.json()["error"] == "forbidden_origin"
    assert "set-cookie" not in resp.headers


@pytest.mark.parametrize("origin", [BASE, f"http://localhost:{PORT}"])
async def test_matching_origin_on_post_is_allowed(client: httpx.AsyncClient, origin: str) -> None:
    resp = await client.post("/api/auth", json={"token": TOKEN}, headers={"Origin": origin})
    assert resp.status_code == 204


async def test_milestones_on_empty_project_is_404_and_creates_nothing(
    authed: httpx.AsyncClient, project: Path
) -> None:
    resp = await authed.get("/api/milestones")
    assert resp.status_code == 404
    body = resp.json()
    assert body["code"] == "not_initialized"
    assert body["error"] == "not_initialized"
    assert body["path"] == str(project / ".open-maestro" / "milestones.yaml")
    assert list(project.iterdir()) == []


async def test_milestones_on_initialised_project_returns_plan_with_summary(
    authed: httpx.AsyncClient, project: Path
) -> None:
    plan = MilestoneStore(project).load()  # writes the default template
    resp = await authed.get("/api/milestones")
    assert resp.status_code == 200
    body = resp.json()
    assert body["project_id"] == plan.project_id
    assert body["summary"]["overall_completion"] == plan.summary.overall_completion
    assert "current_milestone_ids" in body["summary"]
    assert [e["id"] for e in body["epics"]] == [e.id for e in plan.epics]


async def test_milestones_unreadable_plan_is_json_error(
    authed: httpx.AsyncClient, project: Path
) -> None:
    state = project / ".open-maestro"
    state.mkdir()
    (state / "milestones.yaml").write_text("schema_version: '1.0'\nmilestones: []\n")
    resp = await authed.get("/api/milestones")
    assert resp.status_code == 500
    assert resp.json()["error"] == "plan_unreadable"


async def test_project_on_empty_project(authed: httpx.AsyncClient, project: Path) -> None:
    body = (await authed.get("/api/project")).json()
    assert body["name"] == "proj"
    assert body["path"] == str(project)
    assert body["initialized"] is False
    assert body["lock"] is None
    assert isinstance(body["version"], str)
    assert list(project.iterdir()) == []


async def test_project_reports_initialised(authed: httpx.AsyncClient, project: Path) -> None:
    MilestoneStore(project).load()
    assert (await authed.get("/api/project")).json()["initialized"] is True


async def test_project_reports_held_lock(authed: httpx.AsyncClient, project: Path) -> None:
    with RunLock(project).acquire("cli", "run-1") as handle:
        lock = (await authed.get("/api/project")).json()["lock"]
        assert lock["held"] is True
        assert lock["pid"] == handle.holder.pid
        assert lock["surface"] == "cli"
        assert lock["run_id"] == "run-1"
        assert lock["started"] == handle.holder.started
    assert (await authed.get("/api/project")).json()["lock"] is None


async def test_project_reports_stale_lock_as_not_held(
    authed: httpx.AsyncClient, project: Path
) -> None:
    state = project / ".open-maestro"
    state.mkdir()
    (state / "run.lock").write_text("garbage")
    lock = (await authed.get("/api/project")).json()["lock"]
    assert lock["held"] is False
    assert lock["pid"] is None
    assert (state / "run.lock").exists()  # read-only: never reclaimed by a GET


async def test_fallback_page_when_spa_not_built(client: httpx.AsyncClient) -> None:
    for path in ("/", "/milestones/deep/link"):
        resp = await client.get(path)
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/html")
        for link in ("/api/health", "/api/project", "/api/milestones"):
            assert f'href="{link}"' in resp.text
        assert "not built" in resp.text


async def test_spa_served_when_built(project: Path, static_dir: Path) -> None:
    (static_dir / "assets").mkdir(parents=True)
    (static_dir / "index.html").write_text("<!doctype html><div id=root>SPA</div>")
    (static_dir / "assets" / "app.js").write_text("console.log(1)")
    (project.parent / "secret.txt").write_text("nope")
    async with _client(project, static_dir) as c:
        root = await c.get("/")
        assert root.status_code == 200 and "SPA" in root.text
        asset = await c.get("/assets/app.js")
        assert asset.status_code == 200 and asset.text == "console.log(1)"
        deep = await c.get("/runs/abc")  # history-API route -> index.html
        assert deep.status_code == 200 and "SPA" in deep.text
        traversal = await c.get("/%2e%2e/secret.txt")
        assert "nope" not in traversal.text
        api404 = await c.post("/api/auth", json={"token": TOKEN})
        assert api404.status_code == 204
        unknown = await c.get("/api/does-not-exist")
        assert unknown.status_code == 404
        assert unknown.json()["error"] == "not_found"


@pytest.mark.parametrize("method", ["HEAD", "OPTIONS", "DELETE"])
async def test_other_methods_on_api_need_the_cookie(client: httpx.AsyncClient, method: str) -> None:
    resp = await client.request(method, "/api/project")
    assert resp.status_code == 401


@pytest.mark.parametrize("path", ["//api/project", "/API/project", "/api/project/"])
async def test_api_path_variants_never_leak_data(client: httpx.AsyncClient, path: str) -> None:
    """Why: the guard and the router must agree on what an API path is."""
    resp = await client.get(path)
    assert resp.status_code in (200, 401, 404)
    assert '"initialized"' not in resp.text


async def test_guard_uses_route_path_under_root_path(project: Path, static_dir: Path) -> None:
    """Why: with a root_path (a mount or proxy prefix) the router strips it; the
    guard must judge the same path or /x/api/project would skip the cookie check.
    What: raw ASGI scope with root_path="/x" -> 401, not the project JSON."""
    app = create_app(project, token=TOKEN, port=PORT, static_dir=static_dir)
    transport = httpx.ASGITransport(app=app, root_path="/x")
    async with httpx.AsyncClient(transport=transport, base_url=BASE) as c:
        resp = await c.get("/x/api/project")
    assert resp.status_code == 401


async def test_symlink_out_of_static_dir_is_not_served(
    project: Path, static_dir: Path, tmp_path: Path
) -> None:
    static_dir.mkdir()
    (static_dir / "index.html").write_text("SPA")
    secret = tmp_path / "secret.txt"
    secret.write_text("nope")
    (static_dir / "leak.txt").symlink_to(secret)
    async with _client(project, static_dir) as c:
        resp = await c.get("/leak.txt")
    assert resp.text == "SPA"
