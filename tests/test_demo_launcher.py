"""Tests for the hosted-demo front door, deploy/demo-host/launcher (h1 H2, MAE-310/311).

The launcher is loaded by path (as tests/test_check_wheel.py does) under the package
name ``demo_launcher`` and served by a real uvicorn in a background thread, because
SSE pass-through and browser disconnects need a real socket (httpx's ASGITransport
buffers whole responses). Consoles are a **fake console**: a stdlib script that
mimics ``maestro --ui --demo`` (``--help`` lists the h1 flags; prints the
``Maestro console:`` line to stderr; serves ``/api/*``, echoes headers, an SSE
endpoint with 15 s heartbeats and a quiet mode, a one-shot token) and records what
it saw (argv, env, requests, signals) as JSON lines.

No Docker is needed; the compose and Caddyfile checks skip with a reason when the
tool is absent.
"""

from __future__ import annotations

import asyncio
import gzip
import hashlib
import importlib
import importlib.util
import ipaddress
import json
import logging
import os
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import ModuleType
from typing import Any

import httpx
import pytest
import uvicorn

ROOT = Path(__file__).resolve().parents[1]
DEMO_HOST_DIR = ROOT / "deploy" / "demo-host"
LAUNCHER_DIR = DEMO_HOST_DIR / "launcher"
# conftest points HOME at a per-test dir; the Docker CLI finds its compose plugin
# under the real ~/.docker, so docker subprocesses get the HOME seen at import.
REAL_HOME = os.environ.get("HOME", "")


def _load() -> ModuleType:
    """Import deploy/demo-host/launcher as the package ``demo_launcher``."""
    if "demo_launcher" not in sys.modules:
        spec = importlib.util.spec_from_file_location(
            "demo_launcher",
            LAUNCHER_DIR / "__init__.py",
            submodule_search_locations=[str(LAUNCHER_DIR)],
        )
        assert spec and spec.loader
        module = importlib.util.module_from_spec(spec)
        sys.modules["demo_launcher"] = module
        spec.loader.exec_module(module)
    return importlib.import_module("demo_launcher.app")


launcher_app = _load()
auth = importlib.import_module("demo_launcher.auth")
settings_mod = importlib.import_module("demo_launcher.settings")
instances = importlib.import_module("demo_launcher.instances")
proxy_mod = importlib.import_module("demo_launcher.proxy")

HOST = "demo.test"
ORIGIN = f"https://{HOST}"
# Obviously fake credentials, built for these tests only.
PASSWORD = "test-only-not-a-real-password-0001"  # secret-guard: test-sentinel
SALT = bytes(range(16))


def make_hash(password: str, salt: bytes = SALT) -> str:
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return f"scrypt:16384:8:1:{salt.hex()}:{digest.hex()}"


PASSWORD_HASH = make_hash(PASSWORD)

FAKE_CONSOLE = r"""
import gzip, json, os, signal, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

args = sys.argv[1:]

def opt(name, default=None):
    return args[args.index(name) + 1] if name in args else default

if "--help" in args:
    flags = "" if "--old" in args else " [--ui-public-origin ORIGIN] [--ui-idle-exit MINUTES]"
    print("usage: maestro [--ui] [--demo] [--ui-port PORT]" + flags)
    sys.exit(0)

RECORD = opt("--record")
MODE = opt("--mode", "normal")
TOKEN = os.environ.get("OPEN_MAESTRO_UI_TOKEN", "")
LOCK = threading.Lock()

def rec(**kw):
    kw["pid"] = os.getpid()
    with LOCK, open(RECORD, "a") as fh:
        fh.write(json.dumps(kw) + "\n")

def on_term(signum, frame):
    rec(kind="sigterm")
    if MODE != "ignore-term":
        os._exit(0)

signal.signal(signal.SIGTERM, on_term)
rec(kind="start", argv=args, env=dict(os.environ), cwd=os.getcwd())
if MODE == "crash":
    sys.exit(3)
if MODE == "silent":
    time.sleep(3600)
redeemed = []
GZ = gzip.compress(b"hello gzip " * 20, mtime=0)

class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def send(self, status, body=b"{}", ctype="application/json", extra=()):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in extra:
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def note(self, body=b""):
        rec(kind="request", method=self.command, path=self.path,
            headers=[[k.lower(), v] for k, v in self.headers.items()], body_len=len(body))

    def echo(self, body=b""):
        payload = {"port": PORT, "headers": [[k.lower(), v] for k, v in self.headers.items()],
                   "body_len": len(body)}
        self.send(200, json.dumps(payload).encode())

    def do_GET(self):
        self.note()
        path, _, query = self.path.partition("?")
        if path == "/api/health":
            self.send(200, b'{"status":"ok"}')
        elif path == "/api/echo":
            self.echo()
        elif path.startswith("/api/status/"):
            self.send(int(path.rsplit("/", 1)[1]))
        elif path == "/api/gzip":
            self.send(200, GZ, "text/plain", [("Content-Encoding", "gzip")])
        elif path == "/api/events":
            self.events(query)
        else:
            self.send(200, b"<!doctype html><title>spa</title>", "text/html")

    do_HEAD = do_GET

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.note(body)
        if self.path == "/api/auth":
            token = json.loads(body or b"{}").get("token")
            if token == TOKEN and not redeemed:
                redeemed.append(token)
                self.send(200, extra=[("Set-Cookie", f"om_session_{PORT}=s; Path=/; HttpOnly")])
            else:
                self.send(401, b'{"error":"bad_token"}')
        else:
            self.echo(body)

    def events(self, query):
        params = dict(p.split("=", 1) for p in query.split("&") if "=" in p)
        tick = float(params.get("tick", "15"))
        first = 20.0 if params.get("quiet") == "1" else 0.0
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        try:
            if first:
                time.sleep(first)
            else:
                self.wfile.write(b"event: hello\ndata: {}\n\n")
                self.wfile.flush()
            for _ in range(1000):
                if first:
                    first = 0.0
                else:
                    time.sleep(tick)
                self.wfile.write(b": heartbeat\n\n")
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            rec(kind="sse_closed")
        self.close_connection = True

server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
server.daemon_threads = True
PORT = server.server_address[1]
shown = "not-the-token" if MODE == "wrong-token" else TOKEN
print(f"Maestro console: http://127.0.0.1:{PORT}/#t={shown}", file=sys.stderr, flush=True)
server.serve_forever()
"""


