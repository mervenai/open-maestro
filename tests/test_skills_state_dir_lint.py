"""Skills and agent prompts never tell an agent to write ``.open-maestro/`` (MAE-234 review).

qa-003 D-25: design-001's writer subagent edited ``.open-maestro/milestones.yaml``
because the blueprint-contract skill told it to. Agent steps are now denied
writes there; the prompts must not ask for them either. Changes go through
the maestro MCP tools or a ``## Milestone updates`` section the operator applies.
Read-only mentions (the plan's path, "do not edit files under .open-maestro/")
are fine.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[1]
_PROMPT_FILES = sorted(
    [
        *(_REPO / "skills").rglob("*.md"),
        *(_REPO / "agents").glob("*.md"),
        _REPO / "src/open_maestro/milestones/playbooks/software-consulting.yaml",
        _REPO / "docs/playbooks/internal-engineering.yaml",
        _REPO / "src/open_maestro/ui/demo/fixture-project/dot-open-maestro/playbook.yaml",
    ]
)

_STATE = r"\.open-maestro\b"
_VERB = (
    r"\b(write|writes|writing|edit|edits|editing|append|appends|mirror|mirrored"
    r"|overwrite|update|add/update|cp|mv|tee|sed\s+-i)\b"
)
# A write instruction: a verb and the state dir in one clause (either order,
# at most 80 characters apart), or code that opens/redirects into it.
_WRITE_RES = (
    re.compile(rf"{_VERB}.{{0,80}}?{_STATE}", re.IGNORECASE),
    re.compile(rf"{_STATE}.{{0,40}}?\s(?:—|-|:)\s*(?:add|write|append|update)", re.IGNORECASE),
    re.compile(rf"open\(\s*['\"][^'\"]*{_STATE}[^)]*,\s*['\"][wax]", re.IGNORECASE),
    re.compile(rf">>?\s*['\"]?\S*{_STATE}"),
)
# A clause that forbids the write ("Do not edit files under .open-maestro/").
_NEGATION = re.compile(
    r"\b(do not|don't|never|no file|not edit|denied|refused|instead of)\b", re.IGNORECASE
)
# Known exception, reported to the PM as a decision: the awaiting-input
# handshake (bundle-execution kickoff) asks the agent to write
# ``.open-maestro/awaiting-input.yaml``; the MAE-234 deny rules refuse that
# write on Claude runtimes, and the REPL falls back to the questions in the
# turn text. YAML comments are operator instructions, not agent prompts.
_ALLOWED = re.compile(r"awaiting-input\.yaml|^\s*#")


def _paragraphs(path: Path) -> list[tuple[int, str]]:
    """What: ``(first line number, text)`` per paragraph, wrapped lines joined
    (a YAML prompt wraps sentences across lines), allowed lines dropped."""
    out: list[tuple[int, str]] = []
    start, lines = 0, []
    for number, line in enumerate([*path.read_text(encoding="utf-8").splitlines(), ""], 1):
        if line.strip() and not _ALLOWED.search(line):
            start = start or number
            lines.append(line.strip())
        elif lines:
            out.append((start, " ".join(lines)))
            start, lines = 0, []
    return out


def _write_instructions(path: Path) -> list[str]:
    found = []
    for number, text in _paragraphs(path):
        for clause in re.split(r"(?<=[.;])\s+", text):
            if _NEGATION.search(clause):
                continue
            if any(rx.search(clause) for rx in _WRITE_RES):
                found.append(f"{path.relative_to(_REPO)}:{number}: {clause.strip()[:160]}")
    return found


@pytest.mark.parametrize("path", _PROMPT_FILES, ids=lambda p: str(p.relative_to(_REPO)))
def test_prompt_does_not_instruct_writes_to_the_state_dir(path: Path) -> None:
    assert _write_instructions(path) == []


@pytest.mark.parametrize(
    "text",
    [
        "1. **`.open-maestro/milestones.yaml`** — add/update a `blockers:` entry",
        "mirror it into `.open-maestro/milestones.yaml` following the rules",
        'plan = yaml.safe_load(open(".open-maestro/milestones.yaml", "w"))',
        "echo done >> .open-maestro/notes.md",
        "Edit .open-maestro/milestones.yaml by hand.",
        "cp milestones.yaml .open-maestro/milestones.yaml.bak",
    ],
)
def test_lint_catches_write_instructions(tmp_path: Path, text: str) -> None:
    path = _REPO / "skills" / "_lint_probe.md"
    path.write_text(text + "\n", encoding="utf-8")
    try:
        assert _write_instructions(path)
    finally:
        path.unlink()


@pytest.mark.parametrize(
    "text",
    [
        "Do not edit files under `.open-maestro/`.",
        "Read the plan (`.open-maestro/milestones.yaml`) with the Read tool.",
        "`.open-maestro/milestones.yaml` is the single source of truth for the dashboard.",
        "Shell commands that name `.open-maestro/` are denied.",
        "Never edit files under .open-maestro/: use the maestro MCP tools.",
    ],
)
def test_lint_allows_read_only_mentions(text: str) -> None:
    path = _REPO / "skills" / "_lint_probe.md"
    path.write_text(text + "\n", encoding="utf-8")
    try:
        assert _write_instructions(path) == []
    finally:
        path.unlink()
