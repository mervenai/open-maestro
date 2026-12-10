"""Shared harness for tests/test_demo_launcher*.py (h1 H2, MAE-310/311).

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
import hashlib
import importlib
import importlib.util
import ipaddress
import json
import os
import socket
import sys
import threading
import time
from collections.abc import Callable, Iterator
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
        elif path == "/api/sleep":
            time.sleep(float(query.partition("=")[2] or 1))
            self.send(200)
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
                attrs = "HttpOnly; Path=/; SameSite=strict; Secure"
                self.send(200, extra=[("Set-Cookie", f"om_session_{PORT}=s; {attrs}")])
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
        self.host = app.state.settings.host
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
        base = {"Host": self.host, "X-Forwarded-For": ip, **headers}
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


@pytest.fixture(name="records")
def records_fixture(tmp_path: Path) -> Records:
    (tmp_path / "fake_console.py").write_text(FAKE_CONSOLE)
    return Records(tmp_path / "records.jsonl")


@pytest.fixture(name="clock")
def clock_fixture() -> FakeClock:
    return FakeClock()


@pytest.fixture(name="start_launcher")
def start_launcher_fixture(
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


@pytest.fixture(name="launcher")
def launcher_fixture(start_launcher: Callable[..., Launcher]) -> Launcher:
    return start_launcher()


def sid_from(response: httpx.Response) -> str:
    cookie = response.headers["set-cookie"]
    assert cookie.startswith(f"{launcher_app.SID_COOKIE}=")
    return cookie.split(";", 1)[0].split("=", 1)[1]


def login(client: httpx.Client, password: str = PASSWORD, sid: str | None = None) -> httpx.Response:
    headers = {"Origin": f"https://{client.headers['host']}"}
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


def start_demo(
    launcher: Launcher, ip: str = "203.0.113.10", *, redeem: bool = True
) -> tuple[str, str, Any]:
    """Log in, wait, redeem the token as the SPA does (unless ``redeem`` is False),
    return (sid, token, instance)."""
    with launcher.client(ip) as client:
        response = login(client)
        assert response.status_code == 303, response.text
        sid = sid_from(response)
        ready = wait_ready(client, sid)
        assert ready.status_code == 303
        location = ready.headers["location"]
        assert location.startswith("/#t=")
        token = location.removeprefix("/#t=")
        if redeem:
            auth_response = client.post("/api/auth", json={"token": token}, headers=cookie(sid))
            assert auth_response.status_code == 200
    return sid, token, launcher.registry.get(sid)


def cookie(sid: str, *extra: str) -> dict[str, str]:
    return {"Cookie": "; ".join([f"{launcher_app.SID_COOKIE}={sid}", *extra])}


def wait_for(predicate: Callable[[], bool], timeout: float = 10) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline, "condition not met in time"
        time.sleep(0.05)


def sid_from_or_none(response: httpx.Response) -> str | None:
    return sid_from(response) if "set-cookie" in response.headers else None


def base_env() -> dict[str, str]:
    return {
        "DEMO_HOST": HOST,
        "DEMO_PASSWORD_HASH": PASSWORD_HASH,
        "DEMO_TRUSTED_PROXY": "172.30.0.2",
    }


def _up(client: httpx.Client) -> bool:
    try:
        return client.get("/_demo/healthz").status_code == 200
    except httpx.HTTPError:
        return False