# -- harness -----------------------------------------------------------------------


class FakeClock:
    """A monotonic clock the tests move by hand (idle, max age, rate windows)."""

    def __init__(self) -> None:
        self.now = 10_000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class Records:
    """Reader for the fake console's JSON-lines record file."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def all(self, kind: str | None = None) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        rows = [json.loads(line) for line in self.path.read_text().splitlines() if line]
        return [r for r in rows if kind is None or r["kind"] == kind]


class Launcher:
    """The launcher app on a real uvicorn in a background thread."""

    def __init__(self, app: Any) -> None:
        self.app = app
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.port = self.sock.getsockname()[1]
        config = uvicorn.Config(
            app, log_level="warning", access_log=False, proxy_headers=False, lifespan="on"
        )
        self.server = uvicorn.Server(config)
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        deadline = time.monotonic() + 10
        while not self.server.started:
            assert time.monotonic() < deadline, "launcher did not start"
            time.sleep(0.02)

    def _run(self) -> None:
        asyncio.set_event_loop(self.loop)
        self.loop.run_until_complete(self.server.serve(sockets=[self.sock]))

    @property
    def registry(self) -> Any:
        return self.app.state.registry

    def call(self, coro: Any, timeout: float = 30) -> Any:
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout)

    def client(self, ip: str = "203.0.113.10", **headers: str) -> httpx.Client:
        base = {"Host": HOST, "X-Forwarded-For": ip, **headers}
        return httpx.Client(
            base_url=f"http://127.0.0.1:{self.port}", headers=base, timeout=30, trust_env=False
        )

    def stop(self) -> None:
        self.server.should_exit = True
        self.thread.join(30)


def make_settings(tmp_path: Path, records: Records, mode: str = "normal", **overrides: Any) -> Any:
    values: dict[str, Any] = {
        "host": HOST,
        "password_hashes": (auth.ScryptHash.parse(PASSWORD_HASH),),
        "trusted_proxy": ipaddress.ip_address("127.0.0.1"),
        "instance_root": tmp_path / "run",
        "console_cmd": (
            sys.executable,
            str(tmp_path / "fake_console.py"),
            "--record",
            str(records.path),
            "--mode",
            mode,
        ),
        "spawn_timeout": 10.0,
        "kill_grace": 2.0,
        "reap_interval": 3600.0,
    }
    values.update(overrides)
    return settings_mod.Settings(**values)


PARENT_ENV = {
    "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
    "LANG": "C.UTF-8",
    "DEMO_PASSWORD_HASH": PASSWORD_HASH,
    "HCLOUD_TOKEN": "fake-hcloud-token-for-tests",  # secret-guard: test-sentinel
    "OLLAMA_HOST": "http://example.invalid:11434",
    "OPENAI_BASE_URL": "http://example.invalid/v1",
}


@pytest.fixture
def records(tmp_path: Path) -> Records:
    (tmp_path / "fake_console.py").write_text(FAKE_CONSOLE)
    return Records(tmp_path / "records.jsonl")


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def start_launcher(
    tmp_path: Path, records: Records, clock: FakeClock
) -> Iterator[Callable[..., Launcher]]:
    started: list[Launcher] = []

    def _start(mode: str = "normal", **overrides: Any) -> Launcher:
        settings = make_settings(tmp_path, records, mode, **overrides)
        app = launcher_app.create_app(settings, clock=clock, environ=PARENT_ENV)
        launcher = Launcher(app)
        started.append(launcher)
        return launcher

    yield _start
    for launcher in started:
        launcher.stop()


@pytest.fixture
def launcher(start_launcher: Callable[..., Launcher]) -> Launcher:
    return start_launcher()


def sid_from(response: httpx.Response) -> str:
    cookie = response.headers["set-cookie"]
    assert cookie.startswith(f"{launcher_app.SID_COOKIE}=")
    return cookie.split(";", 1)[0].split("=", 1)[1]


def login(client: httpx.Client, password: str = PASSWORD, sid: str | None = None) -> httpx.Response:
    headers = {"Origin": ORIGIN}
    if sid:
        headers["Cookie"] = f"{launcher_app.SID_COOKIE}={sid}"
    return client.post("/_demo/start", data={"password": password}, headers=headers)


def wait_ready(client: httpx.Client, sid: str, timeout: float = 15) -> httpx.Response:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        response = client.get("/_demo/wait", headers={"Cookie": f"{launcher_app.SID_COOKIE}={sid}"})
        if response.status_code != 200:
            return response
        assert 'http-equiv="refresh"' in response.text
        time.sleep(0.05)
    raise AssertionError("console never became ready")


def start_demo(launcher: Launcher, ip: str = "203.0.113.10") -> tuple[str, str, Any]:
    """Log in, wait, return (sid, token, instance)."""
    with launcher.client(ip) as client:
        response = login(client)
        assert response.status_code == 303, response.text
        sid = sid_from(response)
        ready = wait_ready(client, sid)
    assert ready.status_code == 303
    location = ready.headers["location"]
    assert location.startswith("/#t=")
    return sid, location.removeprefix("/#t="), launcher.registry.get(sid)


def cookie(sid: str, *extra: str) -> dict[str, str]:
    return {"Cookie": "; ".join([f"{launcher_app.SID_COOKIE}={sid}", *extra])}


def wait_for(predicate: Callable[[], bool], timeout: float = 10) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline, "condition not met in time"
        time.sleep(0.05)


# -- password and rate limits ------------------------------------------------------


def test_wrong_password_is_401_and_non_ascii_is_not_500(launcher: Launcher) -> None:
    with launcher.client() as client:
        assert login(client, "wrong-password").status_code == 401
        response = login(client, "pässwörd-ünïcode")
    assert response.status_code == 401
    assert "not right" in response.text
    assert launcher.registry.active() == []


def test_compare_digest_is_called_on_bytes(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[type, type]] = []
    real = auth.hmac.compare_digest

    def spy(a: Any, b: Any) -> bool:
        seen.append((type(a), type(b)))
        return real(a, b)

    monkeypatch.setattr(auth.hmac, "compare_digest", spy)
    stored = (auth.ScryptHash.parse(PASSWORD_HASH),)
    assert auth.verify_password(PASSWORD, stored)
    assert not auth.verify_password("ünïcode", stored)
    assert not auth.verify_password("", stored)
    assert not auth.verify_password("x" * 257, stored)
    assert seen == [(bytes, bytes), (bytes, bytes)]


def test_sixth_attempt_per_ip_is_429_until_the_window_passes(
    launcher: Launcher, clock: FakeClock
) -> None:
    with launcher.client("198.51.100.7") as client:
        assert [login(client, "nope").status_code for _ in range(5)] == [401] * 5
        refused = login(client, PASSWORD)
        assert refused.status_code == 429
        with launcher.client("198.51.100.8") as other:
            assert login(other, "nope").status_code == 401  # other IPs unaffected
        clock.advance(61)
        assert login(client, PASSWORD).status_code == 303


def test_ipv6_clients_in_one_slash64_share_a_key(launcher: Launcher) -> None:
    for i in range(5):
        with launcher.client(f"2001:db8:1:2::{i + 1}") as client:
            assert login(client, "nope").status_code == 401
    with launcher.client("2001:db8:1:2:ffff::9") as client:
        assert login(client, "nope").status_code == 429
    with launcher.client("2001:db8:1:3::1") as client:  # the next /64
        assert login(client, "nope").status_code == 401


def test_global_rate_refuses_single_requests_without_a_lockout(
    launcher: Launcher, clock: FakeClock
) -> None:
    """DN-h1.8 / critique 4: a sustained wrong-password flood from many IPs keeps the
    global window full, yet a correct password is never refused by it."""
    for i in range(30):  # 30 failures from 6 IPs (5 each, the per-IP limit)
        with launcher.client(f"192.0.2.{i // 5 + 1}") as client:
            assert login(client, "nope").status_code == 401
    with launcher.client("203.0.113.98") as other:
        assert login(other, "nope").status_code == 429  # above the global rate
        assert login(other, "nope").status_code == 429  # refusals are not counted
    with launcher.client("203.0.113.99") as fresh:
        assert login(fresh, PASSWORD).status_code == 303  # no lockout, even now
    clock.advance(61)  # the window drains
    with launcher.client("203.0.113.97") as later:
        assert login(later, "nope").status_code == 401


def test_limiter_map_is_capped_and_evicts_the_stalest_key(clock: FakeClock) -> None:
    window = auth.SlidingWindow(1, clock=clock, max_keys=3)
    for key in ("a", "b", "c", "d"):
        assert window.hit(key)
    assert len(window) == 3
    assert window.allow("a")  # evicted, so fresh again
    assert not window.allow("d")
    assert auth.MAX_LIMITER_KEYS == 10_000


# -- request guard -----------------------------------------------------------------


def test_x_forwarded_for_is_trusted_only_from_the_configured_proxy(
    start_launcher: Callable[..., Launcher],
) -> None:
    proxy = ipaddress.ip_address("172.30.0.2")
    assert auth.client_key("172.30.0.2", "1.2.3.4", proxy) == "1.2.3.4"
    assert auth.client_key("172.30.0.2", "6.6.6.6, 1.2.3.4", proxy) == "1.2.3.4"
    assert auth.client_key("172.30.0.3", "1.2.3.4", proxy) is None
    assert auth.client_key("172.30.0.2", None, proxy) is None
    assert auth.client_key("172.30.0.2", "not-an-ip", proxy) is None
    assert auth.client_key("172.30.0.2", "::ffff:1.2.3.4", proxy) == "1.2.3.4"
    launcher = start_launcher(trusted_proxy=ipaddress.ip_address("10.9.9.9"))
    with launcher.client() as client:
        assert client.get("/_demo/").status_code == 403  # the peer is not "Caddy"
        assert login(client).status_code == 403


def test_wrong_host_and_missing_xff_are_403(launcher: Launcher) -> None:
    with launcher.client(Host="evil.test") as client:
        assert client.get("/_demo/").status_code == 403
    with launcher.client() as client:
        assert client.get("/_demo/", headers={"X-Forwarded-For": ""}).status_code == 403
        assert client.get("/_demo/", headers={"Host": f"{HOST}:443"}).status_code == 200


@pytest.mark.parametrize("origin", [None, "https://evil.test", "http://demo.test", "null"])
def test_post_without_the_exact_origin_is_403(launcher: Launcher, origin: str | None) -> None:
    headers = {"Origin": origin} if origin else {}
    with launcher.client() as client:
        for path in ("/_demo/start", "/_demo/resume"):
            response = client.post(path, data={"password": PASSWORD}, headers=headers)
            assert response.status_code == 403
    assert launcher.registry.active() == []


def test_demo_pages_carry_the_security_headers(launcher: Launcher) -> None:
    with launcher.client() as client:
        page = client.get("/_demo/")
        root = client.get("/")
    assert page.status_code == 200
    assert 'action="/_demo/start"' in page.text and "<script" not in page.text
    assert root.status_code == 303 and root.headers["location"] == "/_demo/"
    for response in (page, root):
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["x-frame-options"] == "DENY"
        assert response.headers["referrer-policy"] == "no-referrer"
        csp = response.headers["content-security-policy"]
        assert "default-src 'self'" in csp and "frame-ancestors 'none'" in csp


# -- start, token, env -------------------------------------------------------------


def test_start_spawns_a_console_and_hands_the_token_out_once(
    launcher: Launcher, records: Records
) -> None:
    with launcher.client() as client:
        response = login(client)
        assert response.status_code == 303
        assert response.headers["location"] == "/_demo/wait"
        set_cookie = response.headers["set-cookie"].lower()
        for attribute in ("secure", "httponly", "samesite=strict", "path=/"):
            assert attribute in set_cookie
        assert "domain=" not in set_cookie
        sid = sid_from(response)
        ready = wait_ready(client, sid)
        token = ready.headers["location"].removeprefix("/#t=")
        again = client.get("/_demo/wait", headers=cookie(sid))
        assert again.status_code == 303 and again.headers["location"] == "/"
        port = launcher.registry.get(sid).port
        # the token is the one the console got, and it is one-shot there
        assert (
            client.post("/api/auth", json={"token": token}, headers=cookie(sid)).status_code == 200
        )
        assert (
            client.post("/api/auth", json={"token": token}, headers=cookie(sid)).status_code == 401
        )
    (start,) = records.all("start")
    assert start["env"]["OPEN_MAESTRO_UI_TOKEN"] == token
    argv = start["argv"]
    assert argv[argv.index("--ui-public-origin") + 1] == ORIGIN
    assert argv[argv.index("--ui-idle-exit") + 1] == "35"
    for flag in ("--ui", "--demo", "--no-browser", "--no-memory", "--skip-sync"):
        assert flag in argv
    assert argv[argv.index("--ui-host") + 1] == "127.0.0.1"
    assert argv[argv.index("--ui-port") + 1] == "0"
    assert port and port != launcher.port


def test_child_env_is_an_allowlist(launcher: Launcher, records: Records, tmp_path: Path) -> None:
    start_demo(launcher)
    env = records.all("start")[0]["env"]
    for secret in ("DEMO_PASSWORD_HASH", "HCLOUD_TOKEN", "OLLAMA_HOST", "OPENAI_BASE_URL"):
        assert secret not in env
    run = tmp_path / "run"
    assert Path(env["HOME"]).parent.parent == run and env["HOME"].endswith("/home")
    assert Path(env["TMPDIR"]).parent == Path(env["HOME"]).parent
    assert records.all("start")[0]["cwd"] == str(Path(env["HOME"]).parent)
    extras = set(env) - {"PATH", "LANG", "HOME", "TMPDIR", "OPEN_MAESTRO_UI_TOKEN"}
    assert extras <= {"PWD", "SHLVL", "_", "__CF_USER_TEXT_ENCODING", "LC_CTYPE"}  # set by the OS
    inst_dir = Path(env["HOME"]).parent
    assert oct(inst_dir.stat().st_mode & 0o777) == "0o700"
    assert oct((inst_dir / "console.log").stat().st_mode & 0o777) == "0o600"


def test_console_log_no_longer_holds_the_token_once_ready(launcher: Launcher) -> None:
    sid, token, inst = start_demo(launcher)
    log = inst.directory / "console.log"
    assert token not in log.read_text()
    assert log.stat().st_size == 0


def test_logs_hold_no_secret(
    launcher: Launcher, records: Records, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    sid, token, inst = start_demo(launcher)
    with launcher.client() as client:
        client.get("/api/echo?ticket=planted-ticket-value", headers=cookie(sid, "om_session_1=x"))
        login(client, "a-wrong-password-attempt")
    text = caplog.text
    events = [json.loads(r.getMessage()) for r in caplog.records if r.name == "demo_launcher"]
    assert {"start", "spawn", "ready"} <= {e["event"] for e in events}
    for needle in (PASSWORD, PASSWORD_HASH, SALT.hex(), token, sid, "#t=", "ticket", "om_session"):
        assert needle not in text
    assert "a-wrong-password-attempt" not in text


# -- proxy -------------------------------------------------------------------------


def test_proxy_routes_by_cookie_and_forwards_only_the_target_console_cookie(
    launcher: Launcher,
) -> None:
    sid_a, _, inst_a = start_demo(launcher, "203.0.113.1")
    sid_b, _, inst_b = start_demo(launcher, "203.0.113.2")
    assert inst_a.port != inst_b.port
    jar = cookie(sid_a, f"om_session_{inst_a.port}=mine", f"om_session_{inst_b.port}=theirs")
    with launcher.client("203.0.113.1") as client:
        response = client.get(
            "/api/echo",
            headers={
                **jar,
                "Origin": ORIGIN,
                "X-Forwarded-Host": "evil.test",
                "X-Forwarded-Proto": "http",
                "Forwarded": "for=1.2.3.4",
                "X-Real-IP": "1.2.3.4",
            },
        )
    assert response.status_code == 200
    body = response.json()
    assert body["port"] == inst_a.port
    seen = dict(body["headers"])
    assert seen["host"] == HOST and seen["origin"] == ORIGIN
    assert seen["cookie"] == f"om_session_{inst_a.port}=mine"
    for name in (
        "x-forwarded-for",
        "x-forwarded-host",
        "x-forwarded-proto",
        "forwarded",
        "x-real-ip",
    ):
        assert name not in seen


def test_headers_named_by_connection_are_hop_by_hop() -> None:
    raw = [
        (b"Connection", b"keep-alive, X-Secret-Hop"),
        (b"X-Secret-Hop", b"v"),
        (b"X-Forwarded-For", b"1.2.3.4"),
        (b"Host", b"demo.test"),
    ]
    assert proxy_mod._without(raw, proxy_mod._DROP_REQUEST) == [(b"Host", b"demo.test")]


def test_event_streams_are_capped_per_sid(launcher: Launcher) -> None:
    sid, _, inst = start_demo(launcher)
    cap = launcher_app.MAX_STREAMS_PER_SID
    with launcher.client() as client:
        streams = [
            client.stream("GET", "/api/events?tick=0.2", headers=cookie(sid)) for _ in range(cap)
        ]
        readers = []  # keep each iterator alive: a dropped one closes its response
        for stream in streams:
            response = stream.__enter__()
            assert response.status_code == 200
            readers.append(response.iter_raw())
            next(readers[-1])
        assert inst.streams == cap
        refused = client.get("/api/events?tick=0.2", headers=cookie(sid))
        assert refused.status_code == 429 and refused.json() == {"error": "too_many_streams"}
        streams[0].__exit__(None, None, None)
        wait_for(lambda: inst.streams == cap - 1)
        for stream in streams[1:]:
            stream.__exit__(None, None, None)
    wait_for(lambda: inst.streams == 0)


def test_request_without_a_live_sid(launcher: Launcher) -> None:
    with launcher.client() as client:
        assert client.get("/projects").headers["location"] == "/_demo/"
        assert client.get("/_demo").headers["location"] == "/_demo/"
        api = client.get("/api/project", headers=cookie("forged-sid"))
        assert api.status_code == 401 and api.json() == {"error": "no_demo_session"}
        assert client.get("/_demo/unknown").status_code == 404


def test_body_over_64_kib_is_413_and_bodies_are_resent_with_a_length(
    launcher: Launcher, records: Records
) -> None:
    sid, _, _ = start_demo(launcher)
    limit = proxy_mod.MAX_BODY_BYTES
    with launcher.client() as client:
        assert (
            client.post("/api/echo", content=b"x" * (limit + 1), headers=cookie(sid)).status_code
            == 413
        )

        def chunks() -> Iterator[bytes]:
            yield b"a" * 1000
            yield b"b" * 1000

        ok = client.post("/api/echo", content=chunks(), headers=cookie(sid))
    assert ok.status_code == 200 and ok.json()["body_len"] == 2000
    seen = dict(ok.json()["headers"])
    assert seen["content-length"] == "2000" and "transfer-encoding" not in seen


def test_gzip_bytes_pass_through_unchanged(launcher: Launcher) -> None:
    sid, _, _ = start_demo(launcher)
    expected = gzip.compress(b"hello gzip " * 20, mtime=0)
    with launcher.client() as client:
        with client.stream("GET", "/api/gzip", headers=cookie(sid)) as response:
            raw = b"".join(response.iter_raw())
            assert response.headers["content-encoding"] == "gzip"
            assert response.headers["content-length"] == str(len(expected))
    assert raw == expected


def test_quiet_sse_stream_stays_open_25s_and_its_heartbeat_arrives(launcher: Launcher) -> None:
    """X-h1-9: silent for 20 s, then a heartbeat; httpx's 5 s default would cut it."""
    sid, _, _ = start_demo(launcher)
    received: list[tuple[float, bytes]] = []
    begin = time.monotonic()
    with launcher.client() as client:
        timeout = httpx.Timeout(5.0, read=30.0)
        with client.stream("GET", "/api/events?quiet=1", headers=cookie(sid), timeout=timeout) as r:
            assert r.status_code == 200
            assert r.headers["content-type"].startswith("text/event-stream")
            for chunk in r.iter_raw():
                received.append((time.monotonic() - begin, chunk))
                if time.monotonic() - begin >= 25:
                    break
    elapsed = time.monotonic() - begin
    assert elapsed >= 25, f"stream ended after {elapsed:.1f}s"
    assert any(b": heartbeat" in chunk for _, chunk in received)
    assert received[0][0] >= 19  # nothing was sent before the quiet period ended


