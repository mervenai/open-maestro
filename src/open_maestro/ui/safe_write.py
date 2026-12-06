"""One safe writer for console-edited project files (e3 S0, MAE-288 AC3, DN-e3.3).

S1 (``console.yaml``) and S2 (``capabilities.yaml``) both rewrite a file under
``<project>/.open-maestro/`` from a browser request. The e2.1 rehearsal left
untracked files in a client repo (retro lesson 3, MAE-283), so every write
goes through :func:`write_state_file`, which:

1. requires a precondition: the etag the caller read (a route passes the
   request's ``If-Match`` through :func:`require_if_match`, so a missing header
   is ``428 precondition_required``), or the explicit :data:`UNCONDITIONAL`
   sentinel, which is only for a first write when no prior read exists;
2. refuses a symlinked state directory or target (``symlink_refused``), a
   directory target (``not_a_file``) and a target that is not directly inside
   the state directory (a programming error: ``ValueError``);
3. creates ``.open-maestro/.gitignore`` (``ensure_state_gitignore``) first and
   refuses (``state_not_ignored``) when it is missing or, inside a git work
   tree, does not cover the target;
4. under an in-process lock *and* an exclusive ``flock`` on ``<file>.lock``
   (the ``turns/records.py`` amend pattern, so a REPL or a second console
   process is serialised too; ``locked`` after ``lock_timeout`` seconds):
   re-reads the file, compares its sha256 with the precondition (``drift``),
   returns ``changed=False`` without a write or a backup when the bytes are
   identical, refuses a git-tracked target (``tracked_by_git``) unless the
   caller passes ``confirm_tracked``, backs the current bytes up, writes a temp
   file in the same directory, restores the target's mode and ``os.replace``-s it in.

Backups: the first write keeps the original as ``<file>.bak`` forever; later
writes add ``<file>.bak.<utc>`` and keep the newest :data:`KEEP_BACKUPS`.

Every refusal is a :class:`WriteRefusedError` subclass carrying a stable
``code`` and the ``http_status`` a route answers with (409 for ``drift``,
``tracked_by_git``, ``symlink_refused``, ``state_not_ignored`` and ``locked``;
428 ``precondition_required``; 422 ``not_a_file`` and ``too_large``; 500
``write_failed`` for an I/O error such as ``EACCES`` or ``ENOSPC``, the target
left as it was).

Reads (:func:`read_state_file`, the GET and start-up path) never follow a link,
never block on a FIFO and never read more than :data:`STATE_FILE_MAX_BYTES`
(``symlink_refused``, ``not_a_file``, ``too_large``).

The locks are not re-entrant: a nested write of the same path from inside a
write would wait for itself until ``lock_timeout``.
"""

from __future__ import annotations

import contextlib
import errno
import hashlib
import logging
import os
import stat
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Any, ClassVar, Final, NamedTuple

from open_maestro.project_state import ensure_state_gitignore

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)

_O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_O_NONBLOCK = getattr(os, "O_NONBLOCK", 0)

TRACKED_BY_GIT = "tracked_by_git"
SYMLINK_REFUSED = "symlink_refused"
DRIFT = "drift"
PRECONDITION_REQUIRED = "precondition_required"
STATE_NOT_IGNORED = "state_not_ignored"
NOT_A_FILE = "not_a_file"
TOO_LARGE = "too_large"
#: A console-edited state file is a few lines; a larger one is not read (e3 S1 critique #6).
STATE_FILE_MAX_BYTES = 64 * 1024
LOCKED = "locked"
WRITE_FAILED = "write_failed"
KEEP_BACKUPS = 5
GIT_TIMEOUT_S = 10
LOCK_TIMEOUT_S = 10.0
_LOCK_POLL_S = 0.02
_BACKUP_ATTEMPTS = 100
#: A file the console creates (reading the umask is process-global, so racy).
NEW_FILE_MODE = 0o644
_BACKUP_STAMP = "%Y%m%dT%H%M%S%fZ"

