"""Git-based syncing for agent and skill sources.

A *source* is a Git URL that is cloned into a local cache directory.  Open
Maestro checks the remote HEAD on each run (unless ``--skip-sync`` is used) and
fast-forwards the local clone when it is behind.  Sync metadata is persisted so
we can avoid hammering the remote on every invocation.
"""

from __future__ import annotations

import logging
import shutil
import subprocess
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

DEFAULT_SYNC_TTL_SECONDS = 24 * 60 * 60

# Branch used when a source has no explicit ``ref`` and the remote HEAD
# cannot be resolved (MAE-151).
FALLBACK_BRANCH = "main"
# Git config key in the checkout recording the branch resolved at clone time.
_RESOLVED_REF_KEY = "open-maestro.resolvedRef"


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

    @property
    def checkout_path(self) -> Path:
        """Return the local cache path for this source."""
        return (Path.home() / ".open-maestro" / "sources" / f"{self.kind}-{self.name}").expanduser()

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


def _run_git(
    *args: str,
    cwd: Path | None = None,
    check: bool = True,
    capture: bool = True,
) -> subprocess.CompletedProcess[str]:
    """Run a git subprocess command."""
    cmd = ["git", *args]
    logger.debug("Running git command: %s", " ".join(cmd))
    result = subprocess.run(
        cmd,
        cwd=cwd,
        capture_output=capture,
        text=True,
        check=False,
    )
    if check and result.returncode != 0:
        raise RuntimeError(
            f"git {' '.join(args)} failed: {result.stderr.strip() or result.stdout.strip()}"
        )
    return result


def _get_remote_head(url: str, ref: str = "HEAD", local_path: Path | None = None) -> str | None:
    """Return the remote commit hash for *ref* via ``git ls-remote``."""
    try:
        # "--" ends options: a url/ref like "--upload-pack=cmd" must not
        # become a git option (CWE-88, impl-005 scan 2026-11-30).
        result = _run_git("ls-remote", "--", url, ref)
        lines = [line.strip() for line in result.stdout.splitlines() if line.strip()]
        if not lines:
            return None
        return lines[0].split()[0]
    except Exception as exc:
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
        if local_path is not None and local_path.exists():
            # A local clone is available, so an unreachable remote is not fatal.
            if appears_offline:
                logger.info("Remote unreachable for %s; using local clone", url)
            else:
                logger.info("Could not check remote HEAD for %s; leaving local clone", url)
        else:
            logger.warning("Failed to get remote HEAD for %s: %s", url, exc)
        return None


def _get_local_head(path: Path) -> str | None:
    """Return the current commit hash of the local clone."""
    try:
        result = _run_git("rev-parse", "HEAD", cwd=path)
        return result.stdout.strip()
    except Exception as exc:
        logger.warning("Failed to get local HEAD for %s: %s", path, exc)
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
            "Could not resolve default branch for %s (%s); using %s", url, exc, FALLBACK_BRANCH
        )
        return FALLBACK_BRANCH
    for line in result.stdout.splitlines():
        target, _, name = line.partition("\t")
        if name.strip() == "HEAD" and target.startswith("ref: refs/heads/"):
            return target.removeprefix("ref: refs/heads/").strip()
    logger.warning("Remote %s advertises no default branch; using %s", url, FALLBACK_BRANCH)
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
) -> GitSource:
    """Clone or update *source* and return an updated source record.

    If the local clone is missing, clone it.  If ``force`` is True or the
    source is stale, check the remote HEAD and fast-forward if needed.
    """
    path = source.checkout_path

    if not path.exists():
        logger.info("Cloning %s source '%s' from %s", source.kind, source.name, source.url)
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
        logger.warning("Could not update remote URL for '%s': %s", source.name, exc)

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
    path = source.checkout_path
    if path.exists():
        shutil.rmtree(path)
        logger.info("Removed source checkout: %s", path)