def test_sse_frames_arrive_before_the_stream_ends_and_disconnect_closes_upstream(
    launcher: Launcher, records: Records
) -> None:
    sid, _, _ = start_demo(launcher)
    with launcher.client() as client:
        with client.stream("GET", "/api/events?tick=0.2", headers=cookie(sid)) as response:
            first = next(response.iter_raw())
            assert b"event: hello" in first
    wait_for(lambda: bool(records.all("sse_closed")))


def test_a_dead_child_is_dropped_before_proxying(launcher: Launcher) -> None:
    sid, _, inst = start_demo(launcher)
    directory = inst.directory
    os.kill(inst.proc.pid, signal.SIGKILL)
    wait_for(lambda: inst.proc.poll() is not None)
    with launcher.client() as client:
        response = client.get("/api/echo", headers=cookie(sid))
    assert response.status_code == 401
    assert launcher.registry.get(sid) is None
    assert not directory.exists()


# -- idle, reaper, caps ------------------------------------------------------------


def test_activity_rule() -> None:
    rule = proxy_mod.counts_as_activity
    assert rule("GET", "/api/project", 200)
    assert rule("POST", "/api/runs", 202)
    assert not rule("GET", "/api/events", 200)
    assert not rule("POST", "/api/events/ticket", 200)
    assert not rule("GET", "/api/health", 200)
    assert not rule("POST", "/api/auth", 200)
    assert not rule("GET", "/api/project", 401)
    assert not rule("GET", "/api/project", 403)
    assert not rule("GET", "/", 200)


