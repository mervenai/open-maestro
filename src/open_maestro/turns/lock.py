"""Cross-surface run lock: ``.open-maestro/run.lock`` (MAE-116, design §7.8).

One turn per project at a time, whichever surface starts it (REPL, web UI,
one-shot CLI). The lock file holds JSON ``{pid, surface, run_id, started}``.

- **Acquire** creates the file atomically and exclusively. The JSON is written
  to a private temp file first and then hard-linked to ``run.lock``
  (``os.link`` fails with ``EEXIST`` exactly like ``O_CREAT|O_EXCL``), so a
  reader never sees a half-written lock and mistakes it for an unparsable one.
- **Held**: if the file exists and its pid is alive (``os.kill(pid, 0)``
  succeeds or fails with ``EPERM``), ``RunLockHeld`` is raised at once. The
  lock never blocks or waits.
- **Stale**: a dead pid (``ESRCH``) or an unparsable file is reclaimed with a
  warning, and the acquire proceeds. The file is removed only if it still has
  the bytes judged stale, so two reclaimers cannot delete each other's lock.
- **Release** removes the file only while it still holds our pid and run id;
  it is idempotent.

A pid reused by an unrelated live process looks alive; the refusal message
tells the operator to remove the file in that case.
"""

from __future__ import annotations

import contextlib
import errno
import json
import logging
import os
import tempfile
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import TracebackType

from open_maestro.turns.models import Surface, check_surface

logger = logging.getLogger(__name__)

LOCK_FILENAME = "run.lock"
LOCK_RELPATH = f".open-maestro/{LOCK_FILENAME}"
_MAX_ATTEMPTS = 3


@dataclass(frozen=True)
class LockHolder:
    """Why/What: the lock file's content: who holds the project's run slot.
    Test: LockHolder(1, "repl", "r1", "t").to_json() round-trips via from_json.
    """

    pid: int
    surface: str
    run_id: str
    started: str

    def to_json(self) -> str:
        """Why/What: the on-disk form. Test: json.loads(...)["pid"] == pid."""
        return json.dumps(asdict(self), sort_keys=True)

    @classmethod
    def from_json(cls, raw: bytes) -> LockHolder | None:
        """Why: a corrupt or foreign file must read as "stale", not crash.
        What: parses the JSON; None when it is not a well-formed holder.
        Test: from_json(b"garbage") is None; from_json(b'{"pid": "x"}') is None.
        """
        try:
            data = json.loads(raw)
            holder = cls(
                pid=data["pid"],
                surface=str(data["surface"]),
                run_id=str(data["run_id"]),
                started=str(data["started"]),
            )
        except (ValueError, TypeError, KeyError):
            return None
        if not isinstance(holder.pid, int) or isinstance(holder.pid, bool) or holder.pid <= 0:
            return None
        return holder


def refusal_message(holder: LockHolder) -> str:
    """Why: the REPL, headless callers and the CLI must say the same thing.
    What: the operator-facing refusal for a held lock.
    Test: contains "pid 42", "surface ui" and LOCK_RELPATH.
    """
    return (
        f"Another Maestro run is active in this project (pid {holder.pid}, "
        f"surface {holder.surface}, started {holder.started}). "
        f"Wait for it or remove {LOCK_RELPATH} if it is stale."
    )


class RunLockHeld(Exception):  # noqa: N818 - named for what it reports
    """Why/What: raised by ``RunLock.acquire`` when a live process holds the
    lock; ``holder`` carries its fields, ``str(exc)`` the refusal message.
    Test: a second acquire in one process raises it with holder.pid == os.getpid().
    """

    def __init__(self, holder: LockHolder) -> None:
        self.holder = holder
        super().__init__(refusal_message(holder))

    @property
    def message(self) -> str:
        """Why/What: the refusal text (same as ``str(exc)``)."""
        return str(self)


def pid_alive(pid: int) -> bool:
    """Why: a lock whose owner died must not wedge the project forever.
    What: True unless signalling ``pid`` fails with ESRCH (EPERM = alive).
    Test: pid_alive(os.getpid()) is True; a reaped child's pid is False.
    """
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError as exc:
        return exc.errno != errno.ESRCH
    return True


class LockHandle:
    """Why/What: one acquired lock; ``release()`` (or leaving the ``with``
    block, including on CancelledError) frees it.
    Test: with RunLock(p).acquire("cli", "r1"): file exists; after: gone.
    """

    def __init__(self, path: Path, holder: LockHolder) -> None:
        self.path = path
        self.holder = holder

    def release(self) -> None:
        """Why: a reclaimed-then-retaken lock belongs to someone else now.
        What: unlinks the file only if it still holds our pid and run id;
        a no-op otherwise or when already released.
        Test: release twice is fine; a foreign lock survives release().
        """
        try:
            current = LockHolder.from_json(self.path.read_bytes())
        except FileNotFoundError:
            return
        except OSError as exc:
            logger.warning("Could not read %s on release: %s", self.path, exc)
            return
        if current is None or (current.pid, current.run_id) != (
            self.holder.pid,
            self.holder.run_id,
        ):
            return
        with contextlib.suppress(FileNotFoundError):
            self.path.unlink()

    def __enter__(self) -> LockHandle:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.release()


