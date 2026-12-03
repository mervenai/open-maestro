"""git diff of a milestone's artifacts (e2 B1.6, MAE-134; DN-e2-6).

Why: the engineer reviewer and the demo viewer want to see what a milestone's
runs produced, view-only (no git write, no Submit PR: design §5.1).

What: :func:`list_artifacts` (``GET /api/artifacts``) and
:func:`milestone_diff` (``GET /api/artifacts/diff``):

- **Files** = the milestone's artifact globs expanded with the detector's
  matcher (:func:`~open_maestro.milestones.detector.match_artifact`; a matched
  directory expands to its files), in a worker thread. Globs that are
  absolute or contain ``..`` are skipped (``milestones.yaml`` is
  agent-writable); every file must resolve inside the root, outside ``.git/``
  and ``.open-maestro/`` (so never a ``PROTECTED_STATE_PATHS`` file), and
  must not be a symlink. Git-ignored files are dropped. Matched files deleted
  since the base are found with ``git diff --diff-filter=D`` and the same glob
  semantics (``segments_match``).
- **Secret-named files** (:data:`SECRET_NAME_PATTERNS`: ``.env``, ``*.pem``,
  ``id_rsa*``, ``*secret*``, ``.pgpass``, ``kubeconfig``, ``*.tfstate*`` …,
  by base name, and ``.docker/config.json`` by path, case-insensitively) are
  listed with status ``excluded`` and are never read, diffed or passed to git.
- **Caps**: at most ``MAX_FILES`` (500) files per milestone and
  ``RESPONSE_DIFF_MAX_BYTES`` (2 MiB) of diff text per response; past either,
  the response has ``truncated: true`` and a notice naming the cap (files past
  the byte cap keep their counts, with ``diff: null`` and ``truncated``).
- **Base** = the ``git_head`` of the milestone's earliest retained run record
  that has one, else ``HEAD``; ``base="head"`` or ``base="run:<id>"``
  overrides. A record's ``git_head`` is untrusted (records are agent- and
  clone-writable): it is used only if it matches ``^[0-9a-f]{40,64}$`` and
  ``git rev-parse --verify --end-of-options <sha>^{commit}`` resolves it;
  otherwise the base is ``HEAD`` with a notice. An unborn ``HEAD`` (no
  commits) has no base: notice ``no commits yet`` and every file is new.
- **Diff** = ``git diff <base> -- <files>`` (committed and uncommitted), plus
  untracked files rendered here as new-file diffs (never ``git add -N``; read
  with ``O_NOFOLLOW``, at most the per-file cap). A matched file with no
  change is ``unchanged``. Per file: 256 KiB cap (``truncated``) and git's
  NUL-byte binary test (``binary``, no text). Diff text is served redacted
  (``redact_text``).
- **Not a git repo** (or no ``git`` binary): ``git: false`` with a notice
  (MAE-134/AC2), never an error. The same for a git index that is a
  symlink, unreadable, not a regular file (a directory, a FIFO) or over 256 MiB
  (``NOTICE_INDEX_REFUSED``, V2-03).

git runs through :mod:`open_maestro.milestones.safe_git`: no shell, no
inherited ``GIT_*`` environment, repo filters and work-tree attributes off,
no external diff or textconv, no lazy fetch or network protocol, no
submodule recursion, a private index copy, a timeout per call.

Pure (no FastAPI); ``ui/routes/artifacts.py`` serves it.

Test: tests/test_artifact_diff.py, tests/test_ui_artifacts.py.
"""

from __future__ import annotations

import asyncio
import fnmatch
import logging
import os
import stat
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Literal

from pydantic import BaseModel, ConfigDict

