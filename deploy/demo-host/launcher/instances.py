"""One demo console per visitor: spawn, registry, caps and the reaper (DN-h1.4/6/8/11).

Each visitor (sid) owns at most one entry. An entry counts against
``DEMO_MAX_INSTANCES`` and ``DEMO_MAX_PER_IP`` from the moment it is reserved
(synchronously, before any ``await``) until its console is gone, so concurrent
starts can never overshoot a cap. A resume replaces the console **inside the
same entry**, so it never counts twice.

Every console runs in its own instance directory ``<root>/<random id>``
(``home/``, ``tmp/`` and a 0600 ``console.log``), with an environment built from
an allowlist; the directory is removed after any exit, which also removes the
``maestro-demo-*`` copy a SIGKILL would otherwise leak (``TMPDIR`` points there).
The directory name is random and unrelated to the sid, because the sid is a
bearer credential and paths are visible to every process in the container.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import resource
import secrets
import shutil
import signal
import subprocess
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

from open_maestro.ui.consoles import CONSOLE_LINE
from open_maestro.ui.launch import TOKEN_ENV

from .logs import fingerprint, log_event
from .settings import Settings

#: Environment variables a console inherits from the launcher (DN-h1.6). Everything
#: else (``DEMO_PASSWORD_HASH``, ``HCLOUD_TOKEN``, ``OLLAMA_HOST``, ...) is dropped.
CHILD_ENV_PASSTHROUGH = ("PATH", "LANG")
#: How long a failed entry is kept so ``/_demo/wait`` can show the failed page.
FAILED_TTL_S = 120.0
#: A console's log is truncated once it is ready (the line carries the launch token)
#: and again by the reaper above this size, so no console can fill the shared tmpfs.
LOG_CAP_BYTES = 1 << 20
#: The OOM killer's preference for a console over the launcher (0): one visitor's
#: memory spike kills a console, never the process holding every sid (critique F6).
CONSOLE_OOM_SCORE_ADJ = 500
_POLL_S = 0.1

Clock = Callable[[], float]


class State(Enum):
    """Why: the wait page, the proxy and the caps each need the entry's phase.
    What: STARTING (spawning) -> READY (routable) -> STOPPING; FAILED holds no slot.
    Test: a reserved entry is STARTING; a spawn that times out ends FAILED."""

    STARTING = "starting"
    READY = "ready"
    STOPPING = "stopping"
    FAILED = "failed"


class CapacityError(Exception):
    """Why: the start route maps a full demo to 503 and a busy IP to 429.
    What: ``per_ip`` tells which cap refused the reservation.
    Test: reserve beyond DEMO_MAX_INSTANCES raises it with per_ip False."""

    def __init__(self, *, per_ip: bool) -> None:
        super().__init__("per_ip" if per_ip else "full")
        self.per_ip = per_ip


@dataclass(eq=False)
class Instance:
    """One visitor's slot and (at most) one console process in it.

    Why: the proxy routes by sid and the reaper ages slots by ``last_seen``/``started``.
    What: mutable record; ``token`` is the launch token until ``/_demo/wait`` hands it
    out once, then None.
    Test: Registry.reserve returns one in STARTING with no process.
    """

    sid: str
    ip_key: str
    started: float
    last_seen: float
    state: State = State.STARTING
    proc: subprocess.Popen[bytes] | None = None
    port: int | None = None
    directory: Path | None = None
    token: str | None = None
    #: When the current console became READY, and whether its token was redeemed
    #: through the proxy (``POST /api/auth`` 200); unredeemed past the spawn timeout,
    #: the console is stopped so the token does not linger (critique F5).
    ready_at: float | None = None
    session_opened: bool = False
    #: In-flight proxied requests and open event streams (critique F3).
    requests: int = 0
    streams: int = 0
    task: asyncio.Task[None] | None = field(default=None, repr=False)

    @property
    def tag(self) -> str:
        """Why/What: the sid as a log-safe fingerprint. Test: 8 hex chars."""
        return fingerprint(self.sid)

    def acquire(self, *, stream: bool, max_requests: int, max_streams: int) -> bool:
        """Why: the per-visitor caps hold under concurrency only if the slot is taken
        before the first ``await`` (critique F3).
        What: False at a cap; otherwise counts the request (and stream).
        Test: 10 concurrent stream opens with max_streams 4 -> exactly 4 admitted."""
        if self.requests >= max_requests or (stream and self.streams >= max_streams):
            return False
        self.requests += 1
        self.streams += stream
        return True

    def release(self, *, stream: bool) -> None:
        """Why/What: undo :meth:`acquire` once the response is finished.
        Test: open then close a stream -> requests and streams back to 0."""
        self.requests = max(0, self.requests - 1)
        self.streams = max(0, self.streams - stream)


def child_env(home: Path, tmp: Path, token: str, source: Mapping[str, str]) -> dict[str, str]:
    """Why: a console must never see the launcher's secrets or model endpoints (DN-h1.6).
    What: PATH and LANG from ``source`` plus HOME, TMPDIR and the one-shot token.
    Test: a source with DEMO_PASSWORD_HASH and HCLOUD_TOKEN -> neither key in the result.
    """
    env = {key: source[key] for key in CHILD_ENV_PASSTHROUGH if key in source}
    env.update({"HOME": str(home), "TMPDIR": str(tmp), TOKEN_ENV: token})
    return env


def confine(pid: int, max_bytes: int, *, proc_root: Path = Path("/proc")) -> None:
    """Why: consoles share the launcher's cgroup and tmpfs (critique F6).
    What: raises the console's ``oom_score_adj`` to :data:`CONSOLE_OOM_SCORE_ADJ`
    (raising needs no privilege) and caps one file at ``max_bytes`` (RLIMIT_FSIZE);
    both are inherited by the console's children. A no-op where unsupported (macOS).
    Test: a fake proc root gets "500"; on Linux prlimit reads back the cap."""
    with contextlib.suppress(OSError):
        (proc_root / str(pid) / "oom_score_adj").write_text(str(CONSOLE_OOM_SCORE_ADJ))
    if hasattr(resource, "prlimit"):
        with contextlib.suppress(OSError, ValueError):
            resource.prlimit(pid, resource.RLIMIT_FSIZE, (max_bytes, max_bytes))


def _disk_bytes(directory: Path) -> int:
    """Why/What: bytes held under an instance directory (tmpfs pages are memory).
    Test: a 300 KiB file -> at least 300 KiB."""
    total = 0
    for root, _, files in os.walk(directory):
        for name in files:
            with contextlib.suppress(OSError):
                total += os.lstat(os.path.join(root, name)).st_size
    return total


def _signal(proc: subprocess.Popen[bytes], sig: signal.Signals) -> None:
    """Why/What: signal the console's whole process group (it runs in its own session).
    Test: covered by the reaper tests (a SIGTERM-ignoring fake gets SIGKILL)."""
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(proc.pid, sig)


async def _wait_exit(proc: subprocess.Popen[bytes], timeout: float) -> bool:
    """Why/What: poll (never block the loop) until the process exits; True if it did.
    Test: a sleeping child with timeout 0.2 -> False."""
    deadline = time.monotonic() + timeout
    while proc.poll() is None:
        if time.monotonic() >= deadline:
            return False
        await asyncio.sleep(_POLL_S)
    return True


class Registry:
    """sid -> :class:`Instance`, with the caps, spawning and reaping.

    Why: the single owner of console processes, so no path can leak one (DN-h1.6).
    What: ``reserve`` (sync), ``launch``/``restart`` (spawn in the slot), ``routable``
    (poll-then-route), ``touch`` (activity), ``reap`` (idle, max age, dead), ``shutdown``.
    Test: tests/test_demo_launcher.py with a fake console and an injected clock.
    """

    def __init__(
        self,
        settings: Settings,
        *,
        clock: Clock = time.monotonic,
        environ: Mapping[str, str] | None = None,
    ) -> None:
        self.settings = settings
        self.clock = clock
        self._environ = os.environ if environ is None else environ
        self._by_sid: dict[str, Instance] = {}

    # -- lookup --------------------------------------------------------------------

    def get(self, sid: str | None) -> Instance | None:
        """Why/What: the entry for a sid (any state), or None. Test: unknown sid -> None."""
        return self._by_sid.get(sid) if sid else None

    def active(self) -> list[Instance]:
        """Why: what counts against the caps. What: every entry not FAILED.
        Test: a FAILED entry is excluded."""
        return [i for i in self._by_sid.values() if i.state is not State.FAILED]

    def children(self) -> list[subprocess.Popen[bytes]]:
        """Why/What: running console processes (for tests and /_demo/healthz).
        Test: after one ready start -> one entry."""
        return [i.proc for i in self._by_sid.values() if i.proc and i.proc.poll() is None]

    async def routable(self, sid: str | None) -> Instance | None:
        """Why: never route a sid to a dead console's port, which the kernel may reuse
        (DN-h1.7). What: the READY entry whose process is alive; a dead one is dropped.
        Test: kill the fake console -> None and its directory is removed.
        """
        inst = self.get(sid)
        if inst is None or inst.state is not State.READY:
            return None
        if inst.proc is None or inst.proc.poll() is not None:
            await self.stop(inst, "exited")
            return None
        return inst

    def expired(self, inst: Instance) -> bool:
        """Why/What: True once the slot is older than ``max_minutes`` (OQ-h1-4).
        Test: advance the clock 90 min -> True."""
        return self.clock() - inst.started >= self.settings.max_minutes * 60

    def touch(self, inst: Instance) -> None:
        """Why/What: stamp activity per DN-h1.4 (the caller applies the rule).
        Test: after touch, last_seen equals the clock."""
        inst.last_seen = self.clock()

    # -- slots -----------------------------------------------------------------------

    def reserve(self, ip_key: str) -> Instance:
        """Why: the caps hold under concurrency only if checking and taking a slot
        happen with no ``await`` in between (DN-h1.8, critique 6).
        What: a new STARTING entry with a fresh 256-bit sid, or :class:`CapacityError`.
        Test: max_per_ip=1 -> the second reserve from one key raises per_ip=True.
        """
        active = self.active()
        if sum(1 for i in active if i.ip_key == ip_key) >= self.settings.max_per_ip:
            raise CapacityError(per_ip=True)
        if len(active) >= self.settings.max_instances:
            raise CapacityError(per_ip=False)
        now = self.clock()
        inst = Instance(sid=secrets.token_urlsafe(32), ip_key=ip_key, started=now, last_seen=now)
        self._by_sid[inst.sid] = inst
        return inst

    def launch(self, inst: Instance) -> None:
        """Why: the start route answers at once and the wait page polls (DN-h1.6).
        What: spawns the console for a reserved entry in a background task.
        Test: after launch and a short wait the fake is READY with a port.
        """
        inst.task = asyncio.create_task(self._spawn(inst))

    def restart(self, inst: Instance, *, fresh: bool) -> bool:
        """Why: a returning visitor cannot recover a one-shot token, so resume gives a
        fresh console in the same slot (DN-h1.11).
        What: False when the entry is already starting or stopping; otherwise marks it
        STARTING (not routable) and replaces the console in a background task. The old
        process stays on the entry until it is gone, so a cancelled restart cannot leak
        it. ``fresh`` (the password was given) restarts the 90-minute clock; a
        password-less resume keeps it.
        Test: restart a READY entry -> new pid, same sid, same slot count, new token.
        """
        if inst.state in (State.STARTING, State.STOPPING):
            return False
        inst.state, inst.port, inst.token = State.STARTING, None, None
        inst.ready_at, inst.session_opened = None, False
        inst.last_seen = self.clock()
        if fresh:
            inst.started = inst.last_seen

        async def _replace() -> None:
            log_event("stop", sid=inst.tag, reason="resume", pid=inst.proc and inst.proc.pid)
            await self._terminate(inst.proc, inst.directory)
            inst.proc, inst.directory = None, None
            await self._spawn(inst)

        inst.task = asyncio.create_task(_replace())
        return True

    # -- process lifecycle -----------------------------------------------------------

    def _argv(self) -> list[str]:
        s = self.settings
        return [
            *s.console_cmd,
            "--ui",
            "--demo",
            "--no-browser",
            "--no-memory",
            "--skip-sync",
            "--ui-host",
            "127.0.0.1",
            "--ui-port",
            "0",
            "--ui-public-origin",
            s.origin,
            "--ui-idle-exit",
            str(s.console_idle_exit),
        ]

    async def _spawn(self, inst: Instance) -> None:
        """Why/What: start one console in a fresh instance directory and wait up to
        ``spawn_timeout`` for its ``Maestro console:`` line on stderr (launch.py prints
        it once the socket listens). Success -> READY with port and token; otherwise
        the process is killed, the directory removed and the entry FAILED (no slot).
        Test: a fake that never prints the line -> FAILED after the timeout.
        """
        token = secrets.token_urlsafe(32)
        directory = self.settings.instance_root / secrets.token_hex(8)
        started = time.monotonic()
        proc: subprocess.Popen[bytes] | None = None
        try:
            home, tmp = directory / "home", directory / "tmp"
            for path in (directory, home, tmp):
                path.mkdir(mode=0o700, parents=path is directory)
            log_path = directory / "console.log"
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_APPEND
            fd = os.open(log_path, flags, 0o600)
            try:
                proc = subprocess.Popen(
                    self._argv(),
                    stdin=subprocess.DEVNULL,
                    stdout=fd,
                    stderr=fd,
                    cwd=directory,
                    env=child_env(home, tmp, token, self._environ),
                    start_new_session=True,
                    close_fds=True,
                )
            finally:
                os.close(fd)
            inst.proc, inst.directory = proc, directory
            confine(proc.pid, self.settings.instance_max_bytes)
            log_event("spawn", sid=inst.tag, ip=fingerprint(inst.ip_key), pid=proc.pid)
            port = await self._await_console_line(proc, log_path, token)
        except OSError as exc:
            log_event("spawn_failed", sid=inst.tag, reason=type(exc).__name__)
            port = None
        if port is None:
            await self._terminate(proc, directory)
            inst.state, inst.proc, inst.directory = State.FAILED, None, None
            return
        with contextlib.suppress(OSError):
            os.truncate(directory / "console.log", 0)  # drop the line with the token
        inst.port, inst.token, inst.state = port, token, State.READY
        inst.last_seen = inst.ready_at = self.clock()
        log_event(
            "ready",
            sid=inst.tag,
            port=port,
            pid=proc.pid if proc else None,
            seconds=round(time.monotonic() - started, 2),
        )

    async def _await_console_line(
        self, proc: subprocess.Popen[bytes], log_path: Path, token: str
    ) -> int | None:
        """Why/What: the port from ``CONSOLE_LINE`` in the child's stderr file, None on
        exit, timeout or a URL whose token is not ours. The line is never logged.
        Test: the fake prints the line -> its port."""
        deadline = time.monotonic() + self.settings.spawn_timeout
        while time.monotonic() < deadline:
            match = CONSOLE_LINE.search(log_path.read_text(errors="replace"))
            if match:
                if not match.group(1).endswith(f"#t={token}"):
                    log_event("spawn_failed", reason="token_mismatch", pid=proc.pid)
                    return None
                return int(match.group(2))
            if proc.poll() is not None:
                log_event("spawn_failed", reason="exited", pid=proc.pid, code=proc.returncode)
                return None
            await asyncio.sleep(_POLL_S)
        log_event("spawn_failed", reason="timeout", pid=proc.pid)
        return None

    async def _terminate(
        self, proc: subprocess.Popen[bytes] | None, directory: Path | None
    ) -> None:
        """Why: graceful first (the console removes its temp copy), forced after the
        grace period, and the instance directory always goes (DN-h1.6, X-h1-8).
        What: SIGTERM, wait ``kill_grace``, SIGKILL, then ``rmtree(directory)``.
        Test: a SIGTERM-ignoring fake is SIGKILLed and its directory removed.
        """
        if proc is not None and proc.poll() is None:
            _signal(proc, signal.SIGTERM)
            if not await _wait_exit(proc, self.settings.kill_grace):
                _signal(proc, signal.SIGKILL)
                await _wait_exit(proc, 5.0)
        if directory is not None:
            await asyncio.to_thread(shutil.rmtree, directory, True)

    async def stop(self, inst: Instance, reason: str) -> None:
        """Why: one path for idle, max age, shutdown and dead consoles.
        What: STOPPING (still counted, not routable), terminate, then remove the entry.
        Test: stop(inst, "idle") -> entry gone, directory gone, child reaped.
        """
        if inst.state is State.STOPPING:
            return
        inst.state = State.STOPPING
        log_event("stop", sid=inst.tag, reason=reason, pid=inst.proc and inst.proc.pid)
        await self._terminate(inst.proc, inst.directory)
        if self._by_sid.get(inst.sid) is inst:
            del self._by_sid[inst.sid]

    async def reap(self) -> None:
        """Why: abandoned consoles must not hold slots, memory or a live token
        (DN-h1.4, OQ-h1-4, critique F5/F6).
        What: stops READY entries that are dead, older than ``max_minutes``, idle for
        ``idle_minutes``, unredeemed ``spawn_timeout`` after ready, or over
        ``instance_max_bytes`` on disk; caps the console log; forgets FAILED entries.
        Test: advance the fake clock 30 min -> the console gets SIGTERM, dir removed.
        """
        now = self.clock()
        idle_s = self.settings.idle_minutes * 60
        stops = []
        measured = [i for i in self._by_sid.values() if i.state is State.READY and i.directory]
        sizes = await asyncio.gather(
            *(asyncio.to_thread(_disk_bytes, i.directory) for i in measured if i.directory)
        )
        size_of = {i.sid: size for i, size in zip(measured, sizes, strict=True)}
        for inst in list(self._by_sid.values()):
            if inst.state is State.FAILED:
                if now - inst.started >= FAILED_TTL_S:
                    self._by_sid.pop(inst.sid, None)
                continue
            if inst.state is not State.READY:
                continue
            if inst.proc is None or inst.proc.poll() is not None:
                stops.append(self.stop(inst, "exited"))
            elif self.expired(inst):
                stops.append(self.stop(inst, "max_age"))
            elif now - inst.last_seen >= idle_s:
                stops.append(self.stop(inst, "idle"))
            elif not inst.session_opened and now - (inst.ready_at or now) >= (
                self.settings.spawn_timeout
            ):
                stops.append(self.stop(inst, "token_unused"))
            elif size_of.get(inst.sid, 0) > self.settings.instance_max_bytes:
                stops.append(self.stop(inst, "quota"))
            elif inst.directory is not None:
                log = inst.directory / "console.log"
                with contextlib.suppress(OSError):
                    if log.stat().st_size > LOG_CAP_BYTES:
                        os.truncate(log, 0)
        await asyncio.gather(*stops)

    async def run_reaper(self) -> None:
        """Why/What: the lifespan task: :meth:`reap` every ``reap_interval`` seconds.
        Test: indirectly (tests call reap() with a fake clock)."""
        while True:
            await asyncio.sleep(self.settings.reap_interval)
            try:
                await self.reap()
            except Exception as exc:  # the reaper must survive one bad entry
                log_event("reap_error", error=type(exc).__name__)

    async def shutdown(self) -> None:
        """Why: a launcher restart drops every sid, so its consoles must die with it.
        What: cancels pending spawns and stops every entry.
        Test: after shutdown no child is alive and the instance root is empty."""
        for inst in list(self._by_sid.values()):
            if inst.task and not inst.task.done():
                inst.task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await inst.task
        await asyncio.gather(*(self.stop(i, "shutdown") for i in list(self._by_sid.values())))
