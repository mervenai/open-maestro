"""Git-based syncing for agent and skill sources.

A *source* is a Git URL that is cloned into a local cache directory.  Open
Maestro checks the remote HEAD on each run (unless ``--skip-sync`` is used) and
fast-forwards the local clone when it is behind.  Sync metadata is persisted so
we can avoid hammering the remote on every invocation.

A sync started from the console (Admin › Sources, e3 S3 MAE-294, DN-e3.7)
passes a :class:`SyncControl`: every git call of that sync shares one overall
monotonic deadline and a cancel flag, runs in its own process group, and is
killed as a group (SIGTERM, then SIGKILL after a grace) when either trips; a
half-made first clone and any ``*.lock`` it left under ``.git`` are removed,
so the next sync starts clean, and a failed remote check fails the sync.
Without a control (CLI, REPL start-up) git runs unbounded and an unreachable
remote is not fatal when a checkout exists.

Every git call, bounded or not, is confined to the sources directory: a
directory with no ``.git`` is never a checkout (it is removed and cloned
fresh), and ``GIT_CEILING_DIRECTORIES`` stops git's repository discovery at
the call's directory, so it can never reach an enclosing work tree such as a
``git init ~`` HOME (e3 S3 critique #1). Logged URLs and git errors are masked.
"""

from __future__ import annotations

import contextlib
import logging
import os
import re
import shutil
import signal
import subprocess
import threading
import time
from collections.abc import Iterator
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from open_maestro.ui.masking import mask_text, mask_url

logger = logging.getLogger(__name__)

DEFAULT_SYNC_TTL_SECONDS = 24 * 60 * 60

# Branch used when a source has no explicit ``ref`` and the remote HEAD
# cannot be resolved (MAE-151).
FALLBACK_BRANCH = "main"
# Git config key in the checkout recording the branch resolved at clone time.
_RESOLVED_REF_KEY = "open-maestro.resolvedRef"
#: Seconds between SIGTERM and SIGKILL for a git process group (DN-e3.7).
TERM_GRACE_SECONDS = 5.0
_POLL_SECONDS = 0.1
_NO_AUTO_MAINTENANCE = ("-c", "gc.auto=0", "-c", "maintenance.auto=false")
# Inherited repository-selecting variables (e.g. set when run from a git hook)
# would point every call, clone included, at another repository.
_REPO_ENV = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY")
# A bounded sync never waits on a credential prompt (critique #11).
_NO_PROMPT_ENV = {"GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"}


class SyncAborted(BaseException):  # noqa: N818 - named for what happened
    """Why: a deadline or cancel must end the whole sync, but several helpers
    below swallow ``Exception`` (an unreachable remote is not fatal), so this
    derives from ``BaseException`` as ``asyncio.CancelledError`` does.
    What: ``reason`` is ``"timeout"`` or ``"cancelled"``.
    Test: tests/test_sources.py::TestBoundedSync.
    """

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(f"sync {reason}")


@dataclass
class SyncControl:
    """Why: one bound for a whole sync, not per git call (critique #6).
    What: a ``time.monotonic()`` deadline, a cancel flag checked before and
    while each git call runs, and the TERM-to-KILL grace.
    Test: SyncControl.after(0).check() raises SyncAborted("timeout").
    """

    deadline: float
    cancel: threading.Event = field(default_factory=threading.Event)
    grace: float = TERM_GRACE_SECONDS

    @classmethod
    def after(cls, seconds: float, *, grace: float = TERM_GRACE_SECONDS) -> SyncControl:
        """What: a control whose deadline is ``seconds`` from now."""
        return cls(time.monotonic() + seconds, grace=grace)

    def check(self) -> None:
        """What: raises :class:`SyncAborted` once cancelled or past the deadline."""
        if self.cancel.is_set():
            raise SyncAborted("cancelled")
        if time.monotonic() >= self.deadline:
            raise SyncAborted("timeout")


# The control of the sync running in this context (set by ``sync_source``),
# so the helpers below need no extra parameter.
_CONTROL: ContextVar[SyncControl | None] = ContextVar("sync_control", default=None)


