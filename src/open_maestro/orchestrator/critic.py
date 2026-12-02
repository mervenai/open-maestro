"""Code-critic gate: change detection heuristics and verdict parsing.

Why: the code-critic framework (agent + rubric) is only advisory unless the
orchestrator dispatches it. This module holds the pure, testable pieces the
ProjectManager gate uses: which files count as source, how much change is worth
a review pass, and how to read the critic's structured verdict.
What: ``snapshot_head``, ``in_git_repo``, ``snapshot_mtimes``, ``mtime_snapshot``,
``detect_source_changes``, ``should_trigger``, ``detect_artifact_changes``,
``filter_artifact_changes``, ``artifact_gate_enabled``, ``parse_diff_stat``,
``parse_verdict``, ``extract_findings``, ``parse_findings``, ``gate_event``
(the ``chain.critic_gate`` payload every critic path emits, e2 B1.2) and
``normalize_verdict`` (re-exported from ``turns.critic_gates``).
Test: ``should_trigger`` respects the >50-lines / >1-file threshold and the
docs/config-only exclusions; ``filter_artifact_changes`` keeps only >50-line
docs/*.md files; ``parse_verdict`` falls back to None on garbage; outside a
git repo, ``_detect_changes`` diffs against the mtime snapshot (MSTRO-127).
"""

from __future__ import annotations

import difflib
import logging
import os
import re
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from open_maestro.turns.critic_gates import normalize_verdict

logger = logging.getLogger(__name__)

CODE_EXTENSIONS = {
    ".py",
    ".ts",
    ".tsx",
    ".js",
    ".jsx",
    ".go",
    ".rs",
    ".java",
    ".rb",
    ".sh",
    ".php",
    ".cs",
    ".cpp",
    ".c",
    ".h",
}

MIN_CODE_LINES = 50  # >50 changed code lines triggers a review
MIN_CODE_FILES = 2  # ... or changes across >1 code file
MAX_TRIVIAL_LINES = 5  # single-file fixes of <=5 lines never trigger

ARTIFACT_EXTENSIONS = {".md"}  # design docs (data/API contracts) are markdown
ARTIFACT_MIN_LINES = 50  # an artifact must exceed this to be reviewed

# --- Non-git change detection (MSTRO-127) -----------------------------------
# Outside a git repo there is no HEAD to diff against. The pm snapshots the
# tree at turn start (``snapshot_mtimes``) and ``_detect_changes`` falls back
# to diffing gate-relevant files against that baseline. Only files the gates
# can act on (code + markdown) are tracked, and VCS/dependency/build noise —
# plus maestro's own ``.open-maestro`` state, whose ledger writes must never
# count as project changes — is excluded from the scan.
_SCAN_EXCLUDES = {
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    ".open-maestro",
    "dist",
    "build",
    ".next",
    ".idea",
}
_SNAPSHOT_SUFFIXES = CODE_EXTENSIONS | ARTIFACT_EXTENSIONS
_MAX_SNAPSHOT_BYTES = 2 * 1024 * 1024

# project_path -> {relpath: (mtime, size, head_text_or_None)}
_MTIME_SNAPSHOTS: dict[str, dict[str, tuple[float, int, str | None]]] = {}