from open_maestro.events.redact import redact_text
from open_maestro.milestones.detector import match_artifact, segments_match
from open_maestro.milestones.models import Milestone
from open_maestro.milestones.safe_git import (
    DIFF_ARGS,
    INDEX_MAX_BYTES,
    SHA_RE,
    GitFailed,
    IndexRefused,
    Repo,
    argv_chunks,
    in_work_tree,
    nul_list,
    open_repo,
)
from open_maestro.milestones.safe_git import (
    GitTimeout as GitTimeout,  # re-exported: the route and tests catch it here
)
from open_maestro.milestones.safe_git import commit as _commit
from open_maestro.security.shell_match import path_is_protected_state
from open_maestro.turns.records import DEFAULT_KEEP, RunRecord, RunRecordStore

logger = logging.getLogger(__name__)

#: The largest unified diff served per file; the rest is cut (``truncated``).
FILE_DIFF_MAX_BYTES = 256 * 1024
#: The most files listed per milestone (the rest: ``truncated`` + notice).
MAX_FILES = 500
#: The most diff text served per response (later files: ``diff: null``).
RESPONSE_DIFF_MAX_BYTES = 2 * 1024 * 1024
#: Bytes git inspects for a NUL to call a file binary.
BINARY_SNIFF_BYTES = 8000
HEAD_BASE = "head"
RUN_BASE_PREFIX = "run:"
#: Never listed or diffed, whatever a glob says.
EXCLUDED_DIRS = frozenset({".git", ".open-maestro"})
#: Base names listed as ``excluded``: never read or diffed (critique M2).
SECRET_NAME_PATTERNS = (
    ".env",
    ".env.*",
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "id_rsa*",
    "id_ed25519*",
    ".netrc",
    "*.kdbx",
    "credentials*",
    "*secret*",
    ".npmrc",
    ".pypirc",
    # v4.2.0 scan V2-02
    ".pgpass",
    ".htpasswd",
    ".git-credentials",
    "id_dsa*",
    "id_ecdsa*",
    "*.ppk",
    "*.jks",
    "*.keystore",
    "kubeconfig",
    "*.kubeconfig",
    ".dockercfg",
    "*.tfstate*",
    "*.tfvars",
)
#: Root-relative paths (``/`` + path, case-insensitively) listed as ``excluded``.
SECRET_PATH_PATTERNS = ("*/.docker/config.json",)

NOTICE_NOT_GIT = (
    "This project is not a git repository, so there is no artifact diff. "
    "Initialise git and commit to see what a milestone's runs change."
)
NOTICE_INDEX_REFUSED = (
    "The git index is a symlink, is not a regular readable file, or is larger than "
    f"{INDEX_MAX_BYTES // (1024 * 1024)} MiB, so there is no artifact diff."
)
NOTICE_NO_COMMITS = "no commits yet"
NOTICE_NO_RUN_HEAD = "Run {run_id} recorded no git commit; showing changes since HEAD."
NOTICE_BAD_RUN_HEAD = (
    "Run {run_id} recorded a git_head that is not a commit of this repository; "
    "showing changes since HEAD."
)
NOTICE_MAX_FILES = f"Showing the first {MAX_FILES} matched files (the per-milestone cap)."
NOTICE_MAX_BYTES = (
    f"Diff text stops at {RESPONSE_DIFF_MAX_BYTES // (1024 * 1024)} MiB per response; "
    "open a file to load its diff on its own."
)

FileStatus = Literal["added", "modified", "deleted", "untracked", "unchanged", "excluded"]
_GIT_STATUS: dict[str, FileStatus] = {"A": "added", "D": "deleted"}


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_serialization_defaults_required=True)


class DiffBase(_Strict):
    """What the diff is taken against: ``kind: run`` (the ``git_head`` of run
    ``run_id``, started at ``at``) or ``kind: head``; ``ref`` is the commit sha."""

    kind: Literal["run", "head"]
    ref: str
    run_id: str | None = None
    at: str | None = None


class ArtifactFile(_Strict):
    """One matched artifact: its status against the base and its line counts
    (both 0 for a binary, unchanged or ``excluded`` file; an over-cap
    untracked file counts the lines of its first 256 KiB)."""

    path: str
    status: FileStatus
    added: int
    removed: int
    binary: bool


