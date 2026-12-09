"""``--ui-idle-exit <minutes>``: the console exits after N idle minutes (h1 H1, MAE-308; DN-h1.4).

Activity is an authenticated request the guard lets through to a non-public
``/api/*`` path other than ``GET /api/events`` and ``POST /api/events/ticket``.
A running run defers the exit; the exit is graceful (exit 0, demo temp removed).
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import subprocess
import sys
import threading
import time
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace

import pytest

from open_maestro import cli

pytest.importorskip("fastapi")

import httpx  # noqa: E402
from console_session import sign_in  # noqa: E402

from open_maestro.ui.app import create_app, watch_idle  # noqa: E402
from open_maestro.ui.auth import AuthState  # noqa: E402

TOKEN = "test-token-abc"
PORT = 8765
BASE = f"http://127.0.0.1:{PORT}"
#: What the SPA refetches after every stream reopen (ui/src/events.ts LIVE_QUERIES).
LIVE_QUERY_PATHS = (
    "/api/runs",
    "/api/awaiting-input",
    "/api/interactions",
    "/api/project",
    "/api/milestones",
    "/api/prompts",
    "/api/gates",
)


class FakeClock:
    """What: a settable monotonic clock; ``sleep`` advances it instead of waiting."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.now += seconds
        await asyncio.sleep(0)


Setup = tuple[httpx.AsyncClient, AuthState, FakeClock]


@pytest.fixture
async def setup(tmp_path: Path) -> AsyncIterator[Setup]:
    """What: a signed-in client whose guard runs on a fake clock."""
    app = create_app(tmp_path, token=TOKEN, port=PORT, static_dir=tmp_path / "static")
    clock = FakeClock()
    auth: AuthState = app.state.auth
    auth.clock = clock
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=BASE) as c:
        await sign_in(c, TOKEN)
        await c.get("/api/project")  # start the idle clock on the fake time
        yield c, auth, clock


async def _reopen_stream(client: httpx.AsyncClient) -> None:
    """What: what the SPA sends on a stream (re)open: a ticket, then the stream."""
    resp = await client.post("/api/events/ticket")
    assert resp.status_code == 200
    ticket = resp.json()["ticket"]
    # No console here, so the stream answers 503 behind the guard; the guard
    # decision (and the idle stamp) is the part under test.
    async with httpx.AsyncClient(
        transport=client._transport,  # same app, no secret header (EventSource)
        base_url=BASE,
        cookies=client.cookies,
    ) as es:
        resp = await es.get("/api/events", params={"ticket": ticket})
    assert resp.status_code not in (401, 403)


async def test_api_requests_reset_the_clock(setup: Setup) -> None:
    client, auth, clock = setup
    assert (await client.get("/api/project")).status_code == 200
    assert auth.idle_seconds() == 0
    clock.now += 42
    assert auth.idle_seconds() == 42
    assert (await client.get("/api/projects")).status_code == 200
    assert auth.idle_seconds() == 0


async def test_stream_ticket_public_and_refused_requests_do_not_count(
    setup: Setup,
) -> None:
    """Why: an open tab (or a spent one) must not keep a console alive (critique 14)."""
    client, auth, clock = setup
    await client.get("/api/project")
    clock.now += 100
    await _reopen_stream(client)
    await client.get("/api/health")
    await client.post("/api/auth", json={"token": "wrong"})
    await client.get("/")  # the SPA shell is not /api
    async with httpx.AsyncClient(transport=client._transport, base_url=BASE) as anon:
        assert (await anon.get("/api/project")).status_code == 401  # no session
    async with httpx.AsyncClient(
        transport=client._transport, base_url=BASE, cookies=client.cookies
    ) as no_secret:
        assert (await no_secret.get("/api/project")).status_code == 401  # session_mismatch
    assert (await client.get("/api/health", headers={"Host": "evil.test"})).status_code == 403
    assert auth.idle_seconds() == 100


async def test_three_reopen_bursts_reset_the_clock_once_per_burst(
    setup: Setup,
) -> None:
    """Documents the known behaviour (DN-h1.4): a reopen's LIVE_QUERIES refetch is
    activity, so each burst resets the clock once; the front door's hard cap is the
    guarantee, the idle clock an optimisation."""
    client, auth, clock = setup
    for _ in range(3):
        clock.now += 300
        await _reopen_stream(client)
        assert auth.idle_seconds() >= 300  # the reopen itself does not count
        for path in LIVE_QUERY_PATHS:
            await client.get(path)
        assert auth.idle_seconds() == 0  # the refetch burst does
        clock.now += 30
        assert auth.idle_seconds() == 30


