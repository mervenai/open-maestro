"""One safe writer for console-edited project files (e3 S0, MAE-288 AC3, DN-e3.3).

S1 (``console.yaml``) and S2 (``capabilities.yaml``) both rewrite a file under
``<project>/.open-maestro/`` from a browser request. The e2.1 rehearsal left
untracked files in a client repo (retro lesson 3, MAE-283), so every write
goes through :func:`write_state_file`, which:

1. creates ``.open-maestro/.gitignore`` (``ensure_state_gitignore``) first;
2. refuses a symlinked target (``symlink_refused``) and a target that is not
   directly inside the state directory (a programming error: ``ValueError``);
3. refuses a git-tracked target (``tracked_by_git``) unless the caller passes
   ``confirm_tracked`` (a team may commit ``.open-maestro/capabilities.yaml``);
4. under an in-process lock *and* an exclusive ``flock`` on
   ``<file>.lock`` (the ``turns/records.py`` amend pattern, so a REPL or a
   second console process is serialised too): re-reads the file, compares its
   sha256 with the caller's ``If-Match`` (``drift`` on a mismatch), backs the
   current bytes up, writes a temp file in the same directory, restores the
   target's mode and ``os.replace``-s it in.

Backups: the first write keeps the original as ``<file>.bak`` forever; later
writes add ``<file>.bak.<utc>`` and keep the newest :data:`KEEP_BACKUPS`.
Refusals raise :class:`WriteRefusedError` with a stable ``code``; routes map it to
409 with that code.
"""

from __future__ import annotations

import contextlib
import errno
import hashlib
import logging
import os
import subprocess
import tempfile
import threading
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path

from open_maestro.project_state import ensure_state_gitignore

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)

_O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)

TRACKED_BY_GIT = "tracked_by_git"
SYMLINK_REFUSED = "symlink_refused"
DRIFT = "drift"
KEEP_BACKUPS = 5
GIT_TIMEOUT_S = 10
#: A file the console creates (reading the umask is process-global, so racy).
NEW_FILE_MODE = 0o644
_BACKUP_STAMP = "%Y%m%dT%H%M%S%fZ"

_MESSAGES = {
    TRACKED_BY_GIT: "{name} is tracked by git; confirm to overwrite the committed file.",
    SYMLINK_REFUSED: "{name} is a symbolic link; the console does not write through links.",
    DRIFT: "{name} changed since it was read; reload and try again.",
}

_registry_lock = threading.Lock()
_path_locks: dict[Path, threading.Lock] = {}


class WriteRefusedError(Exception):
    """Why: a refused write must reach the browser as a stable 409 code.
    What: ``code`` is ``tracked_by_git``, ``symlink_refused`` or ``drift``;
    ``detail`` is a sentence naming the file (no content).
    Test: tests/test_safe_write.py asserts each code.
    """

    def __init__(self, code: str, path: Path) -> None:
        self.code = code
        self.path = path
        self.detail = _MESSAGES[code].format(name=path.name)
        super().__init__(self.detail)


def etag_of(data: bytes | None) -> str:
    """Why: ``If-Match`` compares content, not mtimes (a same-second rewrite
    keeps the mtime). What: the sha256 hex of ``data`` (``b""`` for a missing
    file, so "absent" and "empty" share one tag). Test: etag_of(None) == etag_of(b"").
    """
    return hashlib.sha256(data or b"").hexdigest()


def read_state_file(path: Path) -> tuple[bytes | None, str]:
    """Why: a GET hands the browser the tag it must send back with its PATCH.
    What: ``(bytes or None when absent, etag)``. Test: absent -> (None, etag_of(None)).
    """
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        data = None
    return data, etag_of(data)


def is_tracked_by_git(path: Path) -> bool:
    """Why: overwriting a committed file changes the client's working tree.
    What: asks ``git ls-files --error-unmatch``; False only when git answers
    "not tracked" (exit 1), "not a git repository" (exit 128 saying so) or is
    not installed. Any other failure (a timeout, ``dubious ownership``) fails
    closed: True, so the write needs ``confirm_tracked``.
    Test: tests/test_safe_write.py (committed file, plain dir, git failure).
    """
    try:
        done = subprocess.run(
            ["git", "-C", str(path.parent), "ls-files", "--error-unmatch", "--", path.name],
            capture_output=True,
            timeout=GIT_TIMEOUT_S,
            check=False,
        )
    except FileNotFoundError:
        return False  # no git binary: nothing on this machine can track it
    except (OSError, subprocess.SubprocessError):
        return True
    if done.returncode in (0, 1):
        return done.returncode == 0
    return b"not a git repository" not in done.stderr


def _thread_lock(path: Path) -> threading.Lock:
    with _registry_lock:
        return _path_locks.setdefault(path, threading.Lock())