class ArtifactFileDiff(ArtifactFile):
    """An ``ArtifactFile`` with its unified ``diff`` text (redacted; null when
    binary or unchanged), cut at 256 KiB (``truncated``)."""

    truncated: bool
    diff: str | None


class ArtifactList(_Strict):
    """``GET /api/artifacts?milestone=``: ``git: false`` with a ``notice`` and no
    files outside git; ``base`` null when there is no commit to diff against;
    ``truncated`` when a cap (``MAX_FILES``, ``RESPONSE_DIFF_MAX_BYTES``) cut
    the response, named in ``notice``."""

    git: bool
    notice: str | None
    base: DiffBase | None
    truncated: bool = False
    files: list[ArtifactFile]


class ArtifactDiff(_Strict):
    """``GET /api/artifacts/diff?milestone=&path=&base=``: as ``ArtifactList``,
    each file with its diff (only ``path`` when given)."""

    git: bool
    notice: str | None
    base: DiffBase | None
    truncated: bool = False
    files: list[ArtifactFileDiff]


class UnknownRun(LookupError):  # noqa: N818 - reads as a status
    """``base=run:<id>`` names no retained run record."""


class UnknownArtifact(LookupError):  # noqa: N818 - reads as a status
    """``path`` is not one of the milestone's matched files."""


def is_secret_name(rel: str) -> bool:
    """Why: critique M2: a glob such as ``config/`` or ``docs/*`` must not put
    a key file or an env file on screen (the redactor is a second line only).
    What: True when the base name of ``rel`` matches a
    :data:`SECRET_NAME_PATTERNS` entry or ``/`` + ``rel`` a
    :data:`SECRET_PATH_PATTERNS` one (case-insensitively), or ``rel`` is a
    ``PROTECTED_STATE_PATHS`` file.
    Test: True for "docs/.env.local", "keys/ID_RSA.pub", "a/my-secrets.md",
    "home/.docker/config.json"; False for "docs/blueprint.md", "docs/config.json".
    """
    path = f"/{rel}".casefold()
    name = path.rsplit("/", 1)[-1]
    return (
        path_is_protected_state(rel)
        or any(fnmatch.fnmatchcase(name, pattern) for pattern in SECRET_NAME_PATTERNS)
        or any(fnmatch.fnmatchcase(path, pattern) for pattern in SECRET_PATH_PATTERNS)
    )


def _is_safe_file(root: Path, path: Path) -> bool:
    try:
        rel = path.relative_to(root)
        if EXCLUDED_DIRS.intersection(rel.parts) or path.is_symlink() or not path.is_file():
            return False
        return path.resolve().is_relative_to(root)
    except (OSError, ValueError):
        return False


def _safe_patterns(milestone: Milestone) -> list[str]:
    patterns: list[str] = []
    for artifact in milestone.artifacts:
        raw = artifact.path.replace("\\", "/")
        pure = PurePosixPath(raw)
        if "\x00" in raw or pure.is_absolute() or ".." in pure.parts or not pure.parts:
            logger.warning("Artifact diff: ignoring unsafe artifact glob %r", artifact.path)
            continue
        patterns.append(raw)
    return patterns


def matched_files(root: Path, milestone: Milestone, limit: int | None = None) -> list[str]:
    """Why: the files a milestone's artifact globs name today, as the detector
    sees them, but only regular in-project files (build plan §7).
    What: sorted root-relative POSIX paths (directories expanded to files);
    with ``limit``, the walk stops once more than ``limit`` files are found
    (the caller sees ``limit + 1`` and reports the cap).
    Blocking (filesystem walk): call it in a thread.
    Test: tests/test_artifact_diff.py::test_matched_files_equal_the_detector,
    ::test_unsafe_globs_and_symlinks_are_skipped, ::test_the_file_cap_truncates.
    """
    root = root.resolve()
    found: set[str] = set()
    for pattern in _safe_patterns(milestone):
        for rel in match_artifact(root, pattern):
            hit = root / rel
            walk: Iterable[Path] = (
                hit.rglob("*") if hit.is_dir() and not hit.is_symlink() else (hit,)
            )
            for path in walk:
                if _is_safe_file(root, path):
                    found.add(path.relative_to(root).as_posix())
                    if limit is not None and len(found) > limit:
                        return sorted(found)
    return sorted(found)


