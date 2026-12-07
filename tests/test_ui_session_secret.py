"""Per-session secret and SSE tickets (MAE-179, e1 scan CS-01, e3 S7).

The session cookie is scoped by host only, so the browser also sends it to
every other 127.0.0.1 port. These tests prove that the cookie alone opens
nothing: every guarded ``/api/*`` route needs the ``X-Maestro-Session`` secret
from ``POST /api/auth`` (401 ``session_mismatch``), ``GET /api/events`` takes a
single-use, short-lived, session-bound ticket instead, and the Host/Origin
checks and the launch-token recovery behave as before.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

pytest.importorskip("fastapi")

import httpx  # noqa: E402
from console_session import sign_in  # noqa: E402

from open_maestro.ui.app import create_app  # noqa: E402
from open_maestro.ui.auth import (  # noqa: E402
    SESSION_HEADER,
    TICKET_TTL_SECONDS,
    AuthState,
    cookie_name,
)

TOKEN = "s7-token"
PORT = 8781
BASE = f"http://127.0.0.1:{PORT}"
PUBLIC = {"/api/auth", "/api/health"}


def _app(tmp_path: Path, name: str = "proj") -> object:
    """Why/What: a console app without turn support (run routes answer 503).
    Test: used by every test below."""
    root = tmp_path / name
    root.mkdir(exist_ok=True)
    return create_app(root, token=TOKEN, port=PORT, static_dir=tmp_path / "static")


def _client(app: object) -> httpx.AsyncClient:
    """Why/What: an in-process client whose Host matches the console. Test: fixture."""
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=BASE)  # type: ignore[arg-type]


@pytest.fixture
async def pair(tmp_path: Path) -> AsyncIterator[tuple[httpx.AsyncClient, httpx.AsyncClient, str]]:
    """Why: the attack is a replay of the cookie alone, by a process that never saw the page.
    What: (signed-in client, client holding only the same cookie, the secret)."""
    app = _app(tmp_path)
    async with _client(app) as owner, _client(app) as replay:
        secret = await sign_in(owner, TOKEN)
        replay.cookies.set(cookie_name(PORT), owner.cookies[cookie_name(PORT)])
        yield owner, replay, secret


def _guarded_routes() -> list[tuple[str, str]]:
    """Why: the AC says *every* ``/api/*`` route except health and auth; the
    router table is the inventory, so a new route is covered automatically.
    What: (method, concrete path) for each operation in the OpenAPI document
    (FastAPI nests included routers, so ``app.routes`` is not flat), path
    params filled in, plus the document itself."""
    app = create_app(Path("."), token=TOKEN, port=PORT, static_dir=Path("static"))
    out = {("GET", "/api/openapi.json")}
    for template, operations in app.openapi()["paths"].items():  # type: ignore[attr-defined]
        if template in PUBLIC:
            continue
        path = re.sub(r"\{[^}]+\}", "x", template)
        out.update((method.upper(), path) for method in operations)
    return sorted(out)


GUARDED = _guarded_routes()


def test_the_inventory_covers_the_mutations() -> None:
    methods = {m for m, _ in GUARDED}
    assert {"GET", "POST", "PATCH", "DELETE"} <= methods
    assert ("PATCH", "/api/console/settings") in GUARDED
    assert ("POST", "/api/events/ticket") in GUARDED
    assert len(GUARDED) > 40


async def test_auth_returns_the_secret_and_the_cookie(tmp_path: Path) -> None:
    async with _client(_app(tmp_path)) as c:
        resp = await c.post("/api/auth", json={"token": TOKEN})
        assert resp.status_code == 200
        body = resp.json()
        assert set(body) == {"session_secret"} and len(body["session_secret"]) >= 32
        assert resp.headers["cache-control"] == "no-store"
        assert c.cookies[cookie_name(PORT)] != body["session_secret"]
        project = await c.get("/api/project", headers={SESSION_HEADER: body["session_secret"]})
        assert project.status_code == 200


@pytest.mark.parametrize(("method", "path"), GUARDED)
async def test_the_cookie_alone_is_refused_on_every_route(
    pair: tuple[httpx.AsyncClient, httpx.AsyncClient, str], method: str, path: str
) -> None:
    """MAE-179 AC: a cookie-only replay answers 401 on every guarded route, with
    or without a matching Origin (a plain process sends none)."""
    _, replay, _ = pair
    body = {} if method in {"POST", "PATCH", "PUT", "DELETE"} else None
    for headers in ({}, {"Origin": BASE}):
        resp = await replay.request(method, path, json=body, headers=headers)
        assert resp.status_code == 401, (method, path, resp.text)
        assert resp.json()["error"] == "session_mismatch"


async def test_the_owner_passes_the_guard_on_a_mutation(
    pair: tuple[httpx.AsyncClient, httpx.AsyncClient, str],
) -> None:
    """With the header the request reaches the route (its own 428/503 answer,
    not the guard's 401), with or without Origin."""
    owner, _, _ = pair
    for headers in ({}, {"Origin": BASE}):
        resp = await owner.patch(
            "/api/console/settings", json={"default_model": None}, headers=headers
        )
        assert resp.status_code not in (401, 403), resp.text
        assert resp.json()["error"] != "session_mismatch"


@pytest.mark.parametrize("bad", ["", "wrong", "x" * 43])
async def test_a_wrong_secret_is_refused(
    pair: tuple[httpx.AsyncClient, httpx.AsyncClient, str], bad: str
) -> None:
    _, replay, _ = pair
    for method, path in (("GET", "/api/project"), ("POST", "/api/session/reset")):
        resp = await replay.request(method, path, headers={SESSION_HEADER: bad})
        assert resp.status_code == 401 and resp.json()["error"] == "session_mismatch"


async def test_the_secret_of_another_session_does_not_match(tmp_path: Path) -> None:
    """Two sessions of one console (two browsers): A's cookie with B's secret fails."""
    app = _app(tmp_path)
    auth: AuthState = app.state.auth  # type: ignore[attr-defined]
    async with _client(app) as a:
        await sign_in(a, TOKEN)
        _, other_secret = auth.new_session()
        resp = await a.get("/api/project", headers={SESSION_HEADER: other_secret})
        assert resp.status_code == 401 and resp.json()["error"] == "session_mismatch"


async def test_a_secret_from_another_console_instance_is_refused(tmp_path: Path) -> None:
    """Two consoles (same port, e.g. a restart): neither's cookie+secret opens the other."""
    first, second = _app(tmp_path, "one"), _app(tmp_path, "two")
    async with _client(first) as a, _client(second) as b:
        secret_a, secret_b = await sign_in(a, TOKEN), await sign_in(b, TOKEN)
        assert secret_a != secret_b
        assert (await a.get("/api/project")).status_code == 200
        mixed = await a.get("/api/project", headers={SESSION_HEADER: secret_b})
        assert mixed.status_code == 401 and mixed.json()["error"] == "session_mismatch"
        b.cookies.set(cookie_name(PORT), a.cookies[cookie_name(PORT)])
        foreign = await b.get("/api/project")
        assert foreign.status_code == 401 and foreign.json()["error"] == "unauthorized"


async def test_public_routes_need_neither_cookie_nor_secret(tmp_path: Path) -> None:
    async with _client(_app(tmp_path)) as c:
        assert (await c.get("/api/health")).status_code == 200
        assert (await c.post("/api/auth", json={"token": "wrong"})).json()["error"] == "bad_token"
        assert (await c.get("/api/project")).json()["error"] == "unauthorized"  # no cookie first


async def test_host_and_origin_checks_still_come_first(
    pair: tuple[httpx.AsyncClient, httpx.AsyncClient, str],
) -> None:
    owner, _, _ = pair
    host = await owner.get("/api/project", headers={"Host": f"127.0.0.1:{PORT + 1}"})
    assert host.status_code == 403 and host.json()["error"] == "forbidden_host"
    origin = await owner.post(
        "/api/session/reset", headers={"Origin": f"http://127.0.0.1:{PORT + 1}"}
    )
    assert origin.status_code == 403 and origin.json()["error"] == "forbidden_origin"


async def test_a_spent_launch_url_still_recovers_the_signed_in_session(
    pair: tuple[httpx.AsyncClient, httpx.AsyncClient, str],
) -> None:
    """MAE-274 recovery: reopening the launch URL spends nothing new and keeps
    the session (the SPA then reuses its stored secret); a replay gets no secret."""
    owner, replay, _ = pair
    again = await owner.post("/api/auth", json={"token": TOKEN})
    assert again.status_code == 401 and again.json()["error"] == "bad_token"
    assert "session_secret" not in again.text
    assert (await owner.get("/api/project")).status_code == 200
    assert (await replay.post("/api/auth", json={"token": TOKEN})).status_code == 401


# --- SSE tickets ------------------------------------------------------------


async def _ticket(client: httpx.AsyncClient) -> str:
    resp = await client.post("/api/events/ticket")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["expires_in"] == TICKET_TTL_SECONDS
    assert resp.headers["cache-control"] == "no-store"
    return str(body["ticket"])


async def test_events_without_a_ticket_or_secret_are_refused(
    pair: tuple[httpx.AsyncClient, httpx.AsyncClient, str],
) -> None:
    _, replay, _ = pair
    resp = await replay.get("/api/events")
    assert resp.status_code == 401 and resp.json()["error"] == "session_mismatch"
    forged = await replay.get("/api/events?ticket=forged&since=0")
    assert forged.status_code == 401


async def test_a_ticket_is_single_use(
    pair: tuple[httpx.AsyncClient, httpx.AsyncClient, str],
) -> None:
    """The first use passes the guard (no console here, so the route answers
    503 instead of streaming); the second is refused."""
    owner, replay, _ = pair
    ticket = await _ticket(owner)
    first = await replay.get(f"/api/events?ticket={ticket}&since=0")
    assert first.status_code == 503 and first.json()["error"] == "console_unavailable"
    second = await replay.get(f"/api/events?ticket={ticket}")
    assert second.status_code == 401 and second.json()["error"] == "session_mismatch"


@pytest.mark.parametrize(("offset", "status"), [(-1.0, 503), (0.0, 401), (1.0, 401)])
async def test_a_ticket_expires_at_its_ttl(tmp_path: Path, offset: float, status: int) -> None:
    """Critique L-4: with an injected clock a ticket used 1 s before
    ``expires_in`` passes the guard (503 here: no console), at or after it is 401."""
    app = _app(tmp_path)
    now = [1000.0]
    app.state.auth.clock = lambda: now[0]  # type: ignore[attr-defined]
    async with _client(app) as c:
        await sign_in(c, TOKEN)
        ticket = await _ticket(c)
        now[0] += TICKET_TTL_SECONDS + offset
        del c.headers[SESSION_HEADER]
        assert (await c.get(f"/api/events?ticket={ticket}")).status_code == status


async def test_two_requests_racing_on_one_ticket_admit_exactly_one(
    pair: tuple[httpx.AsyncClient, httpx.AsyncClient, str],
) -> None:
    """Critique L-4: redemption must stay atomic under concurrency."""
    owner, replay, _ = pair
    ticket = await _ticket(owner)
    url = f"/api/events?ticket={ticket}"
    results = await asyncio.gather(replay.get(url), replay.get(url))
    assert sorted(r.status_code for r in results) == [401, 503]


async def test_every_ticket_presented_more_than_once_in_a_query_is_spent(
    pair: tuple[httpx.AsyncClient, httpx.AsyncClient, str],
) -> None:
    """Critique L-3: ``?ticket=A&ticket=B`` spends both tickets and opens nothing,
    so no presented ticket stays live."""
    owner, replay, _ = pair
    a, b = await _ticket(owner), await _ticket(owner)
    both = await replay.get(f"/api/events?ticket={a}&ticket={b}")
    assert both.status_code == 401 and both.json()["error"] == "session_mismatch"
    for spent in (a, b):
        assert (await replay.get(f"/api/events?ticket={spent}")).status_code == 401


async def test_a_ticket_is_bound_to_its_session_and_needs_the_secret(tmp_path: Path) -> None:
    app = _app(tmp_path)
    auth: AuthState = app.state.auth  # type: ignore[attr-defined]
    async with _client(app) as a, _client(app) as b:
        await sign_in(a, TOKEN)
        other, _ = auth.new_session()
        b.cookies.set(cookie_name(PORT), other)
        ticket = await _ticket(a)
        assert (await b.get(f"/api/events?ticket={ticket}")).status_code == 401
        # The cookie alone cannot mint one, nor can a wrong secret.
        other_cookie_only = await b.post("/api/events/ticket")
        assert other_cookie_only.json()["error"] == "session_mismatch"
        wrong = await a.post("/api/events/ticket", headers={SESSION_HEADER: "wrong"})
        assert wrong.status_code == 401


async def test_a_ticket_only_opens_the_event_stream(
    pair: tuple[httpx.AsyncClient, httpx.AsyncClient, str],
) -> None:
    owner, replay, _ = pair
    ticket = await _ticket(owner)
    assert (await replay.get(f"/api/project?ticket={ticket}")).status_code == 401
    refused = await replay.post(f"/api/events?ticket={ticket}")
    assert refused.status_code == 401 and refused.json()["error"] == "session_mismatch"
    # A POST spends it too: no ticket outlives its first presentation.
    assert (await replay.get(f"/api/events?ticket={ticket}")).status_code == 401
    head = await _ticket(owner)
    assert (await replay.head(f"/api/events?ticket={head}")).status_code == 401


async def test_a_ticket_sent_beside_the_secret_is_spent_too(
    pair: tuple[httpx.AsyncClient, httpx.AsyncClient, str],
) -> None:
    owner, replay, _ = pair
    ticket = await _ticket(owner)
    assert (await owner.get(f"/api/events?ticket={ticket}")).status_code == 503  # via the secret
    assert (await replay.get(f"/api/events?ticket={ticket}")).status_code == 401


@pytest.mark.parametrize("method", ["HEAD", "OPTIONS"])
@pytest.mark.parametrize("path", ["/api/project", "/api/console/settings", "/api/events"])
async def test_methods_outside_the_document_are_refused_too(
    pair: tuple[httpx.AsyncClient, httpx.AsyncClient, str], method: str, path: str
) -> None:
    _, replay, _ = pair
    assert (await replay.request(method, path)).status_code == 401


def test_ticket_store_is_bounded_and_prunes_expired() -> None:
    now = [0.0]
    auth = AuthState(token=TOKEN, port=PORT, clock=lambda: now[0])
    session, _ = auth.new_session()
    first = auth.issue_ticket(session)
    for _ in range(300):
        auth.issue_ticket(session)
    assert len(auth._tickets) == 256
    assert not auth.redeem_ticket(first, session)  # evicted oldest
    now[0] = TICKET_TTL_SECONDS + 1.0
    auth.issue_ticket(session)
    assert len(auth._tickets) == 1


def test_the_console_server_never_writes_an_access_log() -> None:
    """Tickets travel in the query string; uvicorn's access log is the only
    place that would print it, and the console turns it off."""
    from open_maestro.ui.launch import _build_server

    server = _build_server(create_app(Path("."), token=TOKEN, port=PORT, static_dir=Path("s")))
    assert server.config.access_log is False
