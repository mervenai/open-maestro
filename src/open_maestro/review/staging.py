"""Staged review root: personas audit a copy of the project, not the project (MAE-158).

A tool guard or deny rule filters what a persona *names*; it cannot filter
what a recursive search *returns* (``grep -r``, ``rg --hidden``, ``find``), a
glob spelled around the name (``.open-m*``), or a runtime with no tool
interception at all (kimi-cli without ACP). So every persona runs with its
cwd in a temporary copy of the project that holds only the reviewable tree:

* in a git repository, ``git ls-files --cached --others --exclude-standard``
  (tracked plus untracked-but-not-ignored, so ``.gitignore`` holds); else a
  walk of the tree;
* minus :data:`STAGE_EXCLUDED_DIRS` (``.open-maestro/`` and ``.git/`` above
  all) and ``*.pyc``, and minus any symlink resolving into an excluded
  directory or out of the project;
* plus the document under review and its companion documents even when
  ignored.

The copy is capped at :data:`MAX_STAGE_BYTES` / :data:`MAX_STAGE_FILES`
(:class:`StagingError` otherwise) and removed when the review ends, also on
error.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import tempfile
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from open_maestro.runtime.permissions import STATE_DIR_NAME

logger = logging.getLogger(__name__)

STAGE_EXCLUDED_DIRS: frozenset[str] = frozenset(
    {STATE_DIR_NAME, ".git", "node_modules", ".venv", "dist", "__pycache__"}
)
STAGE_EXCLUDED_SUFFIXES: tuple[str, ...] = (".pyc",)
MAX_STAGE_BYTES = 200 * 1024 * 1024
MAX_STAGE_FILES = 20_000
STAGE_PREFIX = "maestro-review-"
# Companion documents the personas are pointed at (see
# ``blueprint._default_persona_kwargs``); staged even when gitignored.
COMPANION_GLOBS: tuple[str, ...] = ("docs/blueprint*.md", "docs/*PRD*.md", "requirements/*.md")


class StagingError(RuntimeError):
    """The project cannot be staged for review (too large, unreadable)."""


@dataclass(frozen=True)
class StagedReview:
    """Where a review's personas run.

    Why: the review needs both the staged paths (for the personas) and the
    originals (for the ledger and reports).
    What: the staged ``root``, the ``doc`` at its staged location, and what
    was copied (``files``, ``bytes``, ``source`` = "git" or "walk").
    Test: stage_project(p, p / "docs/a.md").doc == root / "docs/a.md".
    """

    root: Path
    doc: Path
    files: int
    bytes: int
    source: str

    def to_staged(self, path: Path, project: Path) -> Path:
        """Why/What: *path* under *project* mapped to its staged location
        (unchanged when outside *project*). Test: p/"src/a.py" -> root/"src/a.py".
        """
        try:
            return self.root / path.resolve().relative_to(project.resolve())
        except ValueError:
            return path


def _excluded(rel: Path) -> bool:
    """Why/What: True when *rel* lies in an excluded directory or is bytecode.
    Test: ".open-maestro/gates/x.json", "a/node_modules/b.js", "x.pyc" -> True;
    "src/app.py" -> False.
    """
    return any(part in STAGE_EXCLUDED_DIRS for part in rel.parts) or rel.name.endswith(
        STAGE_EXCLUDED_SUFFIXES
    )


def _git_files(project: Path) -> list[Path] | None:
    """Why: in a git repository, ``.gitignore`` already says what is not source.
    What: tracked plus untracked-not-ignored paths relative to *project*, or
    None when *project* is not a git work tree (or git is unavailable).
    Test: a repo with an ignored ``build/`` lists no ``build/`` path.
    """
    if not (project / ".git").exists() or shutil.which("git") is None:
        return None
    try:
        proc = subprocess.run(
            [
                "git",
                "-C",
                str(project),
                "ls-files",
                "-z",
                "--cached",
                "--others",
                "--exclude-standard",
            ],
            capture_output=True,
            timeout=60,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    names = proc.stdout.decode("utf-8", errors="surrogateescape").split("\0")
    return [Path(name) for name in names if name]


def _walk_files(project: Path) -> Iterator[Path]:
    """Why/What: every file under *project* (relative), pruning excluded
    directories before descending. Test: no path under ``.open-maestro``.
    """
    for dirpath, dirnames, filenames in os.walk(project):
        dirnames[:] = [d for d in dirnames if d not in STAGE_EXCLUDED_DIRS]
        for name in filenames:
            yield (Path(dirpath) / name).relative_to(project)


def _source_of(src: Path, project: Path, state: Path) -> Path | None:
    """Why: a symlink can point into the state or out of the project.
    What: *src* resolved when it is a regular file inside *project* and not
    in an excluded directory, else None. Test: docs/ledger.json -> gates -> None.
    """
    try:
        real = src.resolve(strict=True)
    except (OSError, RuntimeError):
        return None
    if not real.is_file() or not real.is_relative_to(project) or real.is_relative_to(state):
        return None
    return None if _excluded(real.relative_to(project)) else real


def _candidates(project: Path, extra: Iterable[Path]) -> tuple[list[Path], str]:
    """Why/What: the relative paths to stage and how they were listed.
    Test: a project with docs/a.md and .open-maestro/gates/x.json -> [docs/a.md].
    """
    listed = _git_files(project)
    source = "git" if listed is not None else "walk"
    rels = list(listed if listed is not None else _walk_files(project))
    for pattern in COMPANION_GLOBS:
        rels.extend(p.relative_to(project) for p in project.glob(pattern))
    for path in extra:
        try:
            rels.append(path.resolve().relative_to(project))
        except ValueError:
            continue
    return list(dict.fromkeys(rel for rel in rels if not _excluded(rel))), source


def _copy_tree(
    project: Path, root: Path, rels: list[Path], max_bytes: int, max_files: int
) -> tuple[int, int]:
    """Why/What: copy each staged path into *root*, enforcing the caps.
    Raises StagingError past *max_files* files or *max_bytes* bytes.
    Test: a 3-file project with max_files=2 -> StagingError.
    """
    state = (project / STATE_DIR_NAME).resolve()
    files = total = 0
    for rel in rels:
        real = _source_of(project / rel, project, state)
        if real is None:
            continue
        files += 1
        total += real.stat().st_size
        if files > max_files or total > max_bytes:
            raise StagingError(
                f"project too large to stage for review: over {max_files} files or "
                f"{max_bytes // (1024 * 1024)} MB (exclude build output via .gitignore)"
            )
        dest = root / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(real, dest)
    return files, total


def stage_project(
    project: Path,
    doc: Path,
    *,
    extra: Iterable[Path] = (),
    max_bytes: int = MAX_STAGE_BYTES,
    max_files: int = MAX_STAGE_FILES,
) -> StagedReview:
    """Why: MAE-158: nothing under a persona's reach may be Maestro state,
    whatever the tool or runtime.
    What: a temp-dir copy of *project* (see the module docstring) with *doc*
    and *extra* files always included; a *doc* outside *project* lands at the
    staged root under its own name. The caller removes it (:func:`staged_review`).
    Test: tests/test_review_staging.py.
    """
    project = project.resolve()
    doc = doc.resolve()
    root = Path(tempfile.mkdtemp(prefix=STAGE_PREFIX))
    try:
        rels, source = _candidates(project, [doc, *extra])
        files, total = _copy_tree(project, root, rels, max_bytes, max_files)
        if doc.is_relative_to(project):
            staged_doc = root / doc.relative_to(project)
        else:
            staged_doc = root / doc.name
            if staged_doc.exists():
                staged_doc = root / "_review" / doc.name
        if not staged_doc.exists():
            # Outside the project, or a symlink the copy refused: the doc
            # itself is always reviewable.
            staged_doc.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(doc, staged_doc)
            files += 1
    except BaseException:
        shutil.rmtree(root, ignore_errors=True)
        raise
    logger.info("staged %d files (%d bytes, %s) for review at %s", files, total, source, root)
    return StagedReview(root=root, doc=staged_doc, files=files, bytes=total, source=source)


@contextmanager
def staged_review(
    project: Path, doc: Path, *, extra: Iterable[Path] = ()
) -> Iterator[StagedReview]:
    """Why: the staged copy must not outlive the review, even on error.
    What: :func:`stage_project`, removed on exit.
    Test: the root exists inside the block and not after it, also on raise.
    """
    staged = stage_project(project, doc, extra=extra)
    try:
        yield staged
    finally:
        shutil.rmtree(staged.root, ignore_errors=True)