_DIFF_STAT_RE = re.compile(r"^\s*(?P<path>.+?)\s*\|\s*(?P<lines>\d+)")
_VERDICT_RE = re.compile(r"##\s*Verdict:\s*(?P<verdict>APPROVE|WARN|BLOCK)", re.IGNORECASE)
# CB-2 / MAE-204 (qa-003 round 3 D-4): a critic step that writes a bare
# "VERDICT: BLOCK" line (no "## Verdict:" heading), possibly bold or quoted.
# Line-anchored, so prose such as "the verdict is BLOCK if..." never matches.
# A list marker ("- ", "1. ") and a "Final"/"Overall" qualifier may precede it
# ("- **Verdict:** BLOCK", "Final verdict: BLOCK"). A line naming more than one
# verdict word is a template echo ("Verdict: APPROVE | WARN | BLOCK"), never a
# verdict (``_VERDICT_WORD_RE`` counts them).
_BARE_VERDICT_RE = re.compile(
    r"^[ \t>]*(?:(?:[-*+]|\d+[.)])[ \t]+)?[ \t>*_#]*(?:(?:final|overall)[ \t]+)?"
    r"verdict[ \t*_]*[:\-–—][ \t*_]*(?P<verdict>APPROVE|PASS|WARN|BLOCK)\b.*$",
    re.IGNORECASE | re.MULTILINE,
)
_VERDICT_WORD_RE = re.compile(r"\b(?:APPROVE|PASS|WARN|BLOCK)\b", re.IGNORECASE)
_FINDINGS_HEADING_RE = re.compile(r"^(?P<level>#+)\s*Findings\b", re.IGNORECASE)
_HEADING_RE = re.compile(r"^(?P<level>#{1,6})(?:\s|$)")
_TABLE_SEPARATOR_RE = re.compile(r"^:?-+:?$")
_LIST_MARKER_RE = re.compile(r"^(?:[-*+]|\d+[.)])\s+")
# A path cannot start right after ":" or "/" (so "http://host:8080" is no loc)
# and is bounded, as is the text searched (``_FINDING_SEARCH_CHARS``), so one
# huge findings line stays linear.
_LOC_WITH_LINE_RE = re.compile(r"(?<![:/\w])(?P<loc>[\w./\\-]{1,256}\.\w{1,16}:\d+(?:-\d+)?)")
_LOC_CELL_RE = re.compile(r"^`?(?P<loc>[\w./\\-]{1,256}\.\w{1,16}(?::\d+(?:-\d+)?)?)`?$")
_LOC_BACKTICK_RE = re.compile(r"`(?P<loc>[\w./\\-]{1,256}\.\w{1,16})`")
_LINE_SUFFIX_RE = re.compile(r":\d+(?:-\d+)?$")
_FINDING_SEARCH_CHARS = 2000
_RULE_RE = re.compile(r"^([-*_])(?:[ \t]*\1){2,}$")  # a markdown horizontal rule
_NO_FINDINGS_RE = re.compile(r"^(?:none|n/a|no (?:issues|findings)\b.*)\.?$", re.IGNORECASE)
_FILE_HEADERS = {"file", "path", "location", "loc", "where"}
_LINE_HEADERS = {"line", "lines"}


def parse_diff_stat(stat: str) -> list[tuple[str, int]]:
    """Parse ``git diff --stat`` output into [(path, changed-lines)]."""
    files: list[tuple[str, int]] = []
    for line in stat.splitlines():
        match = _DIFF_STAT_RE.match(line)
        if not match:
            continue
        path = match.group("path").strip()
        if path.startswith("...") or path == "file":
            continue  # summary lines like " 3 files changed, ..."
        if " => " in path:  # renames: "old => new" — keep the new path
            path = path.split(" => ")[-1].strip()
        files.append((path, int(match.group("lines"))))
    return files


def should_trigger(changes: list[tuple[str, int]]) -> bool:
    """Decide whether a set of (path, lines) changes merits a critic pass.

    Mirrors the code-production-process skill: docs/config-only changes are
    excluded, tiny single-file fixes are excluded, and anything over 50 code
    lines or touching more than one code file is reviewed.
    """
    code = [(p, n) for p, n in changes if Path(p).suffix.lower() in CODE_EXTENSIONS]
    if not code:
        return False
    if len(code) == 1 and code[0][1] <= MAX_TRIVIAL_LINES:
        return False
    total_lines = sum(n for _, n in code)
    return total_lines > MIN_CODE_LINES or len(code) >= MIN_CODE_FILES


def snapshot_head(project_path: Path) -> str | None:
    """Return the current HEAD sha, or None outside a git repo / on failure."""
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=project_path,
            capture_output=True,
            text=True,
            timeout=10,
        )
        return out.stdout.strip() if out.returncode == 0 else None
    except Exception as exc:
        logger.debug("critic gate: snapshot_head failed: %s", exc)
        return None


def in_git_repo(project_path: Path) -> bool:
    """True when *project_path* lives inside a git work tree (MSTRO-127).

    Gates that need a "before" anchor use this to pick git diff vs. the
    mtime-snapshot fallback. Never raises — missing git binary counts as
    "not a repo" and lands on the fallback.
    """
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--is-inside-work-tree"],
            cwd=project_path,
            capture_output=True,
            text=True,
            timeout=10,
        )
        return out.returncode == 0 and out.stdout.strip() == "true"
    except Exception as exc:
        logger.debug("critic gate: in_git_repo failed: %s", exc)
        return False


