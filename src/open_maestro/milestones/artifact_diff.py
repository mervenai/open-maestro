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
  and ``.open-maestro/``, and must not be a symlink. Git-ignored files are
  dropped. Matched files deleted since the base are found with ``git diff
  --diff-filter=D`` and the same glob semantics (``segments_match``).
- **Base** = the ``git_head`` of the milestone's earliest retained run record
  that has one, else ``HEAD``; ``base="head"`` or ``base="run:<id>"``
  overrides. A record's ``git_head`` is untrusted (records are agent- and
  clone-writable): it is used only if it matches ``^[0-9a-f]{40,64}$`` and
  ``git rev-parse --verify --end-of-options <sha>^{commit}`` resolves it;
  otherwise the base is ``HEAD`` with a notice. An unborn ``HEAD`` (no
  commits) has no base: notice ``no commits yet`` and every file is new.
- **Diff** = ``git diff <base> -- <files>`` (committed and uncommitted), plus
  untracked files rendered here as new-file diffs (never ``git add -N``). A
  matched file with no change is ``unchanged``. Per file: 256 KiB cap
  (``truncated``) and git's NUL-byte binary test (``binary``, no text).
  Diff text is served redacted (``redact_text``).
- **Not a git repo** (or no ``git`` binary): ``git: false`` with a notice
  (MAE-134/AC2), never an error.

Every git call is an argv list (no shell) through :func:`_git`:
``--no-optional-locks`` (no index refresh write), ``--no-ext-diff
--no-textconv`` (no repo-configured commands), ``core.fsmonitor=false``,
``GIT_LITERAL_PATHSPECS=1`` (no pathspec magic from file names),
``GIT_TERMINAL_PROMPT=0``, ``--`` before paths and a 10 s timeout
(:class:`GitTimeout`).

Pure (no FastAPI); ``ui/routes/artifacts.py`` serves it.

Test: tests/test_artifact_diff.py, tests/test_ui_artifacts.py.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import re
import shutil
import tempfile
from collections.abc import AsyncIterator, Iterable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Literal

from pydantic import BaseModel, ConfigDict

from open_maestro.events.redact import redact_text
from open_maestro.milestones.detector import match_artifact, segments_match
from open_maestro.milestones.models import Milestone
from open_maestro.turns.records import DEFAULT_KEEP, RunRecord, RunRecordStore

logger = logging.getLogger(__name__)

#: Every git call is killed after this many seconds (``GitTimeout``, 504).
GIT_TIMEOUT_S = 10.0
#: The largest unified diff served per file; the rest is cut (``truncated``).
FILE_DIFF_MAX_BYTES = 256 * 1024
#: The most git output read per call; the rest is drained and dropped.
GIT_OUTPUT_MAX_BYTES = 32 * 1024 * 1024
#: Bytes git inspects for a NUL to call a file binary.
BINARY_SNIFF_BYTES = 8000
#: A recorded ``git_head`` must look like a full SHA-1 or SHA-256 object name.
SHA_RE = re.compile(r"^[0-9a-f]{40,64}$")
HEAD_BASE = "head"
RUN_BASE_PREFIX = "run:"
#: Never listed or diffed, whatever a glob says.
EXCLUDED_DIRS = frozenset({".git", ".open-maestro"})

NOTICE_NOT_GIT = (
    "This project is not a git repository, so there is no artifact diff. "
    "Initialise git and commit to see what a milestone's runs change."
)
NOTICE_NO_COMMITS = "no commits yet"
NOTICE_NO_RUN_HEAD = "Run {run_id} recorded no git commit; showing changes since HEAD."
NOTICE_BAD_RUN_HEAD = (
    "Run {run_id} recorded a git_head that is not a commit of this repository; "
    "showing changes since HEAD."
)

_GIT_ENV = {
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_LITERAL_PATHSPECS": "1",
    "GIT_OPTIONAL_LOCKS": "0",
    "LC_ALL": "C",
}
_GIT_ARGV = (
    "git",
    "--no-optional-locks",
    "-c",
    "core.quotePath=false",
    "-c",
    "core.fsmonitor=false",
    "-c",
    "diff.noprefix=false",
    "-c",
    "diff.mnemonicPrefix=false",
)
_DIFF_ARGS = ("--no-color", "--no-ext-diff", "--no-textconv", "--no-renames", "--relative")

FileStatus = Literal["added", "modified", "deleted", "untracked", "unchanged"]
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
    (both 0 for a binary or unchanged file)."""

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
    files outside git; ``base`` null when there is no commit to diff against."""

    git: bool
    notice: str | None
    base: DiffBase | None
    files: list[ArtifactFile]


