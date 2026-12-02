"""Live consoles and spawning one per project (MAE-119; design §7.3).

One project per process: the Projects picker either reuses a running
``maestro --ui`` listed in ``~/.open-maestro/ui-servers.yaml`` or spawns
``maestro --ui --no-browser --ui-port 0`` with ``cwd=<project>``.

Pure Python (no FastAPI). ``ui-servers.yaml`` is written by
:mod:`open_maestro.ui.launch`; this module reads it and prunes dead pids.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import secrets
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from open_maestro.turns.lock import pid_alive
from open_maestro.ui.launch import TOKEN_ENV, _read_servers, _write_servers, servers_file

logger = logging.getLogger(__name__)

UI_LOGS_DIRNAME = "ui-logs"
#: How long :func:`spawn_console` waits for the child's ``Maestro console:`` line.
SPAWN_TIMEOUT_S = 10.0
#: The line ``maestro --ui`` prints to stderr once its socket is bound (``launch.serve_ui``).
CONSOLE_LINE = re.compile(r"Maestro console: (http://[^\s/]+:(\d+)/#t=\S+)")
_TOKEN_IN_URL = re.compile(r"#t=\S+")
_LOG_TAIL_LINES = 20


class LiveServer(BaseModel):
    """A running ``maestro --ui`` process serving one project (from ``ui-servers.yaml``)."""

    #: Response schema (console contract, DN-e2-10): defaulted fields are always sent.
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    port: int
    pid: int


def live_servers(*, prune: bool = True) -> dict[str, LiveServer]:
    """Why: the picker reuses a running console instead of spawning a second one (§7.3).
    What: maps each served project path to its newest ``ui-servers.yaml`` entry whose
    pid is alive (``turns.lock.pid_alive``). With ``prune``, entries with a dead pid
    are dropped from the file (best effort; ``launch.record_server`` leaves that here).
    Test: an entry with os.getpid() is returned; one with a reaped pid is pruned.
    """
    path = servers_file()
    servers = _read_servers(path)
    alive = [s for s in servers if isinstance(s.get("pid"), int) and pid_alive(s["pid"])]
    if prune and len(alive) < len(servers):
        try:
            _write_servers(path, alive)
        except OSError:
            logger.debug("Could not prune %s", path, exc_info=True)
    found: dict[str, LiveServer] = {}
    for server in alive:
        if isinstance(server.get("port"), int) and isinstance(server.get("path"), str):
            found[server["path"]] = LiveServer(port=server["port"], pid=server["pid"])
    return found


class SpawnError(RuntimeError):
    """Why: the open route maps a failed spawn to 502 and a slow one to 504.
    What: carries a token-free ``log_tail`` and whether the wait ``timed_out``.
    Test: a child that never prints the console line -> timed_out is True.
    """

    def __init__(self, message: str, log_tail: str, *, timed_out: bool) -> None:
        super().__init__(message)
        self.log_tail = log_tail
        self.timed_out = timed_out


@dataclass(frozen=True)
class SpawnedConsole:
    """What: the URL (with its ``#t=`` token), port and pid of a spawned console."""

    url: str
    port: int
    pid: int
    log_path: Path


def ui_log_path(project_id: str) -> Path:
    """Why/What: per-project spawn log ``~/.open-maestro/ui-logs/<id>.log`` (resolved per call).
    Test: ui_log_path("a-1").name == "a-1.log"."""
    return Path.home() / ".open-maestro" / UI_LOGS_DIRNAME / f"{project_id}.log"


def console_command() -> list[str]:
    """Why: the child must run the same install as this process.
    What: ``maestro --ui --no-browser --ui-port 0``, using the ``maestro`` script next
    to ``sys.executable`` when present, else the one on PATH. No token in argv.
    Test: ends with the four flags; no item contains "#t=".
    """
    sibling = Path(sys.executable).with_name("maestro")
    exe = str(sibling) if sibling.exists() else (shutil.which("maestro") or "maestro")
    return [exe, "--ui", "--no-browser", "--ui-port", "0"]


def _log_tail(log_path: Path) -> str:
    """Why: error responses explain a failed child without leaking its token.
    What: the last lines of the log with any ``#t=...`` redacted. Test: token absent."""
    try:
        text = log_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    lines = text.splitlines()[-_LOG_TAIL_LINES:]
    return "\n".join(_TOKEN_IN_URL.sub("#t=<redacted>", line) for line in lines)


def _start(path: Path, log_path: Path) -> subprocess.Popen[bytes]:
    """Why: the child outlives this request (and survives Ctrl+C in this terminal).
    What: Popen of :func:`console_command` detached via ``start_new_session``, with
    ``cwd=path``, a fresh token in ``OPEN_MAESTRO_UI_TOKEN`` (``ps`` shows argv, not
    env) and stdout/stderr into ``log_path`` (truncated, mode 0600: it holds the URL).
    Test: patched Popen records cwd, env and argv.
    """
    log_path.parent.mkdir(parents=True, exist_ok=True)
    env = {k: v for k, v in os.environ.items() if k != "MAESTRO_PROJECT_ROOT"}
    env[TOKEN_ENV] = secrets.token_urlsafe(32)
    fd = os.open(log_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.fchmod(fd, 0o600)
    with os.fdopen(fd, "wb") as log:
        try:
            return subprocess.Popen(
                console_command(),
                cwd=path,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        except OSError as exc:
            raise SpawnError(f"Could not start the console: {exc}", "", timed_out=False) from exc


async def spawn_console(
    path: Path, project_id: str, *, timeout: float | None = None, poll: float = 0.1
) -> SpawnedConsole:
    """Why: one project per process (§7.3), so opening another project starts its server.
    What: starts the child (:func:`_start`), then polls its log for the
    ``Maestro console:`` line without blocking the event loop. Raises
    :class:`SpawnError` if the child cannot start or exits first, or (``timed_out``;
    the child is terminated) after ``timeout`` seconds (default
    :data:`SPAWN_TIMEOUT_S`, read per call).
    Test: tests/test_ui_projects.py with ``subprocess.Popen`` patched.
    """
    log_path = ui_log_path(project_id)
    proc = _start(path, log_path)
    loop = asyncio.get_running_loop()
    timeout = SPAWN_TIMEOUT_S if timeout is None else timeout
    deadline = loop.time() + timeout
    while True:
        try:
            match = CONSOLE_LINE.search(log_path.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            match = None
        if match:
            return SpawnedConsole(match.group(1), int(match.group(2)), proc.pid, log_path)
        code = proc.poll()
        if code is not None:
            message = f"The console for {path} exited with code {code} before it was ready."
            raise SpawnError(message, _log_tail(log_path), timed_out=False)
        if loop.time() >= deadline:
            proc.terminate()
            message = f"The console for {path} did not start within {timeout:g} s."
            raise SpawnError(message, _log_tail(log_path), timed_out=True)
        await asyncio.sleep(poll)