def test_upstream_401_403_and_the_stream_do_not_reset_idle(
    launcher: Launcher, clock: FakeClock
) -> None:
    sid, _, inst = start_demo(launcher)
    stamped = inst.last_seen
    clock.advance(60)
    with launcher.client() as client:
        for path in ("/api/status/401", "/api/status/403", "/api/health", "/"):
            client.get(path, headers=cookie(sid))
        with client.stream("GET", "/api/events?tick=0.2", headers=cookie(sid)) as r:
            next(r.iter_raw())
        assert inst.last_seen == stamped
        client.get("/api/status/200", headers=cookie(sid))
    assert inst.last_seen == clock.now


def test_idle_reaper_sigterms_and_removes_the_instance_dir(
    launcher: Launcher, clock: FakeClock, records: Records
) -> None:
    sid, _, inst = start_demo(launcher)
    proc, directory = inst.proc, inst.directory
    clock.advance(29 * 60)
    launcher.call(launcher.registry.reap())
    assert launcher.registry.get(sid) is inst and proc.poll() is None
    clock.advance(60)
    launcher.call(launcher.registry.reap())
    assert launcher.registry.get(sid) is None
    assert proc.poll() is not None
    assert records.all("sigterm")
    assert not directory.exists()


def test_sigkill_after_the_grace_period(
    start_launcher: Callable[..., Launcher], clock: FakeClock, records: Records
) -> None:
    launcher = start_launcher("ignore-term", kill_grace=0.5)
    sid, _, inst = start_demo(launcher)
    proc = inst.proc
    clock.advance(31 * 60)
    launcher.call(launcher.registry.reap())
    assert records.all("sigterm")
    assert proc.returncode == -signal.SIGKILL
    assert not inst.directory or not inst.directory.exists()