_registry_lock = threading.Lock()
_path_locks: dict[Path, threading.Lock] = {}


class UnconditionalWrite:
    """Why: skipping the drift check must be visible at the call site (DN-e3.3).
    What: the type of :data:`UNCONDITIONAL`, the only value it has.
    Test: write_state_file(..., expected_etag=UNCONDITIONAL) writes over any content.
    """

    def __repr__(self) -> str:
        return "UNCONDITIONAL"


#: Only for a first write when no prior read exists; a route always passes ``If-Match``.
UNCONDITIONAL: Final = UnconditionalWrite()


class WriteResult(NamedTuple):
    """``etag`` of the file after the call; ``changed`` False for a no-op save."""

    etag: str
    changed: bool


class WriteRefusedError(Exception):
    """Why: a refused write must reach the browser as a stable code and status,
    mapped once here rather than in each route (S1, S2).
    What: ``code``, ``http_status`` and ``detail`` (a sentence naming the file,
    no content); subclasses set the three class attributes.
    Test: tests/test_safe_write.py asserts each subclass's code and status.
    """

    code: ClassVar[str] = WRITE_FAILED
    http_status: ClassVar[int] = 500
    message: ClassVar[str] = "{name} could not be written; the file is unchanged."

    def __init__(self, path: Path) -> None:
        self.path = path
        self.detail = self.message.format(name=path.name)
        super().__init__(self.detail)


class DriftError(WriteRefusedError):
    """The file changed since the caller read it (``If-Match`` mismatch)."""

    code = DRIFT
    http_status = 409
    message = "{name} changed since it was read; reload and try again."


class PreconditionRequiredError(WriteRefusedError):
    """The request carried no ``If-Match``."""

    code = PRECONDITION_REQUIRED
    http_status = 428
    message = "Saving {name} needs the version it was read at (If-Match); reload and try again."


class TrackedByGitError(WriteRefusedError):
    """The target is committed; the caller did not pass ``confirm_tracked``."""

    code = TRACKED_BY_GIT
    http_status = 409
    message = "{name} is tracked by git; confirm to overwrite the committed file."


class SymlinkRefusedError(WriteRefusedError):
    """The target, its lock or the state directory is a symbolic link."""

    code = SYMLINK_REFUSED
    http_status = 409
    message = "{name} is a symbolic link; the console does not write through links."


class StateNotIgnoredError(WriteRefusedError):
    """``.open-maestro/.gitignore`` is missing or does not ignore the target."""

    code = STATE_NOT_IGNORED
    http_status = 409
    message = "{name} would not be ignored by git (check .open-maestro/.gitignore); not written."


class NotAFileError(WriteRefusedError):
    """The target exists and is not a regular file."""

    code = NOT_A_FILE
    http_status = 422
    message = "{name} is not a regular file; the console neither reads nor writes it."


class FileTooLargeError(WriteRefusedError):
    """The file is larger than :data:`STATE_FILE_MAX_BYTES`."""

    code = TOO_LARGE
    http_status = 422
    message = "{name} is larger than a console state file can be; not read."


class LockTimeoutError(WriteRefusedError):
    """Another writer held the file's lock for longer than ``lock_timeout``."""

    code = LOCKED
    http_status = 409
    message = "{name} is being saved by another writer; try again."


class WriteFailedError(WriteRefusedError):
    """An I/O error (``EACCES``, ``ENOSPC``, ...); the cause is ``__cause__``."""


def etag_of(data: bytes | None) -> str:
    """Why: ``If-Match`` compares content, not mtimes (a same-second rewrite
    keeps the mtime). What: the sha256 hex of ``data`` (``b""`` for a missing
    file, so "absent" and "empty" share one tag). Test: etag_of(None) == etag_of(b"").
    """
    return hashlib.sha256(data or b"").hexdigest()