class ArtifactDiff(_Strict):
    """``GET /api/artifacts/diff?milestone=&path=&base=``: as ``ArtifactList``,
    each file with its diff (only ``path`` when given)."""

    git: bool
    notice: str | None
    base: DiffBase | None
    files: list[ArtifactFileDiff]


class UnknownRun(LookupError):  # noqa: N818 - reads as a status
    """``base=run:<id>`` names no retained run record."""


class UnknownArtifact(LookupError):  # noqa: N818 - reads as a status
    """``path`` is not one of the milestone's matched files."""


class GitTimeout(TimeoutError):  # noqa: N818 - reads as a status
    """A git call ran past ``GIT_TIMEOUT_S``."""


class _GitMissingError(OSError):
    """The ``git`` binary is missing: treated as a non-git project."""


async def _drain(stream: asyncio.StreamReader, cap: int) -> bytes:
    buf = bytearray()
    while chunk := await stream.read(65536):
        if len(buf) < cap:
            buf += chunk[: cap - len(buf)]
    return bytes(buf)


async def _git(root: Path, *args: str, env: dict[str, str] | None = None) -> tuple[int, bytes]:
    """Why: one hardened, non-blocking way to ask git (DN-e2-6, build plan §7).
    What: runs ``git <hardening> -C root <args>`` without a shell, stdin closed,
    stderr dropped, stdout capped, ``env`` over the hardened environment;
    returns (exit code, stdout). Raises
    ``GitTimeout`` after ``GIT_TIMEOUT_S`` (the process is killed) and
    ``_GitMissingError`` when git is not installed.
    Test: tests/test_artifact_diff.py::test_git_timeout_raises.
    """
    try:
        proc = await asyncio.create_subprocess_exec(
            *_GIT_ARGV,
            "-C",
            str(root),
            *args,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            env={**os.environ, **_GIT_ENV, **(env or {})},
        )
    except FileNotFoundError as exc:
        raise _GitMissingError(str(exc)) from exc
    assert proc.stdout is not None
    try:
        out = await asyncio.wait_for(_drain(proc.stdout, GIT_OUTPUT_MAX_BYTES), GIT_TIMEOUT_S)
        code = await asyncio.wait_for(proc.wait(), GIT_TIMEOUT_S)
    except TimeoutError as exc:
        proc.kill()
        await proc.wait()
        raise GitTimeout(f"git {args[0]} timed out after {GIT_TIMEOUT_S:g}s") from exc
    return code, out


def _nul_list(out: bytes) -> list[str]:
    return [p for p in out.decode("utf-8", "surrogateescape").split("\0") if p]


async def _in_work_tree(root: Path) -> bool:
    try:
        code, out = await _git(root, "rev-parse", "--is-inside-work-tree")
    except _GitMissingError:
        return False
    return code == 0 and out.strip() == b"true"


@dataclass(frozen=True)
class _Repo:
    """Why: porcelain ``git diff <commit>`` rewrites ``.git/index`` to refresh
    stat-dirty entries even with ``--no-optional-locks``; a view-only request
    must not write the project (build plan X-10).
    What: a work tree plus the private index copy every call reads
    (``GIT_INDEX_FILE``), so git refreshes the copy, never the real index.
    Test: tests/test_artifact_diff.py::test_a_diff_request_does_not_touch_the_index.
    """

    root: Path
    index: Path

    async def git(self, *args: str) -> tuple[int, bytes]:
        """Why/What: ``_git`` in this work tree on the private index. Test: above."""
        return await _git(self.root, *args, env={"GIT_INDEX_FILE": str(self.index)})


@contextlib.asynccontextmanager
async def _private_index(root: Path) -> AsyncIterator[_Repo]:
    """Why/What: a ``_Repo`` whose index is a temp copy of the real one (none
    on an unborn repo with nothing staged), deleted on exit. Test: as _Repo."""
    _, out = await _git(root, "rev-parse", "--path-format=absolute", "--git-path", "index")
    real = Path(out.decode("utf-8", "surrogateescape").strip())
    with tempfile.TemporaryDirectory(prefix="maestro-diff-") as tmp:
        copy = Path(tmp) / "index"
        if real.is_file():
            await asyncio.to_thread(shutil.copyfile, real, copy)
        yield _Repo(root, copy)


async def _commit(repo: _Repo, ref: str) -> str | None:
    """Why/What: the full sha ``ref`` names when it is a commit, else None.
    ``--end-of-options`` keeps a ref from being read as an option.
    Test: _commit(repo, "HEAD") on an unborn repo is None."""
    code, out = await repo.git("rev-parse", "--verify", "--quiet", "--end-of-options", ref)
    sha = out.decode("ascii", "replace").strip()
    return sha if code == 0 and SHA_RE.match(sha) else None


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