def test_hard_cap_reaps_an_active_console_at_90_minutes(
    launcher: Launcher, clock: FakeClock
) -> None:
    sid, _, inst = start_demo(launcher)
    with launcher.client() as client:
        for _ in range(9):  # active every 10 minutes
            clock.advance(10 * 60 - 1)
            assert client.get("/api/echo", headers=cookie(sid)).status_code == 200
            launcher.call(launcher.registry.reap())
        assert launcher.registry.get(sid) is inst
        clock.advance(10)
        launcher.call(launcher.registry.reap())
    assert launcher.registry.get(sid) is None


def test_full_demo_is_503(start_launcher: Callable[..., Launcher]) -> None:
    launcher = start_launcher(max_instances=2)
    start_demo(launcher, "203.0.113.1")
    start_demo(launcher, "203.0.113.2")
    with launcher.client("203.0.113.3") as client:
        response = login(client)
    assert response.status_code == 503
    assert "The demo is full; try again in a few minutes." in response.text


def test_max_per_ip(start_launcher: Callable[..., Launcher]) -> None:
    launcher = start_launcher()
    start_demo(launcher, "203.0.113.5")
    with launcher.client("203.0.113.5") as client:  # a second browser, no sid
        response = login(client)
    assert response.status_code == 429
    assert "already running from your network" in response.text
    two = start_launcher(max_per_ip=2)
    start_demo(two, "203.0.113.6")
    start_demo(two, "203.0.113.6")
    assert len(two.registry.active()) == 2


