"""``maestro --ui`` launcher (MAE-117, MAE-131): flags, missing-extra hint,
and a real server in a subprocess (URL line, health, ui-servers.yaml, SIGINT)."""

from __future__ import annotations

import asyncio
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
import yaml

from open_maestro import cli

_HINT = (
    "Error: the console needs the optional 'ui' extra. "
    "Install it with: pip install 'open-maestro[ui]'"
)
_URL_RE = re.compile(r"Maestro console: (http://127\.0\.0\.1:(\d+)/#t=(\S+))")


def _run_cli(monkeypatch: pytest.MonkeyPatch, *argv: str) -> int:
    monkeypatch.setattr(sys, "argv", ["maestro", *argv])
    return asyncio.run(cli.main_async())


def test_ui_without_extra_prints_hint_and_exits_1(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Why/What: an install without [ui] gets the hint and exit 1, not a traceback.
    Test: this test (fastapi and uvicorn masked in sys.modules)."""
    for name in ("fastapi", "uvicorn"):
        monkeypatch.setitem(sys.modules, name, None)
    assert _run_cli(monkeypatch, "--ui", "--no-browser") == 1
    err = capsys.readouterr().err
    assert _HINT in err
    assert "Traceback" not in err


def test_cli_module_does_not_import_fastapi() -> None:
    """Why/What: the CLI must load without the [ui] extra (bare install).
    Test: a fresh interpreter importing open_maestro.cli has no fastapi/uvicorn modules."""
    code = (
        "import sys, open_maestro.cli; "
        "print(sorted(m for m in ('fastapi','uvicorn','sse_starlette','starlette') "
        "if m in sys.modules))"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    ).stdout
    assert out.strip() == "[]"


@pytest.mark.parametrize("flag", [["--no-browser"], ["--ui-port", "0"], ["--ui-host", "localhost"]])
def test_ui_flags_without_ui_are_argument_errors(
    monkeypatch: pytest.MonkeyPatch, flag: list[str]
) -> None:
    with pytest.raises(SystemExit) as info:
        _run_cli(monkeypatch, *flag)
    assert info.value.code == 2


@pytest.mark.parametrize(
    "other",
    [["--mcp-serve"], ["--serve-dashboard"], ["--serve-remote-dashboard"], ["--interactive"]],
)
def test_ui_is_exclusive_with_other_server_modes(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], other: list[str]
) -> None:
    """Why: --ui returns before --interactive and after --mcp-serve/--serve-dashboard,
    so a combination would silently run only one of them.
    What: argparse error (exit 2) naming --ui; no server starts."""
    with pytest.raises(SystemExit) as info:
        _run_cli(monkeypatch, "--ui", "--no-browser", *other)
    assert info.value.code == 2
    assert "--ui" in capsys.readouterr().err


def test_non_loopback_host_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(SystemExit) as info:
        _run_cli(monkeypatch, "--ui", "--ui-host", "0.0.0.0")
    assert info.value.code == 2


def test_ui_opens_browser_with_token_url(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """Why/What: without --no-browser the token URL is opened, and the server
    entry is recorded while it runs and removed after.
    Test: patched webbrowser.open and Server.serve."""
    pytest.importorskip("fastapi")
    import uvicorn

    opened: list[str] = []
    seen: list[object] = []
    monkeypatch.setattr("webbrowser.open", lambda url, *a, **k: opened.append(url) or True)

    async def fake_serve(self: uvicorn.Server, sockets: list[object] | None = None) -> None:
        self.started = True
        seen.append(yaml.safe_load((Path.home() / ".open-maestro" / "ui-servers.yaml").read_text()))

    monkeypatch.setattr(uvicorn.Server, "serve", fake_serve)
    assert _run_cli(monkeypatch, "--ui") == 0
    match = _URL_RE.search(capsys.readouterr().err)
    assert match is not None
    assert opened == [match.group(1)]
    entry = seen[0]["servers"][0]  # type: ignore[index]
    assert entry["pid"] == os.getpid()
    assert entry["port"] == int(match.group(2))
    assert entry["path"] == str(tmp_path.resolve())
    assert "token" not in entry
    servers = yaml.safe_load((Path.home() / ".open-maestro" / "ui-servers.yaml").read_text())
    assert servers == {"servers": []}


def test_ui_uses_token_from_environment(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Why: a console spawned by the Projects picker gets its token via the
    environment, never argv (build plan A5). What: the URL carries that token
    and the variable is removed so child processes do not inherit it."""
    pytest.importorskip("fastapi")
    import uvicorn

    async def fake_serve(self: uvicorn.Server, sockets: list[object] | None = None) -> None:
        self.started = True

    monkeypatch.setattr(uvicorn.Server, "serve", fake_serve)
    monkeypatch.setenv("OPEN_MAESTRO_UI_TOKEN", "from-env")
    assert _run_cli(monkeypatch, "--ui", "--no-browser") == 0
    assert "#t=from-env" in capsys.readouterr().err
    assert "OPEN_MAESTRO_UI_TOKEN" not in os.environ


def _wait_for_url(proc: subprocess.Popen[str], timeout: float) -> re.Match[str]:
    deadline = time.monotonic() + timeout
    assert proc.stderr is not None
    while time.monotonic() < deadline:
        line = proc.stderr.readline()
        if not line and proc.poll() is not None:
            break
        match = _URL_RE.search(line)
        if match:
            return match
    proc.kill()
    raise AssertionError(f"no console URL on stderr within {timeout}s")


def test_ui_server_subprocess_end_to_end(tmp_path: Path) -> None:
    """Why: proves the real in-process uvicorn on Maestro's loop, the bound
    port, the registry entry and a clean Ctrl+C. What: start `maestro --ui
    --no-browser --ui-port 0`, read the URL from stderr, GET /api/health, check
    ui-servers.yaml, send SIGINT, expect exit 0 and the entry removed.
    Test: this test."""
    pytest.importorskip("fastapi")
    import httpx

    servers_file = Path.home() / ".open-maestro" / "ui-servers.yaml"
    proc = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import sys; from open_maestro.cli import main; sys.exit(main())",
            "--ui",
            "--no-browser",
            "--ui-port",
            "0",
        ],
        cwd=tmp_path,
        stderr=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        text=True,
        env={**os.environ, "HOME": str(Path.home())},
    )
    try:
        match = _wait_for_url(proc, timeout=10)
        port = int(match.group(2))
        resp = httpx.get(f"http://127.0.0.1:{port}/api/health", timeout=5)
        assert resp.status_code == 200
        assert resp.json()["status"] == "ok"
        assert httpx.get(f"http://127.0.0.1:{port}/api/project", timeout=5).status_code == 401
        entries = yaml.safe_load(servers_file.read_text())["servers"]
        assert {"pid": proc.pid, "port": port, "path": str(tmp_path.resolve())}.items() <= (
            entries[0].items()
        )
        proc.send_signal(signal.SIGINT)
        assert proc.wait(timeout=10) == 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    assert yaml.safe_load(servers_file.read_text()) == {"servers": []}
    assert proc.stderr is not None
    assert "Traceback" not in proc.stderr.read()


def test_ui_port_in_use_exits_1(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Why/What: a busy --ui-port is a clear error and exit 1, not a traceback.
    Test: occupy a port with a listening socket, then ask for it."""
    pytest.importorskip("fastapi")
    import socket

    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        port = busy.getsockname()[1]
        assert _run_cli(monkeypatch, "--ui", "--no-browser", "--ui-port", str(port)) == 1
    assert "could not start the console" in capsys.readouterr().err


def test_ui_startup_failure_exits_1(monkeypatch: pytest.MonkeyPatch) -> None:
    """Why/What: if uvicorn never starts (lifespan error), --ui must not report success.
    Test: Server.serve returns without setting started -> exit 1."""
    pytest.importorskip("fastapi")
    import uvicorn

    async def failed_serve(self: uvicorn.Server, sockets: list[object] | None = None) -> None:
        return None

    monkeypatch.setattr(uvicorn.Server, "serve", failed_serve)
    assert _run_cli(monkeypatch, "--ui", "--no-browser") == 1
