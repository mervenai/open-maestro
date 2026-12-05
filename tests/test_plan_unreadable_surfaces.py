"""The REPL shows plan warnings and turns an unreadable plan into a message (MAE-228 review).

``MilestoneStore.load`` records ``load_warnings`` (``plan_unreadable`` when it
served the backup, ``plan_restored`` when it brought back a missing plan).
``/milestones`` and ``/status`` print them only when there are any, so the
goldens stay byte-identical; every milestone slash command answers a
``PlanUnreadableError`` with a message instead of a traceback.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from open_maestro.interactive import _handle_milestones_command, _handle_status_command
from open_maestro.milestones.commands import (
    handle_add_epic_command,
    handle_blocker_command,
    handle_complete_command,
    handle_next_command,
    handle_prompts_command,
    handle_track_command,
)
from open_maestro.milestones.store import MilestoneStore


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))  # keep SessionStore out of the real home
    MilestoneStore(tmp_path).load()  # default plan + backup
    return tmp_path


def _corrupt(root: Path, *, keep_backup: bool = True) -> None:
    store = MilestoneStore(root)
    raw = yaml.safe_load(store.file_path.read_text(encoding="utf-8"))
    raw["epics"][0]["milestones"][2]["blockers"] = [{"id": "b1", "title": "no description"}]
    store.file_path.write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")
    if not keep_backup:
        store.backup_path.unlink()


@pytest.mark.parametrize("handler", [_handle_milestones_command, _handle_status_command])
def test_a_good_plan_prints_no_warning(project: Path, handler) -> None:
    assert "Warning" not in handler(project)
    assert "plan_unreadable" not in handler(project)


@pytest.mark.parametrize("handler", [_handle_milestones_command, _handle_status_command])
def test_a_fallback_load_prints_its_warning(project: Path, handler) -> None:
    _corrupt(project)
    out = handler(project)
    assert "Warning: plan_unreadable:" in out
    assert "description" in out


def test_milestones_prints_a_restored_plan_warning(project: Path) -> None:
    MilestoneStore(project).file_path.unlink()
    out = _handle_milestones_command(project)
    assert out.startswith("Warning: plan_restored:")


@pytest.mark.parametrize("handler", [_handle_milestones_command, _handle_status_command])
def test_an_unreadable_plan_without_backup_is_a_message(project: Path, handler) -> None:
    _corrupt(project, keep_backup=False)
    out = handler(project)
    assert "milestone plan cannot be read" in out
    assert "description" in out


_EDITS = [
    (handle_complete_command, ["default/intake-discovery", "--force", "signed off"]),
    (handle_blocker_command, ["intake-discovery", "waiting on legal"]),
    (handle_track_command, ["intake-discovery", "in_progress"]),
    (handle_add_epic_command, ["e2-x", "Feature X"]),
]


@pytest.mark.parametrize("keep_backup", [True, False])
@pytest.mark.parametrize(("handler", "args"), _EDITS, ids=[h.__name__ for h, _ in _EDITS])
def test_edits_answer_an_unreadable_plan_with_a_message(
    project: Path, handler, args: list[str], keep_backup: bool
) -> None:
    _corrupt(project, keep_backup=keep_backup)
    before = MilestoneStore(project).file_path.read_bytes()
    out = handler(project, args)
    assert "milestone plan cannot be read" in out
    assert MilestoneStore(project).file_path.read_bytes() == before


def test_read_commands_answer_an_unreadable_plan_with_a_message(project: Path) -> None:
    _corrupt(project, keep_backup=False)
    assert "milestone plan cannot be read" in handle_next_command(project)
    assert "milestone plan cannot be read" in handle_prompts_command(project, ["intake-discovery"])