def _state(clock: FakeClock, busy_until: float | None = None) -> SimpleNamespace:
    """What: an app stand-in: an AuthState on ``clock`` and runs busy until a time."""

    class Runs:
        def holder(self) -> object:
            return ("r1", {}) if busy_until is not None and clock.now < busy_until else None

    return SimpleNamespace(state=SimpleNamespace(auth=AuthState("t", 1, clock=clock), runs=Runs()))


async def test_watcher_fires_once_after_the_limit() -> None:
    clock = FakeClock()
    app = _state(clock)
    start = clock.now
    calls: list[float] = []
    await watch_idle(app, 60, lambda: calls.append(clock.now), interval=15, sleep=clock.sleep)
    assert calls == [start + 60]


async def test_activity_pushes_the_exit_back() -> None:
    clock = FakeClock()
    app = _state(clock)
    start = clock.now
    calls: list[float] = []

    async def sleep(seconds: float) -> None:
        await clock.sleep(seconds)
        if clock.now == start + 45:
            app.state.auth.note_activity("/api/runs")

    await watch_idle(app, 60, lambda: calls.append(clock.now), interval=15, sleep=sleep)
    assert calls == [start + 105]


async def test_a_running_run_defers_the_exit() -> None:
    clock = FakeClock()
    start = clock.now
    app = _state(clock, busy_until=start + 200)
    calls: list[float] = []
    await watch_idle(app, 60, lambda: calls.append(clock.now), interval=15, sleep=clock.sleep)
    assert calls == [start + 210]  # first tick after the run ended


