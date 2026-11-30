"""MAE-168 (scan S-05): ``.open-maestro/`` ignores itself in client repos."""

from __future__ import annotations

import asyncio
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from open_maestro import cli
from open_maestro.milestones import MilestoneStore
from open_maestro.project_state import GITIGNORE_CONTENT, ensure_state_gitignore
from open_maestro.ui.init import initialize_project

needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")


def _git(project: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", *args], cwd=project, capture_output=True, text=True, check=True, timeout=30
    )
    return done.stdout


def _project(tmp_path: Path) -> Path:
    project = tmp_path / "client"
    project.mkdir()
    return project


def test_content_is_self_ignoring() -> None:
    assert GITIGNORE_CONTENT == "*\n!.gitignore\n"


def test_creates_directory_and_file_once(tmp_path: Path) -> None:
    state = tmp_path / ".open-maestro"
    assert ensure_state_gitignore(state) is True
    assert (state / ".gitignore").read_text() == GITIGNORE_CONTENT
    assert ensure_state_gitignore(state) is False
    assert [p.name for p in state.iterdir()] == [".gitignore"]  # no temp file left


def test_user_modified_file_is_never_overwritten(tmp_path: Path) -> None:
    state = tmp_path / ".open-maestro"
    state.mkdir()
    custom = "*\n!.gitignore\n!milestones.yaml\n"
    (state / ".gitignore").write_text(custom)
    assert ensure_state_gitignore(state) is False
    assert (state / ".gitignore").read_text() == custom


def test_failure_never_raises(tmp_path: Path) -> None:
    blocker = tmp_path / "file"
    blocker.write_text("x")
    assert ensure_state_gitignore(blocker / ".open-maestro") is False


def test_default_plan_creation_writes_it(tmp_path: Path) -> None:
    project = _project(tmp_path)
    MilestoneStore(project).load()
    assert (project / ".open-maestro" / ".gitignore").read_text() == GITIGNORE_CONTENT


def test_read_only_load_creates_nothing(tmp_path: Path) -> None:
    project = _project(tmp_path)
    with pytest.raises(FileNotFoundError):
        MilestoneStore(project).load(create_if_missing=False)
    assert list(project.iterdir()) == []


def test_initialize_project_writes_it(tmp_path: Path) -> None:
    project = _project(tmp_path)
    initialize_project(project)
    assert (project / ".open-maestro" / ".gitignore").read_text() == GITIGNORE_CONTENT


def test_already_initialised_project_is_not_touched_by_initialize(tmp_path: Path) -> None:
    project = _project(tmp_path)
    MilestoneStore(project).load()
    (project / ".open-maestro" / ".gitignore").unlink()
    assert initialize_project(project).already_initialized is True
    assert not (project / ".open-maestro" / ".gitignore").exists()


def test_discover_milestones_adds_it_to_an_older_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _project(tmp_path)
    MilestoneStore(project).load()
    (project / ".open-maestro" / ".gitignore").unlink()
    monkeypatch.chdir(project)
    monkeypatch.setattr(sys, "argv", ["maestro", "--discover-milestones"])
    assert asyncio.run(cli.main_async()) == 0
    assert (project / ".open-maestro" / ".gitignore").read_text() == GITIGNORE_CONTENT


@needs_git
def test_git_status_shows_only_the_ignore_file(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _git(project, "init", "-q")
    initialize_project(project)
    (project / ".open-maestro" / "runs").mkdir()
    (project / ".open-maestro" / "runs" / "r1.yaml").write_text("status: completed\n")
    (project / "README.md").write_text("hi\n")
    status = _git(project, "status", "--short", "--untracked-files=all").splitlines()
    assert sorted(status) == ["?? .open-maestro/.gitignore", "?? README.md"]
    assert not (project / ".gitignore").exists()  # the client's root file is untouched


@needs_git
def test_operator_can_opt_in_to_committing_the_plan(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _git(project, "init", "-q")
    initialize_project(project)
    with (project / ".open-maestro" / ".gitignore").open("a") as handle:
        handle.write("!milestones.yaml\n")
    status = _git(project, "status", "--short", "--untracked-files=all").splitlines()
    assert sorted(status) == [
        "?? .open-maestro/.gitignore",
        "?? .open-maestro/milestones.yaml",
    ]