def _open_nofollow(path: Path, flags: int) -> int:
    """What: ``os.open`` that refuses a symlink at ``path`` (ELOOP ->
    :class:`WriteRefusedError` ``symlink_refused``)."""
    try:
        return os.open(path, flags | _O_NOFOLLOW, NEW_FILE_MODE)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise WriteRefusedError(SYMLINK_REFUSED, path) from exc
        raise


@contextlib.contextmanager
def _locked(path: Path) -> Iterator[None]:
    """What: the per-path in-process lock, then an exclusive ``flock`` on
    ``<path>.lock`` (opened without following a link; no file lock without
    ``fcntl``)."""
    lock_path = path.with_name(f"{path.name}.lock")
    with _thread_lock(path.resolve()):
        fd = _open_nofollow(lock_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND)
        with os.fdopen(fd, "a") as handle:
            if fcntl is not None:
                fcntl.flock(handle, fcntl.LOCK_EX)
            try:
                yield
            finally:
                if fcntl is not None:
                    fcntl.flock(handle, fcntl.LOCK_UN)


def _read_nofollow(path: Path) -> bytes | None:
    """What: ``path``'s bytes (None when absent), refusing a symlink."""
    try:
        fd = _open_nofollow(path, os.O_RDONLY)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, "rb") as handle:
        return handle.read()


def _write_new(path: Path, data: bytes, mode: int) -> None:
    """What: creates ``path`` (never an existing file or link) holding ``data``."""
    fd = _open_nofollow(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)
    os.chmod(path, mode)


def _backup(path: Path, current: bytes, mode: int, now: datetime, keep: int) -> None:
    """What: writes ``current`` (the bytes just read under the lock) to
    ``<name>.bak`` when no such entry exists (the original, kept forever), else
    to ``<name>.bak.<utc>``, pruning those to the newest ``keep``. Backups are
    created exclusively, so a planted link is never written through."""
    first = path.with_name(f"{path.name}.bak")
    if not first.exists() and not first.is_symlink():
        _write_new(first, current, mode)
        return
    stamp = now.astimezone(UTC).strftime(_BACKUP_STAMP)
    _write_new(path.with_name(f"{path.name}.bak.{stamp}"), current, mode)
    stamped = sorted(path.parent.glob(f"{path.name}.bak.*"))
    for old in stamped[: max(0, len(stamped) - keep)]:
        old.unlink(missing_ok=True)


def _fsync_dir(directory: Path) -> None:
    """What: fsyncs ``directory`` so a rename survives a crash (best effort)."""
    try:
        fd = os.open(directory, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def write_state_file(
    path: Path,
    data: bytes,
    *,
    state_dir: Path,
    expected_etag: str | None = None,
    confirm_tracked: bool = False,
    keep_backups: int = KEEP_BACKUPS,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> str:
    """Why: the only way S1 and S2 write project files (DN-e3.3 writer rules).
    What: see the module docstring; returns the new etag. ``expected_etag``
    None skips the drift check: a route must pass the request's ``If-Match``
    (DN-e3.3); None is only for a writer with no prior read.
    Raises :class:`WriteRefusedError` (``symlink_refused``, ``tracked_by_git``,
    ``drift``) with the file byte-identical, or ``ValueError`` when ``path`` is
    not directly inside ``state_dir``.
    Test: tests/test_safe_write.py.
    """
    if path.parent.resolve() != state_dir.resolve() or path.name in {"", ".", ".."}:
        raise ValueError(f"{path} is not directly inside {state_dir}")
    ensure_state_gitignore(state_dir)
    if path.is_symlink():
        raise WriteRefusedError(SYMLINK_REFUSED, path)
    if not confirm_tracked and is_tracked_by_git(path):
        raise WriteRefusedError(TRACKED_BY_GIT, path)
    with _locked(path):
        current = _read_nofollow(path)  # refuses a link swapped in while we waited
        if expected_etag is not None and expected_etag != etag_of(current):
            raise WriteRefusedError(DRIFT, path)
        mode = NEW_FILE_MODE
        if current is not None:
            mode = path.lstat().st_mode & 0o7777
            _backup(path, current, mode, now(), keep_backups)
        fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=state_dir)
        tmp = Path(tmp_name)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.chmod(tmp, mode)
            os.replace(tmp, path)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
        _fsync_dir(state_dir)
    logger.info("wrote %s", path)
    return etag_of(data)


__all__ = [
    "DRIFT",
    "KEEP_BACKUPS",
    "SYMLINK_REFUSED",
    "TRACKED_BY_GIT",
    "WriteRefusedError",
    "etag_of",
    "is_tracked_by_git",
    "read_state_file",
    "write_state_file",
]
