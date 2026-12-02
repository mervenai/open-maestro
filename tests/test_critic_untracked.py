"""The chain artifact critic sees docs the chain left untracked (e2 B1.2 review).

Agents do not stage, so a doc a chain newly created is untracked and
``git diff --stat`` never lists it. ``change_baseline`` and
``detect_artifact_changes_since`` (the chain artifact path) also count
untracked markdown; the source-code gate keeps its git-diff-only view.
Real git repositories, no stubs.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from open_maestro.orchestrator import critic as critic_mod

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


def _write(path: Path, lines: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(f"line {i}\n" for i in range(lines)), encoding="utf-8")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A git repo with one committed file and HEAD set."""
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.email", "t@example.com")
    _git(tmp_path, "config", "user.name", "t")
    _git(tmp_path, "config", "commit.gpgsign", "false")
    _write(tmp_path / "README.md", 3)
    _git(tmp_path, "add", "README.md")
    _git(tmp_path, "commit", "-q", "-m", "init")
    return tmp_path


def test_untracked_new_doc_is_detected(repo: Path) -> None:
    head = critic_mod.snapshot_head(repo)
    baseline = critic_mod.change_baseline(repo)
    assert baseline == {}

    _write(repo / "docs" / "new.md", 80)  # the chain writes it; nobody stages it

    assert critic_mod.detect_artifact_changes_since(repo, head, baseline) == ["docs/new.md"]


def test_a_preexisting_untracked_doc_is_subtracted(repo: Path) -> None:
    _write(repo / "docs" / "draft.md", 80)  # untracked before the chain
    head = critic_mod.snapshot_head(repo)
    baseline = critic_mod.change_baseline(repo)
    assert baseline == {"docs/draft.md": 80}

    _write(repo / "docs" / "new.md", 80)

    assert critic_mod.detect_artifact_changes_since(repo, head, baseline) == ["docs/new.md"]
    # The draft grew by 60 lines during the chain: only that growth counts.
    _write(repo / "docs" / "draft.md", 140)
    assert critic_mod.detect_artifact_changes_since(repo, head, baseline) == [
        "docs/draft.md",
        "docs/new.md",
    ]


def test_ignored_and_non_markdown_untracked_files_do_not_count(repo: Path) -> None:
    (repo / ".gitignore").write_text("docs/scratch/\n", encoding="utf-8")
    head = critic_mod.snapshot_head(repo)
    baseline = critic_mod.change_baseline(repo)

    _write(repo / "docs" / "scratch" / "notes.md", 80)
    _write(repo / "docs" / "data.txt", 80)

    assert critic_mod.detect_artifact_changes_since(repo, head, baseline) == []


def test_the_source_gate_keeps_its_git_diff_view(repo: Path) -> None:
    """Untracked files stay out of the source-code gate (goldens unchanged)."""
    _write(repo / "src" / "new.py", 80)
    _write(repo / "docs" / "new.md", 80)

    assert critic_mod.detect_source_changes(repo, critic_mod.snapshot_head(repo)) == []
    assert critic_mod.detect_artifact_changes(repo, critic_mod.snapshot_head(repo)) == []


def test_a_committed_new_doc_is_still_detected(repo: Path) -> None:
    head = critic_mod.snapshot_head(repo)
    baseline = critic_mod.change_baseline(repo)
    _write(repo / "docs" / "new.md", 80)
    _git(repo, "add", "docs/new.md")
    _git(repo, "commit", "-q", "-m", "doc")

    assert critic_mod.detect_artifact_changes_since(repo, head, baseline) == ["docs/new.md"]


def test_non_git_project_baseline_is_empty_and_never_crashes(tmp_path: Path) -> None:
    project = tmp_path / "plain"
    project.mkdir()
    _write(project / "docs" / "old.md", 80)  # exists before the chain
    critic_mod.reset_mtimes_snapshot(project)
    try:
        assert critic_mod.snapshot_head(project) is None
        critic_mod.snapshot_mtimes(project)
        baseline = critic_mod.change_baseline(project)
        assert baseline == {}
        assert critic_mod._untracked_docs(project) == {}

        _write(project / "docs" / "new.md", 80)

        assert critic_mod.detect_artifact_changes_since(project, None, baseline) == ["docs/new.md"]
    finally:
        critic_mod.reset_mtimes_snapshot(project)