def require_if_match(if_match: str | None, path: Path) -> str:
    """Why: a PATCH without ``If-Match`` must not become an unconditional write.
    What: the header's tag (surrounding quotes and spaces dropped); raises
    :class:`PreconditionRequiredError` (428) when it is absent or empty.
    Test: None and '""' raise; '"abc"' -> "abc".
    """
    tag = (if_match or "").strip().strip('"')
    if not tag:
        raise PreconditionRequiredError(path)
    return tag


def read_state_file(
    path: Path, *, max_bytes: int = STATE_FILE_MAX_BYTES
) -> tuple[bytes | None, str]:
    """Why: a GET hands the browser the tag it must send back with its PATCH,
    and start-up reads the same file: neither may follow a link, hang on a
    FIFO or read an unbounded file (e3 S1 critique #6).
    What: ``(bytes or None when absent, etag)``; raises
    :class:`SymlinkRefusedError`, :class:`NotAFileError` (a directory, FIFO...)
    or :class:`FileTooLargeError` (over ``max_bytes``).
    Test: absent -> (None, etag_of(None)); tests/test_safe_write.py::test_read_refuses_*.
    """
    data, _mode = _read_nofollow(path, max_bytes)
    return data, etag_of(data)


def _git(directory: Path, *args: str) -> subprocess.CompletedProcess[bytes] | None:
    """What: runs ``git -C directory *args``; None when git is not installed.
    Timeouts and other spawn errors propagate (callers fail closed)."""
    try:
        return subprocess.run(
            ["git", "-C", str(directory), *args],
            capture_output=True,
            timeout=GIT_TIMEOUT_S,
            check=False,
        )
    except FileNotFoundError:
        return None


def _in_work_tree(directory: Path) -> bool | None:
    """Why: "not a git repository" must not be read from (localised) stderr.
    What: True inside a work tree (``rev-parse --is-inside-work-tree`` exit 0,
    "true"); False when git is absent or exits non-zero with no ``.git`` in
    ``directory`` or its parents; None (git cannot say: a timeout, dubious
    ownership) otherwise. Test: tests/test_safe_write.py::test_git_answers_by_exit_code.
    """
    try:
        done = _git(directory, "rev-parse", "--is-inside-work-tree")
    except (OSError, subprocess.SubprocessError):
        return None
    if done is None:
        return False
    if done.returncode == 0:
        return done.stdout.strip() == b"true"
    resolved = directory.resolve()
    has_dot_git = any(os.path.lexists(d / ".git") for d in (resolved, *resolved.parents))
    return None if has_dot_git else False


def _tracked(path: Path, inside: bool | None) -> bool:
    """What: ``git ls-files --error-unmatch`` inside a work tree: False only on
    exit 1 ("not tracked"); True on exit 0, any other failure, or ``inside`` None."""
    if inside is None:
        return True
    if not inside:
        return False
    try:
        done = _git(path.parent, "ls-files", "--error-unmatch", "--", path.name)
    except (OSError, subprocess.SubprocessError):
        return True
    return done is not None and done.returncode != 1


def is_tracked_by_git(path: Path) -> bool:
    """Why: overwriting a committed file changes the client's working tree.
    What: False outside a work tree or without git; inside one, asks
    ``git ls-files --error-unmatch`` and fails closed (True) on anything but
    "not tracked". Test: tests/test_safe_write.py (committed file, plain dir, git failure).
    """
    return _tracked(path, _in_work_tree(path.parent))


def _is_ignored(path: Path) -> bool:
    """What: ``git check-ignore --no-index`` says the ignore rules cover ``path``
    (exit 0); anything else is False (fail closed)."""
    try:
        done = _git(path.parent, "check-ignore", "-q", "--no-index", "--", path.name)
    except (OSError, subprocess.SubprocessError):
        return False
    return done is not None and done.returncode == 0