def test_twenty_concurrent_starts_never_exceed_the_cap(
    start_launcher: Callable[..., Launcher], records: Records
) -> None:
    launcher = start_launcher(max_instances=3)

    def attempt(i: int) -> int:
        with launcher.client(f"198.18.0.{i + 1}") as client:
            return login(client).status_code

    with ThreadPoolExecutor(max_workers=20) as pool:
        codes = list(pool.map(attempt, range(20)))
    assert codes.count(303) == 3 and codes.count(503) == 17
    wait_for(lambda: len(launcher.registry.children()) == 3)
    time.sleep(0.5)
    assert len(records.all("start")) == 3
    assert len(launcher.registry.active()) == 3


def test_resume_replaces_the_console_in_the_same_slot(
    start_launcher: Callable[..., Launcher], records: Records
) -> None:
    launcher = start_launcher(max_instances=1)
    sid, token, inst = start_demo(launcher)
    old_pid, old_dir = inst.proc.pid, inst.directory
    with launcher.client() as client:
        assert "Continue your demo" in client.get("/_demo/", headers=cookie(sid)).text
        response = client.post("/_demo/resume", headers={**cookie(sid), "Origin": ORIGIN})
        assert response.status_code == 303 and response.headers["location"] == "/_demo/wait"
        ready = wait_ready(client, sid)
        new_token = ready.headers["location"].removeprefix("/#t=")
        assert new_token and new_token != token
        assert inst.proc.pid != old_pid and not old_dir.exists()
        assert len(launcher.registry.active()) == 1  # the cap of 1 still holds
        # the password with a live sid (the email-link case) does the same
        again = login(client, sid=sid)
        assert again.status_code == 303 and sid_from_or_none(again) is None
        third = wait_ready(client, sid).headers["location"].removeprefix("/#t=")
    assert third not in (token, new_token)
    assert [r["env"]["OPEN_MAESTRO_UI_TOKEN"] for r in records.all("start")] == [
        token,
        new_token,
        third,
    ]


def test_password_less_resume_keeps_the_90_minute_clock(
    launcher: Launcher, clock: FakeClock
) -> None:
    sid, _, inst = start_demo(launcher)
    started = inst.started
    with launcher.client() as client:
        clock.advance(60 * 60)
        client.post("/_demo/resume", headers={**cookie(sid), "Origin": ORIGIN})
        wait_ready(client, sid)
        assert inst.started == started  # resume did not extend the session
        clock.advance(30 * 60)
        response = client.post("/_demo/resume", headers={**cookie(sid), "Origin": ORIGIN})
        assert response.status_code == 200 and "time limit" in response.text
        assert launcher.registry.get(sid) is None
        assert login(client, sid=sid).status_code == 303  # the password starts afresh


def sid_from_or_none(response: httpx.Response) -> str | None:
    return sid_from(response) if "set-cookie" in response.headers else None


def test_spawn_timeout_shows_the_failed_page_and_frees_the_slot(
    start_launcher: Callable[..., Launcher],
) -> None:
    launcher = start_launcher("silent", spawn_timeout=1.0, kill_grace=0.5)
    with launcher.client() as client:
        sid = sid_from(login(client))
        response = wait_ready(client, sid)
    assert response.status_code == 503 and "did not start" in response.text
    assert launcher.registry.active() == []
    assert list((launcher.registry.settings.instance_root).iterdir()) == []


def test_wrong_token_in_the_console_line_fails_the_spawn(
    start_launcher: Callable[..., Launcher],
) -> None:
    launcher = start_launcher("wrong-token", kill_grace=0.5)
    with launcher.client() as client:
        sid = sid_from(login(client))
        assert wait_ready(client, sid).status_code == 503


def test_shutdown_stops_every_console(start_launcher: Callable[..., Launcher]) -> None:
    launcher = start_launcher()
    _, _, inst = start_demo(launcher)
    launcher.stop()
    assert inst.proc.poll() is not None
    assert list(launcher.registry.settings.instance_root.iterdir()) == []


# -- start-up refusals -------------------------------------------------------------


def base_env() -> dict[str, str]:
    return {
        "DEMO_HOST": HOST,
        "DEMO_PASSWORD_HASH": PASSWORD_HASH,
        "DEMO_TRUSTED_PROXY": "172.30.0.2",
    }