async def test_a_failing_holder_is_logged_once_and_the_watch_goes_on(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Why: an unreadable run.lock must not kill the watcher silently (critique F4)."""
    clock = FakeClock()
    start = clock.now
    app = _state(clock)
    failures = iter([True, True, True])

    class Runs:
        def holder(self) -> object:
            if next(failures, False):
                raise OSError("run.lock unreadable")
            return None

    app.state.runs = Runs()
    calls: list[float] = []
    with caplog.at_level(logging.WARNING, logger="open_maestro.ui.app"):
        await watch_idle(app, 60, lambda: calls.append(clock.now), interval=15, sleep=clock.sleep)
    assert calls == [start + 105]  # three failing ticks (60, 75, 90), then it fires
    errors = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert len(errors) == 1
    assert "run.lock unreadable" in (errors[0].exc_text or "")


async def test_no_flag_means_no_watcher(tmp_path: Path) -> None:
    """What: without idle_exit_seconds the lifespan starts no watcher."""
    started: list[object] = []
    app = create_app(tmp_path, token=TOKEN, port=PORT, static_dir=tmp_path / "static")
    import open_maestro.ui.app as app_module

    original = app_module.watch_idle

    async def spy(*a: object, **k: object) -> None:
        started.append(a)
        await original(*a, **k)  # type: ignore[arg-type]

    app_module.watch_idle = spy  # type: ignore[assignment]
    try:
        async with app.router.lifespan_context(app):
            await asyncio.sleep(0)
    finally:
        app_module.watch_idle = original
    assert started == []


def _run_cli(monkeypatch: pytest.MonkeyPatch, *argv: str) -> int:
    monkeypatch.setattr(sys, "argv", ["maestro", *argv])
    return asyncio.run(cli.main_async())


@pytest.mark.parametrize("value", ["0", "-1", "x", "1.5"])
def test_idle_exit_must_be_a_positive_int(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    with pytest.raises(SystemExit) as info:
        _run_cli(monkeypatch, "--ui", "--no-browser", f"--ui-idle-exit={value}")
    assert info.value.code == 2


def test_idle_exit_requires_ui(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(SystemExit) as info:
        _run_cli(monkeypatch, "--ui-idle-exit", "1")
    assert info.value.code == 2


def test_idle_exit_is_off_by_default() -> None:
    args = cli._build_parser().parse_args(["--ui"])
    assert args.ui_idle_exit is None
    assert args.ui_public_origin is None


def _idle_demo_argv(minute_seconds: float) -> list[str]:
    """What: ``maestro --ui --demo --ui-idle-exit 1`` in a fresh interpreter with
    the minute and the check interval shortened in-process (the production path
    is otherwise unchanged)."""
    prelude = (
        "import sys; import open_maestro.ui.app as a, open_maestro.ui.launch as l; "
        f"a.IDLE_CHECK_SECONDS = 0.2; l.IDLE_MINUTE_SECONDS = {minute_seconds}; "
        "from open_maestro.cli import main; sys.exit(main())"
    )
    return [
        sys.executable,
        "-c",
        prelude,
        "--ui",
        "--demo",
        "--no-browser",
        "--ui-port",
        "0",
        "--ui-idle-exit",
        "1",
    ]


def test_idle_exit_closes_an_open_event_stream_cleanly(tmp_path: Path) -> None:
    """Why: the abandoned hosted tab usually holds ``GET /api/events`` open; the
    idle exit must stop it through the same path as SIGTERM (sse_starlette hooks
    ``Server.handle_exit``), not wait out the graceful timeout and cancel it with
    an ERROR and a traceback (h1 QA F-1).
    What: a real console subprocess with a stream held open exits 0 well inside
    ``timeout_graceful_shutdown`` (3 s) after its idle warning, with no ERROR."""
    tmp = tmp_path / "tmp"
    tmp.mkdir()
    proc = subprocess.Popen(
        _idle_demo_argv(3),
        cwd=tmp_path,
        stderr=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        text=True,
        env={**os.environ, "HOME": str(Path.home()), "TMPDIR": str(tmp)},
    )
    lines: list[tuple[float, str]] = []
    url_seen = threading.Event()

    def read_stderr() -> None:
        assert proc.stderr is not None
        for line in proc.stderr:
            lines.append((time.monotonic(), line))
            if "Maestro console: " in line:
                url_seen.set()

    reader = threading.Thread(target=read_stderr, daemon=True)
    reader.start()
    stream: dict[str, object] = {}

    def stderr_text() -> str:
        return "".join(line for _, line in lines)

    try:
        assert url_seen.wait(60), stderr_text()
        match = re.search(r"http://127\.0\.0\.1:(\d+)/#t=(\S+)", stderr_text())
        assert match is not None
        base, token = f"http://127.0.0.1:{match.group(1)}", match.group(2)
        from open_maestro.ui.auth import SESSION_HEADER

        with httpx.Client(base_url=base, timeout=10) as client:
            auth = client.post("/api/auth", json={"token": token})
            assert auth.status_code == 200, auth.text
            client.headers[SESSION_HEADER] = auth.json()["session_secret"]
            ticket = client.post("/api/events/ticket").json()["ticket"]
            with httpx.Client(base_url=base, cookies=client.cookies, timeout=None) as es:

                def hold_stream() -> None:
                    try:
                        with es.stream("GET", "/api/events", params={"ticket": ticket}) as r:
                            stream["status"] = r.status_code
                            for _ in r.iter_bytes():
                                pass
                    except httpx.HTTPError as exc:  # a cut stream is the failure mode
                        stream["error"] = repr(exc)

                holder = threading.Thread(target=hold_stream, daemon=True)
                holder.start()
                assert proc.wait(timeout=60) == 0, stderr_text()
                exited = time.monotonic()
                holder.join(10)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    reader.join(10)
    stderr = stderr_text()
    assert stream.get("status") == 200, (stream, stderr)
    warned = [t for t, line in lines if "(--ui-idle-exit); shutting down" in line]
    assert len(warned) == 1, stderr
    assert exited - warned[0] < 2.0, stderr  # no 3 s graceful-timeout wait
    for bad in ("ERROR", "CancelledError", "Traceback"):
        assert bad not in stderr, stderr
    assert "error" not in stream, stream
    assert list(tmp.glob("maestro-demo-*")) == []


def test_idle_demo_console_exits_0_and_removes_its_temp_copy(tmp_path: Path) -> None:
    """Why: the real path end to end: flag -> watcher -> should_exit -> graceful
    shutdown -> exit 0 -> demo temp removed (MAE-308 AC1).
    What: a subprocess ``maestro --ui --demo --ui-idle-exit 1`` with the minute and
    the check interval shortened in-process (the production path is otherwise
    unchanged); the operator's 60 s run is the PR's observable."""
    tmp = tmp_path / "tmp"
    tmp.mkdir()
    proc = subprocess.run(
        _idle_demo_argv(1),
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=60,
        env={**os.environ, "HOME": str(Path.home()), "TMPDIR": str(tmp)},
    )
    assert proc.returncode == 0, proc.stderr
    assert "Maestro console: http://127.0.0.1:" in proc.stderr
    assert "(--ui-idle-exit); shutting down" in proc.stderr
    assert "Traceback" not in proc.stderr
    assert list(tmp.glob("maestro-demo-*")) == []