def _read_gate_file(path: Path) -> str | None:
    """Best-effort read for snapshot/diff purposes; None when unreadable."""
    try:
        if path.stat().st_size > _MAX_SNAPSHOT_BYTES:
            return None  # too big to diff — reported by size when it changes
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _scan_project(
    root: Path, prev: dict[str, tuple[float, int, str | None]] | None = None
) -> dict[str, tuple[float, int, str | None]]:
    """Snapshot every gate-relevant file under *root* as {rel: (mtime, size, text)}.

    *prev* is the previous snapshot: entries whose mtime and size are
    unchanged keep their cached text, so steady-state rescans stat but
    never re-read files.
    """
    files: dict[str, tuple[float, int, str | None]] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in _SCAN_EXCLUDES)
        for name in sorted(filenames):
            p = Path(dirpath) / name
            if p.suffix.lower() not in _SNAPSHOT_SUFFIXES:
                continue
            try:
                st = p.stat()
            except OSError:
                continue
            rel = str(p.relative_to(root))
            old = prev.get(rel) if prev else None
            if old is not None and old[0] == st.st_mtime and old[1] == st.st_size:
                files[rel] = old
            else:
                files[rel] = (st.st_mtime, st.st_size, _read_gate_file(p))
    return files


def snapshot_mtimes(project_path: Path) -> None:
    """Capture the non-git change-detection baseline (MSTRO-127).

    Cheap no-op inside a git repo, where git remains the source of truth.
    Outside one, records (mtime, size, head text) for every gate-relevant
    file so ``_detect_changes`` can diff the turn against this baseline
    instead of git. The pm calls this at turn start, in the slot where a
    git repo would snapshot HEAD.
    """
    root = Path(project_path)
    if in_git_repo(root):
        return
    key = str(root)
    _MTIME_SNAPSHOTS[key] = _scan_project(root, prev=_MTIME_SNAPSHOTS.get(key))


def mtime_snapshot(
    project_path: Path,
) -> dict[str, tuple[float, int, str | None]] | None:
    """The baseline recorded by ``snapshot_mtimes``, or None (not taken yet)."""
    return _MTIME_SNAPSHOTS.get(str(Path(project_path)))


def reset_mtimes_snapshot(project_path: Path) -> None:
    """Drop the baseline for *project_path* (tests)."""
    _MTIME_SNAPSHOTS.pop(str(Path(project_path)), None)


def _count_added_lines(old: str, new: str) -> int:
    """Added-line count between two texts (the non-git ``--stat`` proxy)."""
    diff = difflib.unified_diff(old.splitlines(), new.splitlines(), lineterm="")
    return sum(1 for line in diff if line.startswith("+") and not line.startswith("+++"))


def _detect_changes_nogit(project_path: Path) -> list[tuple[str, int]]:
    """MSTRO-127: mtime-based change detection outside git repos.

    Diffs gate-relevant files against the snapshot taken by
    ``snapshot_mtimes`` at turn start. A file absent from the snapshot is
    new (full line count); a file with changed mtime/size is diffed for
    added lines. The first call seeds the snapshot and reports no changes,
    so a project's first turn never reviews pre-existing files. Never
    raises — the gate must never crash a turn.
    """
    root = Path(project_path)
    snap = _MTIME_SNAPSHOTS.get(str(root))
    if snap is None:
        snapshot_mtimes(root)
        return []
    changes: dict[str, int] = {}
    for rel, (mtime, size, new_text) in _scan_project(root, prev=snap).items():
        old = snap.get(rel)
        if old is None:
            if new_text is not None:
                changes[rel] = len(new_text.splitlines())
            continue
        if old[0] == mtime and old[1] == size:
            continue
        if new_text is None:
            continue
        if old[2] is not None:
            n = _count_added_lines(old[2], new_text)
        else:  # file too big to snapshot: report its current size
            n = len(new_text.splitlines())
        if n > 0:
            changes[rel] = n
    return sorted(changes.items())


