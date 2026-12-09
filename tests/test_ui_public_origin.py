"""Demo-only public origin for the console (h1 H1, MAE-307; DN-h1.1, DN-h1.2, DN-h1.3).

``--ui-public-origin https://<host>`` adds exactly one https origin to the
guard's Host/Origin allowlists (loopback stays), sets ``Secure`` on the session
cookie, is refused without ``--demo``, and its environment fallback is read only
under ``--demo``.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from open_maestro import cli
from open_maestro.ui.launch import PUBLIC_ORIGIN_ENV, parse_public_origin, resolve_public_origin

TOKEN = "test-token-abc"
PORT = 8765
ORIGIN = "https://demo.test"


def _run_cli(monkeypatch: pytest.MonkeyPatch, *argv: str) -> int:
    monkeypatch.setattr(sys, "argv", ["maestro", *argv])
    return asyncio.run(cli.main_async())


# -- parsing (DN-h1.2, critique 18) -------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "canonical"),
    [
        ("https://demo.test", ORIGIN),
        ("https://demo.test/", ORIGIN),
        ("https://Demo.Test:443", ORIGIN),
        ("HTTPS://DEMO.TEST", ORIGIN),
        ("https://demo.test:8443", "https://demo.test:8443"),
    ],
)
def test_origin_is_canonicalised(raw: str, canonical: str) -> None:
    assert parse_public_origin(raw) == canonical


@pytest.mark.parametrize(
    "raw",
    [
        "http://demo.test",
        "https://demo.test/app",
        "https://user@demo.test",
        "https://user:pw@demo.test",
        "https://demo.test/?q=1",
        "https://demo.test/#frag",
        "https://demo.test:abc",
        "https://demo.test:99999",
        "https://demo.test:0",
        "https://demo.test.",
        "https://[::1]",
        "https://",
        # critique F6: a public origin is a DNS name of two or more labels
        "https://127.0.0.1",
        "https://10.0.0.5:8443",
        "https://localhost",
        "https://demo",
        "https://1",
        "https://-x-.test",
        "https://demo-.test",
        "demo.test",
        "",
    ],
)
def test_invalid_origins_are_refused(raw: str) -> None:
    with pytest.raises(ValueError, match="invalid public origin"):
        parse_public_origin(raw)


@pytest.mark.parametrize("raw", ["http://demo.test", "https://demo.test:abc", "https://demo.test."])
def test_cli_invalid_origin_exits_2(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], raw: str
) -> None:
    with pytest.raises(SystemExit) as info:
        _run_cli(monkeypatch, "--ui", "--demo", "--no-browser", "--ui-public-origin", raw)
    assert info.value.code == 2
    assert "invalid public origin" in capsys.readouterr().err


# -- demo only (DN-h1.1) -----------------------------------------------------------------


def test_public_origin_without_demo_exits_2_before_binding(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Why: only the demo may be exposed (DN-h1.1); there is no override flag.
    What: argparse error, exit 2, one reason line naming the rule; nothing binds."""
    bound: list[object] = []
    monkeypatch.setattr("open_maestro.ui.launch.bind_loopback", lambda *a: bound.append(a))
    with pytest.raises(SystemExit) as info:
        _run_cli(monkeypatch, "--ui", "--no-browser", "--ui-public-origin", ORIGIN)
    assert info.value.code == 2
    err = capsys.readouterr().err
    assert "--ui-public-origin requires --demo" in err
    assert bound == []