def _glob_names(rel: str, pattern: str) -> bool:
    """Why: a deleted file is not on disk for the detector's matcher; match its
    path with the same meaning (``rglob``: the glob may start at any depth; an
    exact path or a directory prefix). Test: ("a/docs/x.md", "docs/*.md") is True."""
    pat = pattern.strip("/")
    if not pat:
        return False
    if rel == pat or rel.startswith(f"{pat}/"):
        return True
    return segments_match(tuple(rel.split("/")), ("**", *pat.split("/")))


def _earliest_run_with_head(root: Path, epic_id: str, milestone_id: str) -> RunRecord | None:
    records = [
        r
        for r in RunRecordStore(root).list_recent(limit=DEFAULT_KEEP)
        if r.epic_id == epic_id and r.milestone_id == milestone_id and r.git_head
    ]
    return min(records, key=lambda r: (r.started, r.id), default=None)


def _load_run(root: Path, run_id: str) -> RunRecord:
    try:
        record = RunRecordStore(root).get(run_id)
    except ValueError as exc:
        raise UnknownRun(run_id) from exc
    if record is None:
        raise UnknownRun(run_id)
    return record


async def resolve_base(
    repo: Repo, epic_id: str, milestone_id: str, base: str | None, head: str | None
) -> tuple[DiffBase | None, str | None]:
    """Why: DN-e2-6: "changed" means since the milestone's first recorded run,
    so a commit in between does not empty the diff; the record is untrusted.
    What: (base, notice). ``base`` None: the earliest retained run of the
    milestone with a ``git_head``, else HEAD; ``"head"``: HEAD;
    ``"run:<id>"``: that run (``UnknownRun`` when missing). A run whose
    ``git_head`` is missing, malformed or not a commit falls back to HEAD with
    a notice. ``head`` None (unborn HEAD): no base, notice ``no commits yet``.
    Test: tests/test_artifact_diff.py base cases.
    """
    record: RunRecord | None = None
    if base is not None and base.startswith(RUN_BASE_PREFIX):
        run_id = base.removeprefix(RUN_BASE_PREFIX)
        record = await asyncio.to_thread(_load_run, repo.root, run_id)
    elif base is None:
        record = await asyncio.to_thread(_earliest_run_with_head, repo.root, epic_id, milestone_id)
    if head is None:
        return None, NOTICE_NO_COMMITS
    head_base = DiffBase(kind="head", ref=head)
    if record is None:
        return head_base, None
    if not record.git_head:
        return head_base, NOTICE_NO_RUN_HEAD.format(run_id=record.id)
    sha = record.git_head
    commit = await _commit(repo, f"{sha}^{{commit}}") if SHA_RE.match(sha) else None
    if commit is None:
        logger.warning("Artifact diff: run %s has an unusable git_head; using HEAD", record.id)
        return head_base, NOTICE_BAD_RUN_HEAD.format(run_id=record.id)
    started = record.started.isoformat()
    return DiffBase(kind="run", ref=commit, run_id=record.id, at=started), None


def _cap(text: str) -> tuple[str, bool]:
    """Why/What: ``text`` cut at ``FILE_DIFF_MAX_BYTES`` on a line end; (text,
    cut?). Test: _cap("a\\n" * 200_000)[1] is True."""
    raw = text.encode("utf-8")
    if len(raw) <= FILE_DIFF_MAX_BYTES:
        return text, False
    cut = raw[:FILE_DIFF_MAX_BYTES]
    cut = cut[: cut.rfind(b"\n") + 1] or cut
    return cut.decode("utf-8", "ignore"), True