def _untracked_docs(project_path: Path) -> dict[str, int]:
    """Why: agents do not stage, so a doc a chain newly created stays untracked
    and ``git diff --stat`` never lists it; the chain artifact critic would not
    review it (e2 B1.2 review, HIGH).
    What: {path: line count} of untracked, non-ignored markdown files
    (``git ls-files --others --exclude-standard``), paths relative to
    *project_path*. {} on any failure (not a repo, no git).
    Test: tests/test_critic_untracked.py::test_untracked_new_doc_is_detected.
    """
    try:
        out = subprocess.run(
            ["git", "ls-files", "--others", "--exclude-standard", "-z"],
            cwd=project_path,
            capture_output=True,
            text=True,
            timeout=30,
        )
    except Exception as exc:
        logger.debug("critic gate: untracked docs failed: %s", exc)
        return {}
    if out.returncode != 0:
        return {}
    docs: dict[str, int] = {}
    for rel in filter(None, out.stdout.split("\0")):
        if Path(rel).suffix.lower() not in ARTIFACT_EXTENSIONS:
            continue
        text = _read_gate_file(Path(project_path) / rel)
        if text is not None:
            docs[rel] = len(text.splitlines())
    return docs


def _detect_changes(
    project_path: Path, before_ref: str | None, *, untracked_docs: bool = False
) -> list[tuple[str, int]]:
    """Return [(path, changed-lines)] for ALL files changed this turn.

    Shared plumbing behind ``detect_source_changes`` and
    ``detect_artifact_changes``; callers apply their own filters.
    ``before_ref`` is the HEAD captured before the turn; committed changes are
    measured against it, and uncommitted (staged + unstaged) changes are
    measured against the resulting HEAD. Outside a git repo (MSTRO-127) the
    mtime snapshot taken at turn start is the "before" anchor instead.
    With ``untracked_docs`` (the chain artifact path only; the source-code
    gate keeps its git-diff-only view) untracked markdown files count too,
    each for its full line count. Outside git the mtime scan already sees them.
    Returns [] when detection fails — the gate must never crash a turn.
    """
    if not in_git_repo(project_path):
        return _detect_changes_nogit(project_path)

    commands: list[list[str]] = []
    if before_ref:
        commands.append(["git", "diff", "--stat", f"{before_ref}..HEAD"])
    commands.append(["git", "diff", "--stat", "HEAD"])

    changes: dict[str, int] = {}
    try:
        for command in commands:
            out = subprocess.run(
                command,
                cwd=project_path,
                capture_output=True,
                text=True,
                timeout=30,
            )
            if out.returncode != 0:
                continue
            for path, lines in parse_diff_stat(out.stdout):
                changes[path] = changes.get(path, 0) + lines
    except Exception as exc:
        logger.debug("critic gate: detect changes failed: %s", exc)
        return []

    if untracked_docs:
        for path, lines in _untracked_docs(project_path).items():
            changes.setdefault(path, lines)
    return list(changes.items())


def detect_source_changes(project_path: Path, before_ref: str | None) -> list[tuple[str, int]]:
    """Return [(path, changed-lines)] for code files changed this turn.

    ``before_ref`` is the HEAD captured before the turn; committed changes are
    measured against it, and uncommitted (staged + unstaged) changes are
    measured against the resulting HEAD. Outside a git repo, changes are
    measured against the mtime snapshot (MSTRO-127). Returns [] when
    detection fails — the gate must never crash a turn.
    """
    return [
        (p, n)
        for p, n in _detect_changes(project_path, before_ref)
        if Path(p).suffix.lower() in CODE_EXTENSIONS
    ]


def artifact_gate_enabled() -> bool:
    """Whether the artifact-critic gate may run (default on).

    Mirrors the ``MAESTRO_CRITIC_GATE`` kill-switch pattern: set
    ``MAESTRO_ARTIFACT_CRITIC=off`` (also "0", "false", "no") to disable the
    artifact review pass. The artifact gate only ever runs when the main
    ``critic_gate`` is on; this knob suppresses it independently.
    """
    flag = os.environ.get("MAESTRO_ARTIFACT_CRITIC", "").strip().lower()
    return flag not in {"off", "0", "false", "no"}