def matched_files(root: Path, milestone: Milestone) -> list[str]:
    """Why: the files a milestone's artifact globs name today, as the detector
    sees them, but only regular in-project files (build plan §7).
    What: sorted root-relative POSIX paths (directories expanded to files).
    Blocking (filesystem walk): call it in a thread.
    Test: tests/test_artifact_diff.py::test_matched_files_equal_the_detector,
    ::test_unsafe_globs_and_symlinks_are_skipped.
    """
    root = root.resolve()
    found: set[str] = set()
    for pattern in _safe_patterns(milestone):
        for rel in match_artifact(root, pattern):
            hit = root / rel
            walk: Iterable[Path] = (
                hit.rglob("*") if hit.is_dir() and not hit.is_symlink() else (hit,)
            )
            found.update(p.relative_to(root).as_posix() for p in walk if _is_safe_file(root, p))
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
    repo: _Repo, epic_id: str, milestone_id: str, base: str | None, head: str | None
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
    raw = text.encode("utf-8")
    if len(raw) <= FILE_DIFF_MAX_BYTES:
        return text, False
    cut = raw[:FILE_DIFF_MAX_BYTES]
    cut = cut[: cut.rfind(b"\n") + 1] or cut
    return cut.decode("utf-8", "ignore"), True


def _new_file(root: Path, rel: str, *, with_diff: bool) -> ArtifactFileDiff:
    """Why: untracked files are not in ``git diff``, and ``git add -N`` would
    write the index; render them here as git would show a new file.
    What: the file's line count as ``added`` and, when asked, a new-file
    unified diff (binary: no text). Status is set by the caller.
    Test: tests/test_artifact_diff.py::test_untracked_file_renders_as_new."""
    lines, last, head = 0, b"", b""
    with (root / rel).open("rb") as handle:
        while chunk := handle.read(1 << 20):
            if not head:
                head = chunk[: FILE_DIFF_MAX_BYTES + 1]
            lines += chunk.count(b"\n")
            last = chunk[-1:]
    if last not in (b"", b"\n"):
        lines += 1
    if b"\0" in head[:BINARY_SNIFF_BYTES]:
        return ArtifactFileDiff(
            path=rel,
            status="untracked",
            added=0,
            removed=0,
            binary=True,
            truncated=False,
            diff=None,
        )
    diff: str | None = None
    if with_diff:
        body = head.decode("utf-8", "replace").splitlines()
        text = "\n".join(
            [
                f"diff --git a/{rel} b/{rel}",
                "new file mode 100644",
                "--- /dev/null",
                f"+++ b/{rel}",
                *([f"@@ -0,0 +1,{lines} @@"] if lines else []),
                *(f"+{line}" for line in body),
                *([r"\ No newline at end of file"] if last not in (b"", b"\n") else []),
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
        truncated=truncated,
        diff=redact_text(capped, max_bytes=None) if capped else None,
    )


def _split_patch(patch: str, paths: Iterable[str]) -> dict[str, str]:
    """Why/What: one ``git diff`` output -> {path: its chunk}, keyed by the
    ``diff --git a/<p> b/<p>`` header (renames are off, so both sides match).
    Test: two files' patch splits into two chunks keyed by path."""
    headers = {f"diff --git a/{p} b/{p}": p for p in paths}
    chunks: dict[str, str] = {}
    current: str | None = None
    lines: list[str] = []
    for line in [*patch.splitlines(keepends=True), "diff --git \n"]:
        if line.startswith("diff --git "):
            if current is not None:
                chunks[current] = "".join(lines)
            current, lines = headers.get(line.rstrip("\n")), []
        lines.append(line)
    return chunks


async def _tracked_changes(
    repo: _Repo, base: str, paths: list[str], *, with_diff: bool
) -> tuple[dict[str, FileStatus], dict[str, tuple[int, int, bool]], dict[str, str]]:
    _, status_out = await repo.git("diff", *_DIFF_ARGS, "--name-status", "-z", base, "--", *paths)
    tokens = _nul_list(status_out)
    statuses = {
        path: _GIT_STATUS.get(code[:1], "modified")
        for code, path in zip(tokens[::2], tokens[1::2], strict=False)
    }
    if not statuses:
        return {}, {}, {}
    changed = sorted(statuses)
    _, num_out = await repo.git("diff", *_DIFF_ARGS, "--numstat", "-z", base, "--", *changed)
    counts: dict[str, tuple[int, int, bool]] = {}
    for entry in _nul_list(num_out):
        added, removed, path = (entry.split("\t", 2) + ["", ""])[:3]
        binary = added == "-"
        counts[path] = (0 if binary else int(added), 0 if binary else int(removed), binary)
    patches: dict[str, str] = {}
    if with_diff:
        _, patch = await repo.git("diff", *_DIFF_ARGS, base, "--", *changed)
        patches = _split_patch(patch.decode("utf-8", "replace"), changed)
    return statuses, counts, patches


async def _deleted(repo: _Repo, base: str, patterns: list[str]) -> list[str]:
    _, out = await repo.git("diff", *_DIFF_ARGS, "--name-only", "--diff-filter=D", "-z", base, "--")
    return [
        p
        for p in _nul_list(out)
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
    if not await _in_work_tree(root):
        return ArtifactDiff(git=False, notice=NOTICE_NOT_GIT, base=None, files=[])
    async with _private_index(root) as repo:
        return await _collect_in(repo, epic_id, milestone, base, path, with_diff=with_diff)


async def _collect_in(
    repo: _Repo,
    epic_id: str,
    milestone: Milestone,
    base: str | None,
    path: str | None,
    *,
    with_diff: bool,
) -> ArtifactDiff:
    root = repo.root
    head = await _commit(repo, "HEAD^{commit}")
    diff_base, notice = await resolve_base(repo, epic_id, milestone.id, base, head)
    matched = await asyncio.to_thread(matched_files, root, milestone)
    if diff_base is not None:
        matched = sorted(
            {*matched, *await _deleted(repo, diff_base.ref, _safe_patterns(milestone))}
        )
    if path is not None:
        if path not in matched:
            raise UnknownArtifact(path)
        matched = [path]
    if not matched:
        return ArtifactDiff(git=True, notice=notice, base=diff_base, files=[])
    _, cached = await repo.git("ls-files", "-z", "--cached", "--", *matched)
    _, others = await repo.git("ls-files", "-z", "--others", "--exclude-standard", "--", *matched)
    tracked, untracked = set(_nul_list(cached)), set(_nul_list(others))
    statuses: dict[str, FileStatus] = {}
    counts: dict[str, tuple[int, int, bool]] = {}
    patches: dict[str, str] = {}
    if diff_base is not None:
        statuses, counts, patches = await _tracked_changes(
            repo, diff_base.ref, [p for p in matched if p not in untracked], with_diff=with_diff
        )
    files: list[ArtifactFileDiff] = []
    for rel in matched:
        if rel in statuses:
            added, removed, binary = counts.get(rel, (0, 0, False))
            text, truncated = _cap(patches[rel]) if rel in patches and not binary else (None, False)
            files.append(
                ArtifactFileDiff(
                    path=rel,
                    status=statuses[rel],
                    added=added,
                    removed=removed,
                    binary=binary,
                    truncated=truncated,
                    diff=redact_text(text, max_bytes=None) if text else None,
                )
            )
        elif rel in untracked or (diff_base is None and rel in tracked):
            entry = await asyncio.to_thread(_new_file, root, rel, with_diff=with_diff)
            files.append(entry.model_copy(update={"status": _new_status(rel, untracked)}))
        elif rel in tracked:
            files.append(_plain(rel, "unchanged"))
        # Else git-ignored: not an artifact the milestone produced for review.
    return ArtifactDiff(git=True, notice=notice, base=diff_base, files=files)


def _plain(rel: str, status: FileStatus, *, binary: bool = False) -> ArtifactFileDiff:
    return ArtifactFileDiff(
        path=rel, status=status, added=0, removed=0, binary=binary, truncated=False, diff=None
    )


def _new_status(rel: str, untracked: set[str]) -> FileStatus:
    return "untracked" if rel in untracked else "added"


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
        files=[ArtifactFile(**f.model_dump(exclude={"truncated", "diff"})) for f in result.files],
    )


async def milestone_diff(
    root: Path, epic_id: str, milestone: Milestone, base: str | None = None, path: str | None = None
) -> ArtifactDiff:
    """Why: MAE-134/AC1: the unified diff of a milestone's changed artifacts.
    What: ``ArtifactDiff``; ``path`` narrows to one matched file
    (``UnknownArtifact`` otherwise); ``base`` as :func:`resolve_base`.
    Raises ``UnknownRun`` and ``GitTimeout``.
    Test: tests/test_artifact_diff.py."""
    return await _collect(root, epic_id, milestone, base, path, with_diff=True)