def _read_untracked(root: Path, rel: str) -> tuple[bytes, bool]:
    """Why: critique L5: the file was checked for a symlink when listed; it may
    have been swapped for one since. What: (the first ``FILE_DIFF_MAX_BYTES``
    + 1 bytes, the file is longer than that), opened with ``O_NOFOLLOW`` and
    checked as a regular file by ``fstat``; ``OSError`` otherwise.
    Test: ::test_an_untracked_file_swapped_for_a_symlink_is_not_read."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(root / rel, flags)
    with os.fdopen(fd, "rb") as handle:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError(f"{rel} is not a regular file")
        head = handle.read(FILE_DIFF_MAX_BYTES + 1)
    return head[:FILE_DIFF_MAX_BYTES], len(head) > FILE_DIFF_MAX_BYTES


def _new_file(root: Path, rel: str, *, with_diff: bool) -> ArtifactFileDiff:
    """Why: untracked files are not in ``git diff``, and ``git add -N`` would
    write the index; render them here as git would show a new file.
    What: the line count of the file's first ``FILE_DIFF_MAX_BYTES`` as
    ``added`` and, when asked, a new-file unified diff (binary: no text; an
    over-cap file is ``truncated``). Status is set by the caller.
    Test: tests/test_artifact_diff.py::test_untracked_file_renders_as_new."""
    head, over = _read_untracked(root, rel)
    if b"\0" in head[:BINARY_SNIFF_BYTES]:
        return _plain(rel, "untracked", binary=True)
    lines = head.count(b"\n") + (1 if head and not head.endswith(b"\n") else 0)
    no_eol = not over and bool(head) and not head.endswith(b"\n")
    diff: str | None = None
    if with_diff:
        # ``split("\n")``, not ``splitlines``: a lone CR or a form feed stays in its line.
        body = head.decode("utf-8", "replace").split("\n")
        if body and body[-1] == "":
            body.pop()
        text = "\n".join(
            [
                f"diff --git a/{rel} b/{rel}",
                "new file mode 100644",
                "--- /dev/null",
                f"+++ b/{rel}",
                *([f"@@ -0,0 +1,{lines} @@"] if lines else []),
                *(f"+{line}" for line in body),
                *([r"\ No newline at end of file"] if no_eol else []),
            ]
        )
        diff = text + "\n"
    capped, truncated = _cap(diff) if diff else (diff, False)
    return ArtifactFileDiff(
        path=rel,
        status="untracked",
        added=lines,
        removed=0,
        binary=False,
        truncated=truncated or (over and with_diff),
        diff=redact_text(capped, max_bytes=None) if capped else None,
    )


def _split_patch(patch: str, order: list[str]) -> dict[str, str]:
    """Why: a ``diff --git`` header quotes odd names (``"a/we\\"ird"``), so
    it cannot be matched against the path (critique L2).
    What: one ``git diff`` output cut at each ``diff --git `` line (content
    lines always carry a `` ``/``+``/``-`` prefix) and paired, in order, with
    ``order`` (the ``--numstat`` paths of the same diff: git emits both in
    one order); a count mismatch pairs nothing (logged).
    Test: ::test_split_patch_pairs_by_order, ::test_an_odd_file_name_gets_its_diff.
    """
    chunks: list[list[str]] = []
    for line in patch.splitlines(keepends=True):
        if line.startswith("diff --git "):
            chunks.append([])
        if chunks:
            chunks[-1].append(line)
    if len(chunks) != len(order):
        logger.warning("Artifact diff: %d patches for %d files", len(chunks), len(order))
        return {}
    return {path: "".join(chunk) for path, chunk in zip(order, chunks, strict=True)}


@dataclass
class _GitView:
    """Why/What: what git says about the readable matched files: tracked and
    untracked sets, and for changed tracked files their status, counts
    (added, removed, binary) and patch. Test: via _collect_in."""

    tracked: set[str] = field(default_factory=set)
    untracked: set[str] = field(default_factory=set)
    statuses: dict[str, FileStatus] = field(default_factory=dict)
    counts: dict[str, tuple[int, int, bool]] = field(default_factory=dict)
    patches: dict[str, str] = field(default_factory=dict)


async def _git_view(repo: Repo, base: str | None, paths: list[str], *, with_diff: bool) -> _GitView:
    view = _GitView()
    if not paths:
        return view
    view.tracked = set(nul_list(await repo.git_paths("ls-files", "-z", "--cached", paths=paths)))
    others = await repo.git_paths("ls-files", "-z", "--others", "--exclude-standard", paths=paths)
    view.untracked = set(nul_list(others))
    if base is None:
        return view
    changed_args = ("diff", *DIFF_ARGS, "--name-status", "-z", base)
    tokens = nul_list(
        await repo.git_paths(*changed_args, paths=[p for p in paths if p not in view.untracked])
    )
    view.statuses = {
        path: _GIT_STATUS.get(code[:1], "modified")
        for code, path in zip(tokens[::2], tokens[1::2], strict=False)
    }
    # numstat and patch per chunk, so each patch pairs with its numstat order.
    for chunk in argv_chunks(sorted(view.statuses)):
        _, num_out = await repo.git("diff", *DIFF_ARGS, "--numstat", "-z", base, "--", *chunk)
        order: list[str] = []
        for entry in nul_list(num_out):
            added, removed, path = (entry.split("\t", 2) + ["", ""])[:3]
            binary = added == "-"
            view.counts[path] = (0 if binary else int(added), 0 if binary else int(removed), binary)
            order.append(path)
        if with_diff:
            _, patch = await repo.git("diff", *DIFF_ARGS, base, "--", *chunk)
            view.patches.update(_split_patch(patch.decode("utf-8", "replace"), order))
    return view


async def _deleted(repo: Repo, base: str, patterns: list[str]) -> list[str]:
    _, out = await repo.git("diff", *DIFF_ARGS, "--name-only", "--diff-filter=D", "-z", base, "--")
    return [
        p
        for p in nul_list(out)
        if not EXCLUDED_DIRS.intersection(p.split("/"))
        and any(_glob_names(p, pat) for pat in patterns)
    ]


async def _collect(
    root: Path,
    epic_id: str,
    milestone: Milestone,
    base: str | None,
    path: str | None,
    *,
    with_diff: bool,
) -> ArtifactDiff:
    root = root.resolve()
    if not await in_work_tree(root):
        return ArtifactDiff(git=False, notice=NOTICE_NOT_GIT, base=None, files=[])
    try:
        async with open_repo(root) as repo:
            return await _collect_in(repo, epic_id, milestone, base, path, with_diff=with_diff)
    except IndexRefused:
        logger.warning("Artifact diff: refusing the git index of %s (V2-03)", root)
        return ArtifactDiff(git=False, notice=NOTICE_INDEX_REFUSED, base=None, files=[])


async def _matched(
    repo: Repo, milestone: Milestone, base: DiffBase | None
) -> tuple[list[str], bool]:
    """Why/What: the matched files plus those deleted since ``base``, sorted,
    at most ``MAX_FILES``; (files, capped?). Test: ::test_the_file_cap_truncates."""
    matched = await asyncio.to_thread(matched_files, repo.root, milestone, MAX_FILES)
    if base is not None:
        deleted = await _deleted(repo, base.ref, _safe_patterns(milestone))
        matched = sorted({*matched, *deleted})
    return matched[:MAX_FILES], len(matched) > MAX_FILES


async def _collect_in(
    repo: Repo,
    epic_id: str,
    milestone: Milestone,
    base: str | None,
    path: str | None,
    *,
    with_diff: bool,
) -> ArtifactDiff:
    head = await _commit(repo, "HEAD^{commit}")
    diff_base, notice = await resolve_base(repo, epic_id, milestone.id, base, head)
    matched, capped = await _matched(repo, milestone, diff_base)
    notices = [n for n in (notice, NOTICE_MAX_FILES if capped else None) if n]
    if path is not None:
        if path not in matched:
            raise UnknownArtifact(path)
        matched = [path]
    readable = [p for p in matched if not is_secret_name(p)]
    ref = diff_base.ref if diff_base else None
    view = await _git_view(repo, ref, readable, with_diff=with_diff)
    budget = RESPONSE_DIFF_MAX_BYTES
    files: list[ArtifactFileDiff] = []
    for rel in matched:
        entry = await _entry(
            repo.root, rel, view, has_base=diff_base is not None, with_diff=with_diff
        )
        if entry is None:
            continue
        size = len(entry.diff.encode("utf-8")) if entry.diff else 0
        if size > budget:
            entry, budget = entry.model_copy(update={"diff": None, "truncated": True}), -1
        else:
            budget -= size
        files.append(entry)
    if budget < 0:
        notices.append(NOTICE_MAX_BYTES)
    return ArtifactDiff(
        git=True,
        notice=" ".join(notices) or None,
        base=diff_base,
        truncated=capped or budget < 0,
        files=files,
    )


async def _entry(
    root: Path, rel: str, view: _GitView, *, has_base: bool, with_diff: bool
) -> ArtifactFileDiff | None:
    """Why/What: one matched file's entry: ``excluded`` (secret name, never
    read), a changed tracked file with its counts and capped, redacted patch,
    a new file (untracked, or tracked with no base), ``unchanged``, or None
    (git-ignored, or an untracked file gone since it was listed). A file that
    cannot be read raises ``GitFailed`` (500 ``diff_failed``).
    Test: tests/test_artifact_diff.py status cases."""
    if is_secret_name(rel):
        return _plain(rel, "excluded")
    if rel in view.statuses:
        added, removed, binary = view.counts.get(rel, (0, 0, False))
        patch = view.patches.get(rel) if not binary else None
        text, truncated = _cap(patch) if patch else (None, False)
        diff = redact_text(text, max_bytes=None) if text else None
        return ArtifactFileDiff(
            path=rel,
            status=view.statuses[rel],
            added=added,
            removed=removed,
            binary=binary,
            truncated=truncated,
            diff=diff,
        )
    if rel in view.untracked or (not has_base and rel in view.tracked):
        try:
            entry = await asyncio.to_thread(_new_file, root, rel, with_diff=with_diff)
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise GitFailed(f"cannot read {rel}: {exc.strerror or exc}") from exc
        status: FileStatus = "untracked" if rel in view.untracked else "added"
        return entry.model_copy(update={"status": status})
    if rel in view.tracked:
        return _plain(rel, "unchanged")
    return None  # git-ignored: not an artifact the milestone produced for review.


def _plain(rel: str, status: FileStatus, *, binary: bool = False) -> ArtifactFileDiff:
    return ArtifactFileDiff(
        path=rel, status=status, added=0, removed=0, binary=binary, truncated=False, diff=None
    )


async def list_artifacts(
    root: Path, epic_id: str, milestone: Milestone, base: str | None = None
) -> ArtifactList:
    """Why: the Artifacts view's file list with ``+/-`` counts (MAE-134/AC1).
    What: ``ArtifactList`` (no diff text); see the module docstring.
    Test: tests/test_ui_artifacts.py::test_list_counts_match_the_diff."""
    result = await _collect(root, epic_id, milestone, base, None, with_diff=False)
    return ArtifactList(
        git=result.git,
        notice=result.notice,
        base=result.base,
        truncated=result.truncated,
        files=[ArtifactFile(**f.model_dump(exclude={"truncated", "diff"})) for f in result.files],
    )


async def milestone_diff(
    root: Path, epic_id: str, milestone: Milestone, base: str | None = None, path: str | None = None
) -> ArtifactDiff:
    """Why: MAE-134/AC1: the unified diff of a milestone's changed artifacts.
    What: ``ArtifactDiff``; ``path`` narrows to one matched file
    (``UnknownArtifact`` otherwise); ``base`` as :func:`resolve_base`.
    Raises ``UnknownRun``, ``GitTimeout`` and ``GitFailed``.
    Test: tests/test_artifact_diff.py."""
    return await _collect(root, epic_id, milestone, base, path, with_diff=True)