def _artifact_min_lines() -> int:
    """Effective artifact size threshold, honoring ``MAESTRO_ARTIFACT_MIN_LINES``."""
    raw = os.environ.get("MAESTRO_ARTIFACT_MIN_LINES", "").strip()
    if raw:
        try:
            return int(raw)
        except ValueError:
            logger.debug("critic gate: bad MAESTRO_ARTIFACT_MIN_LINES=%r", raw)
    return ARTIFACT_MIN_LINES


def filter_artifact_changes(changes: list[tuple[str, int]]) -> list[str]:
    """Keep design-artifact files from a (path, lines) change list.

    An artifact is a markdown file under ``docs/`` (any depth) whose change
    exceeds ``_artifact_min_lines()`` changed lines (default 50, overridable
    via ``MAESTRO_ARTIFACT_MIN_LINES``). Everything else — code, short doc
    tweaks, markdown outside ``docs/`` — is not a design artifact.
    """
    min_lines = _artifact_min_lines()
    artifacts: list[str] = []
    for path, lines in changes:
        p = Path(path)
        if p.suffix.lower() not in ARTIFACT_EXTENSIONS:
            continue
        if "docs" not in p.parts[:-1]:  # must live under docs/ at some depth
            continue
        if lines > min_lines:
            artifacts.append(path)
    return artifacts


def detect_artifact_changes(project_path: Path, before_ref: str | None) -> list[str]:
    """Return design-artifact files (docs/*.md) changed this turn.

    Runs the same change detection as ``detect_source_changes`` (unfiltered)
    and keeps markdown files under ``docs/`` whose change exceeds the artifact
    threshold. Outside a git repo the mtime snapshot is the baseline
    (MSTRO-127). Returns [] when detection fails — the gate must never crash
    a turn.
    """
    return filter_artifact_changes(_detect_changes(project_path, before_ref))


def change_baseline(project_path: Path) -> dict[str, int]:
    """Why: in a git repo ``_detect_changes`` also counts every uncommitted
    change, so changes made before a turn (or Maestro's own earlier review
    files) would look like this turn's work (e2 B1.2 review).
    What: {path: changed lines} uncommitted right now, untracked docs
    included at their line count (outside git: against the mtime snapshot,
    so normally empty just after ``snapshot_mtimes``).
    Test: tests/test_pm_critic_events.py::test_artifact_changes_since_subtracts_the_baseline;
    tests/test_critic_untracked.py (real git repo; non-git -> {}).
    """
    return dict(_detect_changes(project_path, None, untracked_docs=True))


def detect_artifact_changes_since(
    project_path: Path, before_ref: str | None, baseline: dict[str, int]
) -> list[str]:
    """Why: DN-e2-16's chain artifact critic must review only the docs the
    chain wrote, as the per-step code critic reviews only its step's delta.
    What: design artifacts (``filter_artifact_changes``) among the changes
    since ``before_ref`` (untracked docs included) minus ``baseline``
    (``change_baseline`` taken with it); a path counts only for the lines it
    grew by, so an untracked doc that existed before the chain is subtracted.
    Never raises.
    Test: a doc 80 lines dirty before and 80 after is not reported; 20 -> 90 is.
    """
    current = _detect_changes(project_path, before_ref, untracked_docs=True)
    delta = [
        (path, lines - baseline.get(path, 0))
        for path, lines in current
        if lines - baseline.get(path, 0) > 0
    ]
    return filter_artifact_changes(delta)


def parse_verdict(text: str) -> str | None:
    """Why: the record and the gate event need the critic's verdict; a critic
    step that wrote a bare ``VERDICT: BLOCK`` line lost it (MAE-204, CB-2).
    What: the ``## Verdict: APPROVE|WARN|BLOCK`` heading's word; failing that,
    the first line that starts with ``Verdict:`` (bold, quoted, after a list
    marker, or as ``Final verdict:``) followed by APPROVE/PASS/WARN/BLOCK and
    naming no other verdict word (a template echo is skipped). Upper-case, as
    written (``APPROVE`` stays ``APPROVE`` for the terminal); None when absent.
    Test: parse_verdict("VERDICT: BLOCK") == "BLOCK"; ("the verdict is BLOCK") is None;
    ("Verdict: APPROVE | WARN | BLOCK") is None.
    """
    match = _VERDICT_RE.search(text)
    if match:
        return match.group("verdict").upper()
    for bare in _BARE_VERDICT_RE.finditer(text):
        if len(_VERDICT_WORD_RE.findall(bare.group(0))) == 1:
            return bare.group("verdict").upper()
    return None