def _check_git(path: Path, confirm_tracked: bool) -> None:
    """What: raises :class:`TrackedByGitError` for an unconfirmed tracked
    target and :class:`StateNotIgnoredError` for an untracked target the ignore
    rules do not cover; nothing outside a work tree."""
    inside = _in_work_tree(path.parent)
    if inside is False:
        return
    if _tracked(path, inside):
        if not confirm_tracked:
            raise TrackedByGitError(path)
        return
    if not _is_ignored(path):
        raise StateNotIgnoredError(path)


def _thread_lock(path: Path) -> threading.Lock:
    with _registry_lock:
        return _path_locks.setdefault(path, threading.Lock())


def _open_nofollow(path: Path, flags: int) -> int:
    """What: ``os.open`` that refuses a symlink at ``path`` (ELOOP ->
    :class:`SymlinkRefusedError`)."""
    try:
        return os.open(path, flags | _O_NOFOLLOW, NEW_FILE_MODE)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise SymlinkRefusedError(path) from exc
        raise


def _flock(handle: IO[Any], deadline: float, path: Path) -> None:
    """What: an exclusive ``flock`` on ``handle``, polled until ``deadline``
    (:class:`LockTimeoutError` after it)."""
    while True:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except BlockingIOError:
            if time.monotonic() >= deadline:
                raise LockTimeoutError(path) from None
            time.sleep(_LOCK_POLL_S)


@contextlib.contextmanager
def _locked(path: Path, timeout: float) -> Iterator[None]:
    """What: the per-path in-process lock, then an exclusive ``flock`` on
    ``<path>.lock`` (opened without following a link; no file lock without
    ``fcntl``), both given up after ``timeout`` seconds."""
    deadline = time.monotonic() + timeout
    lock = _thread_lock(path.resolve())
    if not lock.acquire(timeout=timeout):
        raise LockTimeoutError(path)
    try:
        lock_path = path.with_name(f"{path.name}.lock")
        fd = _open_nofollow(lock_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND)
        with os.fdopen(fd, "a") as handle:
            if fcntl is not None:
                _flock(handle, deadline, path)
            try:
                yield
            finally:
                if fcntl is not None:
                    fcntl.flock(handle, fcntl.LOCK_UN)
    finally:
        lock.release()


def _read_nofollow(path: Path, max_bytes: int | None = None) -> tuple[bytes | None, int]:
    """What: ``(path's bytes or None when absent, its mode)``, refusing a
    symlink, anything but a regular file (:class:`NotAFileError`; opened
    non-blocking, so a FIFO is refused rather than waited on) and, with
    ``max_bytes``, a larger file (:class:`FileTooLargeError`)."""
    try:
        fd = _open_nofollow(path, os.O_RDONLY | _O_NONBLOCK)
    except FileNotFoundError:
        return None, NEW_FILE_MODE
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or (max_bytes is not None and info.st_size > max_bytes):
        os.close(fd)
        raise NotAFileError(path) if not stat.S_ISREG(info.st_mode) else FileTooLargeError(path)
    with os.fdopen(fd, "rb") as handle:
        data = handle.read() if max_bytes is None else handle.read(max_bytes + 1)
    if max_bytes is not None and len(data) > max_bytes:  # grew since fstat
        raise FileTooLargeError(path)
    return data, info.st_mode & 0o7777


def _write_new(path: Path, data: bytes, mode: int) -> None:
    """What: creates ``path`` (never an existing file or link) holding ``data``."""
    fd = _open_nofollow(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)
    os.chmod(path, mode)


def _backup(path: Path, current: bytes, mode: int, now: datetime, keep: int) -> None:
    """What: writes ``current`` (the bytes just read under the lock) to
    ``<name>.bak`` when no such entry exists (the original, kept forever), else
    to ``<name>.bak.<utc>`` (``.<n>`` appended when that name is taken),
    pruning those to the newest ``keep``. Backups are created exclusively, so
    a planted link is never written through."""
    first = path.with_name(f"{path.name}.bak")
    if not os.path.lexists(first):
        _write_new(first, current, mode)
        return
    stamped_name = f"{path.name}.bak.{now.astimezone(UTC).strftime(_BACKUP_STAMP)}"
    for n in range(_BACKUP_ATTEMPTS):
        try:
            name = stamped_name if n == 0 else f"{stamped_name}.{n}"
            _write_new(path.with_name(name), current, mode)
            break
        except FileExistsError:
            if n == _BACKUP_ATTEMPTS - 1:
                raise
    stamped = sorted(path.parent.glob(f"{path.name}.bak.*"))
    for old in stamped[: max(0, len(stamped) - keep)]:
        old.unlink(missing_ok=True)