def test_settings_defaults_and_refusals() -> None:
    settings = settings_mod.Settings.from_env(base_env())
    assert (settings.max_instances, settings.max_per_ip) == (4, 1)
    assert (settings.idle_minutes, settings.max_minutes, settings.spawn_timeout) == (30, 90, 30.0)
    assert settings.console_idle_exit == 35 and settings.origin == ORIGIN
    qa = settings_mod.Settings.from_env(
        {**base_env(), "DEMO_QA_PASSWORD_HASH": make_hash("qa-test-only", bytes(16))}
    )
    assert auth.verify_password("qa-test-only", qa.password_hashes)
    assert auth.verify_password(PASSWORD, qa.password_hashes)
    bad = [
        {"DEMO_MAX_PER_IP": "3"},
        {"DEMO_MAX_PER_IP": "0"},
        {"DEMO_PASSWORD_HASH": ""},
        {"DEMO_PASSWORD_HASH": "plaintext-password"},
        {"DEMO_PASSWORD_HASH": PASSWORD_HASH.replace("16384", "1000")},
        {"DEMO_QA_PASSWORD_HASH": "scrypt:16384:8:1:00:00"},
        {"DEMO_HOST": "https://demo.test"},
        {"DEMO_HOST": ""},
        {"DEMO_TRUSTED_PROXY": "caddy"},
        {"DEMO_MAX_INSTANCES": "many"},
    ]
    for override in bad:
        with pytest.raises(settings_mod.ConfigError) as excinfo:
            settings_mod.Settings.from_env({**base_env(), **override})
        assert "plaintext-password" not in str(excinfo.value)


def test_refuses_to_start_without_the_h1_console_flags(tmp_path: Path, records: Records) -> None:
    fake = tmp_path / "fake_console.py"
    with pytest.raises(settings_mod.ConfigError, match="--ui-public-origin"):
        settings_mod.check_console((sys.executable, str(fake), "--old"))
    with pytest.raises(settings_mod.ConfigError, match="cannot run"):
        settings_mod.check_console((str(tmp_path / "no-such-maestro"),))
    settings_mod.check_console((sys.executable, str(fake)))  # the new flags: accepted
    settings = make_settings(tmp_path, records)
    old = settings_mod.Settings(
        **{**settings.__dict__, "console_cmd": (sys.executable, str(fake), "--old")}
    )
    with pytest.raises(settings_mod.ConfigError):
        launcher_app.create_app(old)