@dataclass
class GitSource:
    """A remote source of agents or skills."""

    name: str
    url: str
    kind: str  # "agents" or "skills"
    # Branch/tag to track. None follows the remote default branch (MAE-151).
    ref: str | None = None
    subdir: str = ""
    exclude: list[str] = field(default_factory=list)
    last_sync: datetime | None = None
    last_remote_head: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Why: ``checkout_path`` is ``sources/<kind>-<name>``; a name such as
        ``team/../../../x`` resolved outside ``~/.open-maestro/sources``, and a
        sync removes a directory without ``.git`` there (scan V4-02).
        What: ``name`` and ``kind`` must each match :data:`_SEGMENT_RE` (an
        allowlist, critique #6), and ``subdir`` must be relative with no ``..``
        part (critique #8, scan V4-08).
        Test: tests/test_sources.py::test_a_source_name_or_kind_that_is_not_one_segment_is_refused.
        """
        _check_segment("name", self.name)
        _check_segment("kind", self.kind)
        sub = Path(self.subdir) if isinstance(self.subdir, str) else None
        if sub is None or sub.is_absolute() or ".." in sub.parts or "\x00" in self.subdir:
            raise ValueError("source subdir must be a relative path inside the checkout")

    @property
    def checkout_path(self) -> Path:
        """Return the local cache path for this source."""
        return sources_dir() / f"{self.kind}-{self.name}"

    @property
    def checked_out(self) -> bool:
        """What: True only when the checkout has its own ``.git`` directory."""
        return _is_checkout(self.checkout_path)

    @property
    def content_path(self) -> Path:
        """Return the directory containing the agent/skill markdown files."""
        base = self.checkout_path
        if self.subdir:
            return base / self.subdir
        return base

    def is_stale(self, ttl_seconds: int = DEFAULT_SYNC_TTL_SECONDS) -> bool:
        """Return True if we should check the remote again."""
        if self.last_sync is None:
            return True
        age = (datetime.now(UTC) - self.last_sync).total_seconds()
        return age > ttl_seconds


def sources_dir() -> Path:
    """What: ``~/.open-maestro/sources``, where every checkout lives."""
    return Path.home() / ".open-maestro" / "sources"


#: A source name or kind: one plain path segment (critique #6: an allowlist).
_SEGMENT_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")


def _check_segment(field_name: str, value: object) -> None:
    """What: raises ``ValueError`` unless ``value`` is a string matching
    :data:`_SEGMENT_RE` (so never ``.``, ``..``, a separator, NUL, a control
    character or a leading ``-``). The value is not echoed (it is logged when
    ``sources.yaml`` is loaded)."""
    if not isinstance(value, str) or not _SEGMENT_RE.fullmatch(value):
        raise ValueError(
            f"source {field_name} must be one path segment: 1-64 letters, digits, "
            "'.', '_' or '-', starting with a letter or digit"
        )


def _inside_sources(path: Path) -> Path:
    """Why: defence in depth for the one call that removes a directory (V4-02).
    What: ``path`` when its parent, resolved with ``realpath``, is the resolved
    :func:`sources_dir` (``is_relative_to``, critique #6), else ``ValueError``.
    A link at ``path`` itself is not followed (it is unlinked, never entered).
    Test: test_sync_never_removes_outside_the_sources_dir."""
    root = Path(os.path.realpath(sources_dir()))
    real = Path(os.path.realpath(path.parent)) / path.name
    if real == root or not real.is_relative_to(root) or real.parent != root:
        raise ValueError("source checkout path is outside ~/.open-maestro/sources")
    return path


def _is_checkout(path: Path) -> bool:
    """Why: a directory without ``.git`` (a crash mid-clone) is not a checkout,
    and git run in it would use an enclosing repository (critique #1); a link
    would point git (``remote set-url``, ``reset --hard``) at its target
    (critique #6).
    What: True when ``path`` is not a symlink and ``path/.git`` is a real
    directory. Test: TestCheckoutGuard, test_a_symlinked_checkout_is_not_a_checkout."""
    git_dir = path / ".git"
    return not path.is_symlink() and not git_dir.is_symlink() and git_dir.is_dir()


def _remove(path: Path) -> None:
    """What: removes ``path`` (a link or file itself, never its target)."""
    if path.is_symlink() or path.is_file():
        path.unlink()
    else:
        shutil.rmtree(path, ignore_errors=True)


def _git_env(cwd: Path, bounded: bool) -> dict[str, str]:
    """Why: git searches parent directories for a repository; from a checkout
    with no ``.git`` that reaches HOME's or the project's (critique #1, #10).
    What: the environment minus :data:`_REPO_ENV`, with
    ``GIT_CEILING_DIRECTORIES`` at ``cwd``'s parent (so only ``cwd`` itself is
    tried) and, when ``bounded``, no credential prompt.
    Test: TestCheckoutGuard (HOME is a git repo and stays untouched)."""
    env = {k: v for k, v in os.environ.items() if k not in _REPO_ENV}
    env["GIT_CEILING_DIRECTORIES"] = os.path.dirname(os.path.realpath(cwd))
    return {**env, **_NO_PROMPT_ENV} if bounded else env


def _run_git(
    *args: str,
    cwd: Path | None = None,
    check: bool = True,
    capture: bool = True,
) -> subprocess.CompletedProcess[str]:
    """Run a git subprocess command.

    ``cwd`` is a checkout; calls that need none (``clone``, ``ls-remote``) run
    in :func:`sources_dir`, never the console's cwd (critique #10).
    """
    cmd = ["git", *args]
    logger.debug("Running git command: %s", mask_text(" ".join(cmd)))
    if cwd is None:
        cwd = sources_dir()
        cwd.mkdir(parents=True, exist_ok=True)
    control = _CONTROL.get()
    env = _git_env(cwd, bounded=control is not None)
    if control is not None:
        result = _run_bounded(cmd, cwd, control, env)
    else:
        result = subprocess.run(
            cmd, cwd=cwd, env=env, capture_output=capture, text=True, check=False
        )
    if check and result.returncode != 0:
        raise RuntimeError(
            f"git {' '.join(args)} failed: {result.stderr.strip() or result.stdout.strip()}"
        )
    return result


def _run_bounded(
    cmd: list[str], cwd: Path, control: SyncControl, env: dict[str, str]
) -> subprocess.CompletedProcess[str]:
    """Why: ``subprocess.run(timeout=)`` kills only the direct child, leaving
    helpers (``git-remote-https``) alive and lock files behind (DN-e3.7).
    What: refuses to start once ``control`` has tripped; runs ``cmd`` in a new
    session (its own process group) and polls the deadline and cancel flag;
    on either, kills the group (:func:`_kill_group`) and raises :class:`SyncAborted`.
    Test: tests/test_sources.py::TestBoundedSync (fake git with a grandchild).
    """
    control.check()
    # Auto-gc/maintenance would detach into a session of its own and outlive the group kill.
    cmd = [cmd[0], *_NO_AUTO_MAINTENANCE, *cmd[1:]]
    with subprocess.Popen(
        cmd,
        cwd=cwd,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    ) as proc:  # the pipes are closed on every exit path
        while True:
            wait = min(_POLL_SECONDS, max(0.0, control.deadline - time.monotonic()))
            try:
                out, err = proc.communicate(timeout=wait)
                return subprocess.CompletedProcess(cmd, proc.returncode, out, err)
            except subprocess.TimeoutExpired:
                try:
                    control.check()
                except SyncAborted:
                    _kill_group(proc, control.grace)
                    raise


def _kill_group(proc: subprocess.Popen[str], grace: float) -> None:
    """What: SIGTERM to ``proc``'s process group, up to ``grace`` seconds for
    it to empty, then SIGKILL; reaps ``proc`` and drains its pipes.
    Test: a grandchild ignoring SIGTERM is dead after the grace."""
    end = time.monotonic() + grace
    for sig in (signal.SIGTERM, signal.SIGKILL):
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, sig)
        while sig == signal.SIGTERM and time.monotonic() < end and _group_alive(proc):
            time.sleep(0.05)
        if not _group_alive(proc):
            break
    with contextlib.suppress(subprocess.TimeoutExpired):
        proc.communicate(timeout=1.0)


def _group_alive(proc: subprocess.Popen[str]) -> bool:
    """What: True while any process of ``proc``'s group exists (``proc`` reaped first)."""
    proc.poll()
    try:
        os.killpg(proc.pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _locks(path: Path) -> set[tuple[Path, int, int]]:
    """What: each ``*.lock`` under ``path/.git`` with its inode and mtime (ns)."""
    found: set[tuple[Path, int, int]] = set()
    for lock in (path / ".git").rglob("*.lock") if _is_checkout(path) else ():
        with contextlib.suppress(OSError):
            st = lock.stat()
            found.add((lock, st.st_ino, st.st_mtime_ns))
    return found


@contextlib.contextmanager
def _bounded(control: SyncControl | None, path: Path) -> Iterator[None]:
    """Why: a killed clone leaves a directory the next sync would treat as a
    checkout, and a killed fetch leaves ``index.lock``/``shallow.lock`` (DN-e3.7).
    What: makes ``control`` visible to :func:`_run_git` for the block; when it
    aborts, removes the directory if it was no checkout at the start (a first
    clone or a re-clone), else each ``*.lock`` under ``.git`` that was not
    there at the start (an existing one is another process's, e.g. a CLI sync
    of the same checkout, and is left alone, however new: critique #8).
    Test: tests/test_sources.py::TestBoundedSync, TestCheckoutGuard."""
    if control is None:
        yield
        return
    first_clone = not _is_checkout(path)
    before = set() if first_clone else _locks(path)
    token = _CONTROL.set(control)
    try:
        yield
    except SyncAborted:
        if first_clone:
            _remove(path)
        for lock, _ino, _mtime in _locks(path) - before:
            with contextlib.suppress(OSError):
                lock.unlink()
        raise
    finally:
        _CONTROL.reset(token)


def _get_remote_head(url: str, ref: str = "HEAD", local_path: Path | None = None) -> str | None:
    """Return the remote commit hash for *ref* via ``git ls-remote``.

    Under a :class:`SyncControl` (Sync now) a failed check or an unknown ref
    raises ``RuntimeError``, so the job reads ``failed`` and ``last_sync`` is
    not moved (critique #2); otherwise it returns None and logs.
    """
    strict = _CONTROL.get() is not None
    try:
        # "--" ends options: a url/ref like "--upload-pack=cmd" must not
        # become a git option (CWE-88, impl-005 scan 2026-11-30).
        result = _run_git("ls-remote", "--", url, ref)
        lines = [line.strip() for line in result.stdout.splitlines() if line.strip()]
        if not lines and strict:
            raise RuntimeError(f"git ls-remote: the remote has no {ref!r}")
        return lines[0].split()[0] if lines else None
    except Exception as exc:
        if strict:
            raise
        err = str(exc).lower()
        offline_keywords = (
            "could not resolve host",
            "could not connect",
            "network is unreachable",
            "temporary failure",
            "no route to host",
            "timed out",
            "timeout",
        )
        appears_offline = any(kw in err for kw in offline_keywords)
        shown = mask_url(url)
        if local_path is not None and local_path.exists():
            # A local clone is available, so an unreachable remote is not fatal.
            if appears_offline:
                logger.info("Remote unreachable for %s; using local clone", shown)
            else:
                logger.info("Could not check remote HEAD for %s; leaving local clone", shown)
        else:
            logger.warning("Failed to get remote HEAD for %s: %s", shown, mask_text(str(exc)))
        return None


def _get_local_head(path: Path) -> str | None:
    """Return the current commit hash of the local clone."""
    try:
        result = _run_git("rev-parse", "HEAD", cwd=path)
        return result.stdout.strip()
    except Exception as exc:
        logger.warning("Failed to get local HEAD for %s: %s", path, mask_text(str(exc)))
        return None


def resolve_remote_default_branch(url: str) -> str:
    """Return the branch the remote HEAD points at.

    Why: a source whose default branch is not ``main`` (e.g. ``master``)
    failed to clone unless ``ref`` was configured (MAE-151).
    What: parses ``ref: refs/heads/<name>\tHEAD`` from
    ``git ls-remote --symref <url> HEAD``; returns ``FALLBACK_BRANCH`` when
    the remote is unreachable or does not advertise a symbolic HEAD.
    Test: a local repo with HEAD -> master yields "master"; a missing path
    yields "main".
    """
    try:
        result = _run_git("ls-remote", "--symref", "--", url, "HEAD")
    except Exception as exc:
        logger.warning(
            "Could not resolve default branch for %s (%s); using %s",
            mask_url(url),
            mask_text(str(exc)),
            FALLBACK_BRANCH,
        )
        return FALLBACK_BRANCH
    for line in result.stdout.splitlines():
        target, _, name = line.partition("\t")
        if name.strip() == "HEAD" and target.startswith("ref: refs/heads/"):
            return target.removeprefix("ref: refs/heads/").strip()
    logger.warning(
        "Remote %s advertises no default branch; using %s", mask_url(url), FALLBACK_BRANCH
    )
    return FALLBACK_BRANCH


def _recorded_ref(path: Path) -> str | None:
    """Why: update-check and update must use the branch chosen at clone time,
    even when the registry carrying the source was not saved.
    What: reads the resolved branch from the checkout's git config, or None.
    Test: after cloning a source with no ``ref``, this returns the remote's
    default branch.
    """
    result = _run_git("config", "--get", _RESOLVED_REF_KEY, cwd=path, check=False)
    value = result.stdout.strip()
    return value or None


def _tracked_ref(source: GitSource, path: Path) -> str:
    """Why: one place decides which branch a source syncs (MAE-151).
    What: the explicit ``ref`` if set, else the branch recorded in the
    checkout, else a fresh remote-HEAD resolution (legacy checkouts).
    Test: explicit ``ref="feature"`` wins; no ``ref`` on a master-default
    clone returns "master".
    """
    if source.ref:
        return source.ref
    return _recorded_ref(path) or resolve_remote_default_branch(source.url)


def _clone(url: str, path: Path, ref: str) -> None:
    """Clone *url* into *path* and check out *ref*."""
    path.parent.mkdir(parents=True, exist_ok=True)
    _run_git("clone", "--depth", "1", "--branch", ref, "--", url, str(path))


def _fast_forward(path: Path, ref: str) -> None:
    """Fetch and reset the shallow clone at *path* to origin/*ref*."""
    # Fetch only the latest commit for the requested ref.  Using an explicit
    # --depth 1 fetch keeps shallow clones small and reliably updates the
    # remote-tracking ref even when the local clone is behind.
    _run_git("fetch", "--depth", "1", "--", "origin", ref, cwd=path)
    _run_git("reset", "--hard", f"origin/{ref}", cwd=path)


def sync_source(
    source: GitSource,
    *,
    force: bool = False,
    ttl_seconds: int = DEFAULT_SYNC_TTL_SECONDS,
    control: SyncControl | None = None,
) -> GitSource:
    """Clone or update *source* and return an updated source record.

    If the local clone is missing, clone it.  If ``force`` is True or the
    source is stale, check the remote HEAD and fast-forward if needed. With a
    ``control`` (Sync now, MAE-294) every git call shares its deadline and
    cancel flag, and :class:`SyncAborted` is raised when either trips (the
    record is then left unchanged).
    """
    with _bounded(control, _inside_sources(source.checkout_path)):
        return _sync(source, force=force, ttl_seconds=ttl_seconds)


def _sync(source: GitSource, *, force: bool, ttl_seconds: int) -> GitSource:
    """What: the body of :func:`sync_source` (clone, or check and fast-forward)."""
    path = source.checkout_path

    if not _is_checkout(path):
        if path.exists() or path.is_symlink():
            logger.warning("%s has no .git, so it is not a checkout; cloning afresh", path)
            _remove(path)
        logger.info(
            "Cloning %s source '%s' from %s", source.kind, source.name, mask_url(source.url)
        )
        ref = source.ref or resolve_remote_default_branch(source.url)
        _clone(source.url, path, ref)
        if not source.ref:
            _run_git("config", "--", _RESOLVED_REF_KEY, ref, cwd=path)
        source.last_remote_head = _get_local_head(path)
        source.last_sync = datetime.now(UTC)
        return source

    if not force and not source.is_stale(ttl_seconds):
        logger.debug("Source '%s' is fresh; skipping sync", source.name)
        return source

    # Ensure the local clone points at the URL currently recorded in the
    # registry, in case the user changed it or the same name is reused across
    # different upstreams (e.g. during tests).
    try:
        _run_git("remote", "set-url", "origin", source.url, cwd=path)
    except Exception as exc:
        logger.warning("Could not update remote URL for '%s': %s", source.name, mask_text(str(exc)))

    ref = _tracked_ref(source, path)
    remote_head = _get_remote_head(source.url, ref, path)
    local_head = _get_local_head(path)

    if remote_head is None:
        # _get_remote_head already logged the appropriate message.
        source.last_sync = datetime.now(UTC)
        return source

    if remote_head == local_head:
        logger.debug("Source '%s' is up to date", source.name)
        source.last_remote_head = remote_head
        source.last_sync = datetime.now(UTC)
        return source

    logger.info(
        "Updating %s source '%s' (%s -> %s)",
        source.kind,
        source.name,
        local_head[:8] if local_head else "unknown",
        remote_head[:8],
    )
    _fast_forward(path, ref)
    source.last_remote_head = remote_head
    source.last_sync = datetime.now(UTC)
    return source


def remove_source(source: GitSource) -> None:
    """Delete the local checkout for *source*."""
    path = _inside_sources(source.checkout_path)
    if path.exists():
        shutil.rmtree(path)
        logger.info("Removed source checkout: %s", path)