class RunLock:
    """Why: the REPL, the web UI and the one-shot CLI share one run slot per project.
    What: ``acquire(surface, run_id)`` takes ``<root>/.open-maestro/run.lock``
    or raises ``RunLockHeld``; stale locks are reclaimed (module docstring).
    Test: tests/test_run_lock.py.
    """

    def __init__(self, project_root: Path) -> None:
        self.path = Path(project_root) / ".open-maestro" / LOCK_FILENAME

    def acquire(self, surface: Surface, run_id: str) -> LockHandle:
        """Why/What: take the lock now or fail now (never waits). ``surface``
        must be one of ``turns.models.SURFACES`` (ValueError otherwise, MAE-164).
        Test: acquire twice -> RunLockHeld; dead-pid lock -> reclaimed + handle.
        """
        holder = LockHolder(
            pid=os.getpid(),
            surface=check_surface(surface),
            run_id=run_id,
            started=datetime.now(UTC).isoformat(timespec="seconds"),
        )
        self.path.parent.mkdir(parents=True, exist_ok=True)
        for _ in range(_MAX_ATTEMPTS):
            if self._create(holder):
                return LockHandle(self.path, holder)
            self._reclaim_if_stale()
        current = self._read()
        if current is not None and current[1] is not None:
            raise RunLockHeld(current[1])
        raise RunLockHeld(LockHolder(pid=0, surface="unknown", run_id="", started="unknown"))

    def _create(self, holder: LockHolder) -> bool:
        """Why/What: atomic exclusive create with complete content; False if it exists.
        Test: True on an empty dir, False when run.lock is present."""
        fd, tmp = tempfile.mkstemp(prefix=".run.lock.", dir=self.path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(holder.to_json())
                handle.flush()
                os.fsync(handle.fileno())
            os.link(tmp, self.path)
        except FileExistsError:
            return False
        finally:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(tmp)
        return True

    def _read(self) -> tuple[bytes, LockHolder | None] | None:
        """Why/What: (raw bytes, parsed holder or None); None when absent.
        Test: absent -> None; garbage -> (b"...", None)."""
        try:
            raw = self.path.read_bytes()
        except FileNotFoundError:
            return None
        return raw, LockHolder.from_json(raw)

    def holder(self) -> LockHolder | None:
        """Why: the console answers 409 with who holds the slot before it
        starts a run (MAE-126), without taking or reclaiming the lock.
        What: the holder when ``run.lock`` exists, parses and its pid is alive;
        None otherwise (absent, unreadable, unparsable or stale). Never writes.
        Test: inside acquire("repl", "r1") -> holder().surface == "repl"; after -> None.
        """
        try:
            current = self._read()
        except OSError:
            return None
        if current is None or current[1] is None:
            return None
        holder = current[1]
        return holder if pid_alive(holder.pid) else None

    def reclaim_stale(self) -> LockHolder | None:
        """Why: console start finalises orphaned runs (e2.1 S3, MAE-192) and
        must leave no dead ``run.lock`` behind (QA: "no run.lock").
        What: the live holder (lock untouched), or None after removing a
        dead-pid or unparsable lock (warning logged; absent: nothing to do).
        Test: tests/test_run_recovery.py (dead pid -> None and no file).
        """
        try:
            self._reclaim_if_stale()
        except RunLockHeld as held:
            return held.holder
        return None

    def _reclaim_if_stale(self) -> None:
        """Why: a crashed run (SIGKILL, power loss) leaves its lock behind.
        What: raises ``RunLockHeld`` for a live holder; removes a dead-pid or
        unparsable lock (warning logged) if it is unchanged since it was read.
        Test: a SIGKILLed child's lock is removed and a warning is logged.
        """
        current = self._read()
        if current is None:
            return  # released meanwhile; retry the create
        raw, holder = current
        if holder is not None and pid_alive(holder.pid):
            raise RunLockHeld(holder)
        if holder is None:
            logger.warning("Reclaiming unparsable run lock %s (content %r)", self.path, raw[:200])
        else:
            logger.warning(
                "Reclaiming stale run lock %s: pid %d is not running "
                "(surface %s, run_id %s, started %s)",
                self.path,
                holder.pid,
                holder.surface,
                holder.run_id,
                holder.started,
            )
        again = self._read()
        if again is not None and again[0] == raw:
            with contextlib.suppress(FileNotFoundError):
                self.path.unlink()