def _replace(path: Path, data: bytes, mode: int) -> None:
    """What: writes ``data`` to a temp file beside ``path``, fsyncs it, sets
    ``mode`` and ``os.replace``-s it in (the temp file removed on failure),
    then fsyncs the directory."""
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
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
    _fsync_dir(path.parent)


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
    expected_etag: str | UnconditionalWrite,
    confirm_tracked: bool = False,
    keep_backups: int = KEEP_BACKUPS,
    lock_timeout: float = LOCK_TIMEOUT_S,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> WriteResult:
    """Why: the only way S1 and S2 write project files (DN-e3.3 writer rules).
    What: see the module docstring. ``expected_etag`` is required: the tag
    from :func:`require_if_match` (a route), or :data:`UNCONDITIONAL` (only
    for a first write when no prior read exists). Returns the new etag and
    whether the bytes changed. Raises a :class:`WriteRefusedError` subclass
    with the file byte-identical, or ``ValueError`` when ``path`` is not
    directly inside ``state_dir``.
    Test: tests/test_safe_write.py.
    """
    if path.parent.resolve() != state_dir.resolve() or path.name in {"", ".", ".."}:
        raise ValueError(f"{path} is not directly inside {state_dir}")
    if not isinstance(expected_etag, UnconditionalWrite) and (
        not isinstance(expected_etag, str) or not expected_etag
    ):
        raise PreconditionRequiredError(path)
    if state_dir.is_symlink():
        raise SymlinkRefusedError(state_dir)
    ensure_state_gitignore(state_dir)
    ignore_file = state_dir / ".gitignore"
    if ignore_file.is_symlink() or not ignore_file.is_file():
        raise StateNotIgnoredError(path)
    if path.is_symlink():
        raise SymlinkRefusedError(path)
    try:
        with _locked(path, lock_timeout):
            current, mode = _read_nofollow(path)  # refuses a link swapped in while we waited
            if expected_etag is not UNCONDITIONAL and expected_etag != etag_of(current):
                raise DriftError(path)
            if current == data:
                return WriteResult(etag_of(data), changed=False)
            _check_git(path, confirm_tracked)
            if current is not None:
                _backup(path, current, mode, now(), keep_backups)
            _replace(path, data, mode)
    except OSError as exc:
        logger.warning("could not write %s", path, exc_info=True)
        raise WriteFailedError(path) from exc
    logger.info("wrote %s", path)
    return WriteResult(etag_of(data), changed=True)


__all__ = [
    "DRIFT",
    "KEEP_BACKUPS",
    "LOCKED",
    "NOT_A_FILE",
    "PRECONDITION_REQUIRED",
    "STATE_NOT_IGNORED",
    "SYMLINK_REFUSED",
    "TRACKED_BY_GIT",
    "UNCONDITIONAL",
    "WRITE_FAILED",
    "STATE_FILE_MAX_BYTES",
    "TOO_LARGE",
    "DriftError",
    "FileTooLargeError",
    "LockTimeoutError",
    "NotAFileError",
    "PreconditionRequiredError",
    "StateNotIgnoredError",
    "SymlinkRefusedError",
    "TrackedByGitError",
    "UnconditionalWrite",
    "WriteFailedError",
    "WriteRefusedError",
    "WriteResult",
    "etag_of",
    "is_tracked_by_git",
    "read_state_file",
    "require_if_match",
    "write_state_file",
]