def test_uvicorn_with_the_dockerfile_flags_logs_no_secret(tmp_path: Path, records: Records) -> None:
    """The real CMD (``--no-access-log`` etc.) in a subprocess: grep its whole stderr."""
    pkg_root = tmp_path / "pkg"
    pkg_root.mkdir()
    (pkg_root / "demo_launcher").symlink_to(LAUNCHER_DIR, target_is_directory=True)
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    env = {
        **base_env(),
        "PATH": os.environ["PATH"],
        "PYTHONPATH": str(pkg_root),
        "DEMO_TRUSTED_PROXY": "127.0.0.1",
        "DEMO_INSTANCE_ROOT": str(tmp_path / "run"),
        "DEMO_CONSOLE_CMD": f"{sys.executable} {tmp_path / 'fake_console.py'} "
        f"--record {records.path}",
    }
    cmd = [
        sys.executable, "-m", "uvicorn", "--factory", "demo_launcher.app:create_app",
        "--host", "127.0.0.1", "--port", str(port),
        "--no-access-log", "--no-server-header", "--no-proxy-headers", "--log-level", "warning",
    ]  # fmt: skip
    proc = subprocess.Popen(cmd, env=env, stderr=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        base = f"http://127.0.0.1:{port}"
        headers = {"Host": HOST, "X-Forwarded-For": "203.0.113.4"}
        with httpx.Client(base_url=base, headers=headers, trust_env=False, timeout=30) as client:
            wait_for(lambda: _up(client), timeout=20)
            assert "server" not in client.get("/_demo/").headers
            assert login(client, "wrong-password-in-log-test").status_code == 401
            response = login(client)
            sid = sid_from(response)
            ready = wait_ready(client, sid)
            token = ready.headers["location"].removeprefix("/#t=")
            client.get("/api/echo?ticket=planted-ticket-value", headers=cookie(sid))
            client.get(
                "/api/events/ticket?ticket=x", headers={"X-Maestro-Session": "planted-session"}
            )
    finally:
        proc.send_signal(signal.SIGTERM)
        out, err = proc.communicate(timeout=30)
    log = (out + err).decode()
    assert '"event":"start"' in log and '"event":"ready"' in log
    for needle in (PASSWORD, PASSWORD_HASH, SALT.hex(), token, sid, "#t=", "ticket", "planted",
                   "wrong-password-in-log-test", "om_session", "X-Maestro-Session"):  # fmt: skip
        assert needle not in log, needle
    assert list((tmp_path / "run").iterdir()) == []  # consoles died with the launcher


def _up(client: httpx.Client) -> bool:
    try:
        return client.get("/_demo/healthz").status_code == 200
    except httpx.HTTPError:
        return False


# -- deploy files ------------------------------------------------------------------


def test_new_password_script_never_prints_the_password(tmp_path: Path) -> None:
    script = DEMO_HOST_DIR / "new-password.sh"
    env_file, secret = tmp_path / ".env", tmp_path / "out" / ".demo-password"
    env_file.write_text("DEMO_HOST=demo.test\nDEMO_PASSWORD_HASH=\nDEMO_MAX_INSTANCES=4\n")
    secret.parent.mkdir()
    secret.write_text("old\n")
    secret.chmod(0o644)  # an old, readable file is replaced, never rewritten in place
    run = subprocess.run(
        ["bash", str(script), "--env-file", str(env_file), str(secret)],
        capture_output=True, text=True, check=True,
    )  # fmt: skip
    password = secret.read_text().strip()
    assert len(password) >= 20
    assert oct(secret.stat().st_mode & 0o777) == "0o600"
    assert oct(env_file.stat().st_mode & 0o777) == "0o600"
    lines = env_file.read_text().splitlines()
    (hash_line,) = [line for line in lines if line.startswith("DEMO_PASSWORD_HASH=")]
    value = hash_line.split("=", 1)[1]
    assert "$" not in value and "DEMO_HOST=demo.test" in lines and "DEMO_MAX_INSTANCES=4" in lines
    assert auth.verify_password(password, (auth.ScryptHash.parse(value),))
    assert password not in run.stdout + run.stderr and value not in run.stdout + run.stderr
    qa_secret = tmp_path / "out" / ".demo-password-qa"
    qa = subprocess.run(
        ["bash", str(script), "--qa", "--env-file", str(env_file), str(qa_secret)],
        capture_output=True, text=True, check=True,
    )  # fmt: skip
    qa_password = qa_secret.read_text().strip()
    settings = settings_mod.Settings.from_env(
        {**dict(line.split("=", 1) for line in env_file.read_text().splitlines()),
         "DEMO_TRUSTED_PROXY": "172.30.0.2"}
    )  # fmt: skip
    assert auth.verify_password(qa_password, settings.password_hashes)
    assert auth.verify_password(password, settings.password_hashes)  # the client one still works
    assert qa_password not in qa.stdout + qa.stderr


@pytest.mark.parametrize("script", ["new-password.sh", "smoke.sh"])
def test_shell_scripts_parse(script: str) -> None:
    subprocess.run(["bash", "-n", str(DEMO_HOST_DIR / script)], check=True)


def _docker_compose() -> list[str] | None:
    if shutil.which("docker") is None:
        return None
    probe = subprocess.run(
        ["docker", "compose", "version"],
        capture_output=True,
        check=False,
        env={**os.environ, "HOME": REAL_HOME},
    )
    return ["docker", "compose"] if probe.returncode == 0 else None


def test_compose_config_validates() -> None:
    compose = _docker_compose()
    if compose is None:
        pytest.skip("docker compose is not installed here; H3/H4 validate on the VM")
    example = DEMO_HOST_DIR / ".env.example"
    env = {**os.environ, "HOME": REAL_HOME, "DEMO_ENV_FILE": str(example)}
    for files in (["docker-compose.yml"], ["docker-compose.yml", "docker-compose.local.yml"]):
        args = [arg for f in files for arg in ("-f", str(DEMO_HOST_DIR / f))]
        result = subprocess.run(
            [*compose, "--env-file", str(example), *args, "config", "--format", "json"],
            capture_output=True, text=True, env=env, check=False, cwd=DEMO_HOST_DIR,
        )  # fmt: skip
        assert result.returncode == 0, result.stderr
        config = json.loads(result.stdout)
        services = config["services"]
        for name in ("caddy", "launcher"):
            service = services[name]
            assert service["restart"] == "unless-stopped"
            assert service["cap_drop"] == ["ALL"]
            assert "no-new-privileges:true" in service["security_opt"]
            assert service["read_only"] is True
            assert service["pids_limit"] and service["mem_limit"]
        launcher, caddy = services["launcher"], services["caddy"]
        assert set(launcher["networks"]) == {"demo"} and "ports" not in launcher
        assert launcher["user"] == "10001:10001"
        assert any(t.startswith("/run/demo:") for t in launcher["tmpfs"])
        assert (
            launcher["environment"]["DEMO_TRUSTED_PROXY"]
            == (caddy["networks"]["demo"]["ipv4_address"])
        )
        assert config["networks"]["demo"]["internal"] is True
        assert caddy["cap_add"] == ["NET_BIND_SERVICE"]
        assert {p["target"] for p in caddy["ports"]} == {80, 443}
        assert all(p["protocol"] == "tcp" for p in caddy["ports"])
        assert "@sha256:" in caddy["image"]
        mode = "internal" if len(files) == 2 else "acme"
        assert caddy["environment"]["DEMO_TLS_MODE"] == mode


@pytest.mark.parametrize("tls_mode", ["acme", "internal"])
def test_caddyfile_validates(tls_mode: str) -> None:
    caddy = shutil.which("caddy")
    if caddy is None:
        pytest.skip("caddy is not installed here; smoke.sh validates it inside the caddy image")
    env = {**os.environ, "DEMO_HOST": "demo.example.com", "DEMO_TLS_MODE": tls_mode}
    config = str(DEMO_HOST_DIR / "Caddyfile")
    result = subprocess.run(
        [caddy, "validate", "--adapter", "caddyfile", "--config", config],
        capture_output=True, text=True, check=False, env=env,
    )  # fmt: skip
    assert result.returncode == 0, result.stderr
    adapted = subprocess.run(
        [caddy, "adapt", "--adapter", "caddyfile", "--config", config],
        capture_output=True, text=True, check=True, env=env,
    )  # fmt: skip
    text = adapted.stdout
    assert '"protocols":["h1","h2"]' in text
    assert '"parameter":"ticket","type":"delete"' in text
    assert '"flush_interval":-1' in text
    assert "max-age=31536000" in text
    assert ('"module":"internal"' in text) is (tls_mode == "internal")


def test_dockerfile_pins_and_hardening() -> None:
    text = (DEMO_HOST_DIR / "Dockerfile").read_text()
    assert "python:3.12-slim@sha256:" in text
    assert "--require-hashes" in text and "sha256sum -c" in text and "--no-deps" in text
    assert "USER demo" in text and "--uid 10001" in text
    for flag in ("--no-access-log", "--no-server-header", "--no-proxy-headers"):
        assert flag in text
    assert "HEALTHCHECK" in text and "/_demo/healthz" in text
    requirements = (DEMO_HOST_DIR / "requirements.txt").read_text()
    assert "--hash=sha256:" in requirements
    for package in ("fastapi==", "uvicorn==", "httpx==", "sse-starlette=="):
        assert package in requirements
    pins = [line for line in requirements.splitlines() if line and line[0].isalnum()]
    assert not [line for line in pins if line.startswith(("open-maestro", "-e", "."))]