def extract_findings(text: str, max_lines: int = 6) -> list[str]:
    """Pull the first rows of the critic's Findings table for the summary."""
    lines = text.splitlines()
    for idx, line in enumerate(lines):
        if line.strip().startswith("## Findings"):
            findings: list[str] = []
            for row in lines[idx + 1 :]:
                stripped = row.strip()
                if not stripped:
                    if findings:
                        break
                    continue
                if stripped.startswith("##"):
                    break
                findings.append(stripped)
                if len(findings) >= max_lines:
                    break
            return findings
    return []


def _findings_section(text: str) -> list[str]:
    """Why: a critic may group findings under ``### P0``/``### P1`` sub-headings
    (the artifact brief asks for P0/P1/P2); stopping at any heading lost them all
    (e2 B1.2 review).
    What: non-blank stripped lines under the first ``Findings`` heading, up to
    the next heading of the same or a higher level; deeper sub-headings are
    skipped, their content kept.
    Test: tests/test_critic_findings.py::test_findings_under_severity_subheadings.
    """
    lines = text.splitlines()
    for idx, line in enumerate(lines):
        match = _FINDINGS_HEADING_RE.match(line.strip())
        if match:
            level = len(match.group("level"))
            section: list[str] = []
            for row in lines[idx + 1 :]:
                stripped = row.strip()
                heading = _HEADING_RE.match(stripped)
                if heading:
                    if len(heading.group("level")) <= level:
                        break
                    continue
                if stripped:
                    section.append(stripped)
            return section
    return []


def _cells(row: str) -> list[str]:
    return [c.strip() for c in row.strip().strip("|").split("|")]


def _is_separator(row: str) -> bool:
    """A markdown table separator row by shape (``---|:--:``), leading pipe or
    not; a bare ``---`` (no ``|``) is a horizontal rule, not a separator."""
    if "|" not in row:
        return False
    cells = [c.replace(" ", "") for c in _cells(row)]
    return bool(cells) and all(_TABLE_SEPARATOR_RE.match(c) for c in cells)


def _finding(loc: str | None, text: str) -> dict[str, str]:
    return {"loc": loc, "text": text} if loc else {"text": text}


def _row_finding(cells: list[str], header: list[str] | None) -> dict[str, str] | None:
    """One table row as ``{loc?, text}``: the file/line columns (by header name,
    else the first path-like cell) become ``loc``; the other cells, ``text``."""
    names = [h.lower() for h in header] if header and len(header) == len(cells) else []
    file_idx = next((i for i, n in enumerate(names) if n in _FILE_HEADERS), None)
    line_idx = next((i for i, n in enumerate(names) if n in _LINE_HEADERS), None)
    if file_idx is None:
        file_idx = next((i for i, c in enumerate(cells) if _LOC_CELL_RE.match(c)), None)
    loc_idx = {i for i in (file_idx, line_idx) if i is not None}
    loc = None
    if file_idx is not None and cells[file_idx]:
        loc = cells[file_idx].strip("`")
        if line_idx is not None and cells[line_idx] and not _LINE_SUFFIX_RE.search(loc):
            loc = f"{loc}:{cells[line_idx]}"
    text = " — ".join(c for i, c in enumerate(cells) if i not in loc_idx and c)
    if not text:
        return None
    return _finding(loc, text)


def _line_finding(line: str) -> dict[str, str] | None:
    """One list item or plain line as ``{loc?, text}``; ``loc`` is the first
    ``path:line`` in it, else the first back-quoted path."""
    if _RULE_RE.match(line):
        return None
    text = _LIST_MARKER_RE.sub("", line).strip()
    if not text or _NO_FINDINGS_RE.match(text):
        return None
    head = text[:_FINDING_SEARCH_CHARS]
    match = _LOC_WITH_LINE_RE.search(head) or _LOC_BACKTICK_RE.search(head)
    return _finding(match.group("loc") if match else None, text)