def test_public_origin_without_ui_exits_2(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(SystemExit) as info:
        _run_cli(monkeypatch, "--ui-public-origin", ORIGIN)
    assert info.value.code == 2


def _ns(**kw: object) -> argparse.Namespace:
    return argparse.Namespace(**{"demo": False, "ui_public_origin": None, **kw})


def test_env_fallback_is_read_only_under_demo(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Why: a stale variable must neither block nor expose a local console (DN-h1.1).
    What: without --demo the variable is ignored with one warning; with --demo it
    is the public origin; the flag wins over it."""
    monkeypatch.setenv(PUBLIC_ORIGIN_ENV, "https://Env.Test:443")
    assert resolve_public_origin(_ns()) is None
    warnings = [line for line in capsys.readouterr().err.splitlines() if PUBLIC_ORIGIN_ENV in line]
    assert len(warnings) == 1
    assert resolve_public_origin(_ns(demo=True)) == "https://env.test"
    assert resolve_public_origin(_ns(demo=True, ui_public_origin=ORIGIN)) == ORIGIN


def test_invalid_env_fallback_under_demo_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(PUBLIC_ORIGIN_ENV, "http://demo.test")
    with pytest.raises(ValueError, match="invalid public origin"):
        resolve_public_origin(_ns(demo=True))


def test_invalid_env_fallback_exits_2_from_the_cli(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    pytest.importorskip("fastapi")
    monkeypatch.setenv(PUBLIC_ORIGIN_ENV, "https://demo.test/path")
    assert _run_cli(monkeypatch, "--ui", "--demo", "--no-browser") == 2
    assert "invalid public origin" in capsys.readouterr().err


def test_env_without_demo_serves_loopback_only(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """What: the env var without --demo leaves the app with no public origin."""
    pytest.importorskip("fastapi")
    import uvicorn

    seen: list[object] = []

    async def fake_serve(self: uvicorn.Server, sockets: list[object] | None = None) -> None:
        self.started = True
        seen.append(self.config.app)

    monkeypatch.setattr(uvicorn.Server, "serve", fake_serve)
    monkeypatch.setenv(PUBLIC_ORIGIN_ENV, ORIGIN)
    assert _run_cli(monkeypatch, "--ui", "--no-browser", "--skip-sync", "--no-memory") == 0
    assert seen[0].state.auth.public_origin is None  # type: ignore[attr-defined]
    assert PUBLIC_ORIGIN_ENV in capsys.readouterr().err


@pytest.mark.parametrize("source", ["flag", "env"])
def test_public_origin_is_announced_and_forces_no_browser(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], source: str
) -> None:
    """Why: a stale env var must not change a local demo silently (critique F7), and
    an exposed console must never hand its tokened URL to a browser (F8).
    What: with the origin from the flag or the env, stderr names it and the forced
    --no-browser, and webbrowser.open is never called."""
    pytest.importorskip("fastapi")
    import uvicorn

    opened: list[str] = []
    seen: list[object] = []
    monkeypatch.setattr("webbrowser.open", lambda url, *a, **k: opened.append(url) or True)

    async def fake_serve(self: uvicorn.Server, sockets: list[object] | None = None) -> None:
        self.started = True
        seen.append(self.config.app)

    monkeypatch.setattr(uvicorn.Server, "serve", fake_serve)
    argv = ["--ui", "--demo"]
    if source == "flag":
        argv += ["--ui-public-origin", "https://Demo.Test:443"]
    else:
        monkeypatch.setenv(PUBLIC_ORIGIN_ENV, "https://Demo.Test:443")
    assert _run_cli(monkeypatch, *argv) == 0
    err = capsys.readouterr().err
    assert f"INFO: public origin {ORIGIN} (Host allowlist + Secure cookie)" in err
    assert "--no-browser forced" in err
    assert opened == []
    assert seen[0].state.auth.public_origin == ORIGIN  # type: ignore[attr-defined]


def test_server_never_reads_proxy_headers() -> None:
    """Why: the console needs neither the client IP nor the scheme (DN-h1.2).
    What: the only uvicorn.Config has proxy_headers False."""
    pytest.importorskip("fastapi")
    from open_maestro.ui.launch import _build_server

    assert _build_server(object()).config.proxy_headers is False


# -- the guard and the cookie ------------------------------------------------------------

pytest.importorskip("fastapi")

import httpx  # noqa: E402
from console_session import sign_in  # noqa: E402

from open_maestro.ui.app import create_app  # noqa: E402
from open_maestro.ui.auth import AuthState  # noqa: E402


@pytest.fixture
async def public(tmp_path: Path) -> AsyncIterator[httpx.AsyncClient]:
    """What: a client for a console with the public origin, addressed as https://demo.test."""
    app = create_app(
        tmp_path, token=TOKEN, port=PORT, static_dir=tmp_path / "static", public_origin=ORIGIN
    )
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as c:
        yield c


@pytest.mark.parametrize(
    "host", ["demo.test", "DEMO.test", f"127.0.0.1:{PORT}", f"localhost:{PORT}"]
)
async def test_public_and_loopback_hosts_pass(public: httpx.AsyncClient, host: str) -> None:
    resp = await public.get("/api/health", headers={"Host": host})
    assert resp.status_code == 200


@pytest.mark.parametrize(
    "headers",
    [
        {"Host": "evil.test"},
        {"Host": "demo.test:443"},  # browsers never send :443; only the canonical form
        {"Host": "demo.test:8443"},
        {"Host": "demo.test."},  # trailing dot (critique F11)
        {"Host": ""},
        {"Host": "evil.test", "X-Forwarded-Host": "demo.test"},
    ],
)
async def test_other_hosts_are_forbidden(
    public: httpx.AsyncClient, headers: dict[str, str]
) -> None:
    resp = await public.get("/api/health", headers=headers)
    assert resp.status_code == 403
    assert resp.json()["error"] == "forbidden_host"


async def test_public_origin_and_loopback_origin_pass_on_mutations(
    public: httpx.AsyncClient,
) -> None:
    await sign_in(public, TOKEN)
    for origin in (ORIGIN, "HTTPS://Demo.Test", f"http://127.0.0.1:{PORT}"):
        resp = await public.post("/api/events/ticket", headers={"Origin": origin})
        assert resp.status_code == 200, (origin, resp.text)


@pytest.mark.parametrize(
    "origin",
    [
        "http://demo.test",
        "https://evil.test",
        "https://demo.test:8443",
        "https://demo.test:443",  # critique F11: only the canonical form
        "https://demo.test/",
        "null",
    ],
)
async def test_other_origins_are_forbidden_on_mutations(
    public: httpx.AsyncClient, origin: str
) -> None:
    resp = await public.post("/api/auth", json={"token": TOKEN}, headers={"Origin": origin})
    assert resp.status_code == 403
    assert resp.json()["error"] == "forbidden_origin"


async def test_cookie_is_secure_with_a_public_origin(public: httpx.AsyncClient) -> None:
    resp = await public.post("/api/auth", json={"token": TOKEN}, headers={"Origin": ORIGIN})
    assert resp.status_code == 200
    cookie = resp.headers["set-cookie"].lower()
    assert cookie.startswith(f"om_session_{PORT}=")
    for attr in ("secure", "httponly", "samesite=strict", "path=/"):
        assert attr in cookie
    resp = await public.get(
        "/api/project", headers={"X-Maestro-Session": resp.json()["session_secret"]}
    )
    assert resp.status_code == 200


async def test_cookie_is_unchanged_without_a_public_origin(tmp_path: Path) -> None:
    app = create_app(tmp_path, token=TOKEN, port=PORT, static_dir=tmp_path / "static")
    base = f"http://127.0.0.1:{PORT}"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=base) as c:
        resp = await c.post("/api/auth", json={"token": TOKEN})
    cookie = resp.headers["set-cookie"].lower()
    assert "secure" not in cookie
    assert "httponly" in cookie and "samesite=strict" in cookie


def test_auth_state_allowlists() -> None:
    plain = AuthState("t", PORT)
    assert plain.allowed_hosts == {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
    assert plain.allowed_origins == {f"http://127.0.0.1:{PORT}", f"http://localhost:{PORT}"}
    hosted = AuthState("t", PORT, public_origin="https://demo.test:8443")
    assert hosted.allowed_hosts == plain.allowed_hosts | {"demo.test:8443"}
    assert hosted.allowed_origins == plain.allowed_origins | {"https://demo.test:8443"}