def parse_findings(text: str) -> list[dict[str, str]]:
    """Why: the gate event and the run record list every finding with its
    location (MAE-132/AC1, DN-e2-5); ``extract_findings`` keeps only 6 lines,
    a markdown table's header and separator included, for the REPL summary.
    What: every finding under the ``## Findings`` heading (up to the next
    heading), uncapped, as ``{"loc"?: str, "text": str}``: table rows (header
    and separator rows skipped), list items and plain lines. A table is found
    by its separator row's shape, so tables without leading pipes parse too:
    the line before a separator is the header, and ``|`` lines after it are
    rows until a line without ``|``. "None"/"No issues found" lines are not
    findings.
    Test: a 9-row table yields 9 findings and no header or separator row;
    tests/test_critic_findings.py::test_table_without_leading_pipes.
    """
    section = _findings_section(text)
    findings: list[dict[str, str]] = []
    header: list[str] | None = None
    in_table = False
    for idx, line in enumerate(section):
        if _is_separator(line):
            in_table = True
            continue
        nxt = section[idx + 1] if idx + 1 < len(section) else ""
        if "|" in line and _is_separator(nxt):
            header = _cells(line)
            continue
        in_table = in_table and "|" in line
        if in_table or line.startswith("|"):
            found = _row_finding(_cells(line), header)
        else:
            found = _line_finding(line)
        if found is not None:
            findings.append(found)
    return findings


def gate_event(
    *,
    verdict: str,
    scope: str,
    step_agent: str | None,
    files: list[str],
    review_text: str,
    critic: str = "code-critic",
    mode: str = "advisory",
    step: int | None = None,
    total: int | None = None,
    review_path: str | None = None,
) -> dict[str, Any]:
    """Why: one ``chain.critic_gate`` payload for all four critic paths (DN-e2-5),
    the shape the demo script emits; the run record keeps it as a gate.
    What: ``{verdict, critic, scope, mode, step?, total?, step_agent, files,
    findings, review_path?}`` with the verdict normalised (``APPROVE`` ->
    ``PASS``; unknown -> ``WARN``, as the chain defaults) and ``findings`` from
    ``parse_findings(review_text)``; ``step``/``total``/``review_path`` only when set.
    Test: tests/test_critic_findings.py::test_gate_event_payload.
    """
    payload: dict[str, Any] = {
        "verdict": normalize_verdict(verdict) or "WARN",
        "critic": critic,
        "scope": scope,
        "mode": mode,
    }
    if step is not None:
        payload["step"] = step
    if total is not None:
        payload["total"] = total
    payload["step_agent"] = step_agent
    payload["files"] = list(files)
    payload["findings"] = parse_findings(review_text)
    if review_path is not None:
        payload["review_path"] = review_path
    return payload


def write_artifact_review(
    project_path: Path,
    *,
    artifacts: list[str],
    verdict: str,
    review_text: str,
    original_prompt: str,
    agent_id: str,
    now: datetime | None = None,
) -> Path | None:
    """Persist an artifact-critic pass to ``docs/reviews/``.

    Why: the artifact-critic gate previously appended its findings only to
    the turn text, so the durable record was a one-word verdict in session
    metadata — noise on screen, nothing on disk. Writing the full review per
    pass makes the gate's output inspectable, diffable, and shareable.
    What: one timestamped Markdown file per pass:
    ``docs/reviews/artifact-critic-<YYYYMMDD-HHMMSS>.md`` with a metadata
    header (verdict, agent, artifacts, trigger excerpt) and the critic's
    complete output.
    Returns the written path, or None when the write fails — the gate must
    never crash a turn over its own audit trail.
    """
    stamp = (now or datetime.now(UTC)).strftime("%Y%m%d-%H%M%S")
    header = "\n".join(
        [
            f"# Artifact critic review — {stamp}",
            "",
            f"- Verdict: **{verdict}**",
            f"- Agent: {agent_id}",
            "- Artifacts reviewed:",
            *[f"  - {a}" for a in artifacts],
            "- Trigger request (excerpt):",
            "```",
            original_prompt[:800],
            "```",
            "",
            "---",
            "",
        ]
    )
    try:
        reviews_dir = Path(project_path) / "docs" / "reviews"
        reviews_dir.mkdir(parents=True, exist_ok=True)
        path = reviews_dir / f"artifact-critic-{stamp}.md"
        path.write_text(header + review_text.strip() + "\n", encoding="utf-8")
        return path
    except OSError as exc:
        logger.warning("artifact critic: failed to write review file: %s", exc)
        return None
