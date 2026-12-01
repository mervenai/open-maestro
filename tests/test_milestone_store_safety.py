"""A bad plan write can never take the console down (MAE-228, qa-003 D-22).

Round 3: a read-only step rewrote ``.open-maestro/milestones.yaml`` with
blockers missing ``description`` and ``epic_id``; ``MilestoneStore.load``
raised, ``GET /api/milestones`` answered 500 and the console hung.

Now every save validates the plan and writes atomically, keeping a copy of
the last good plan in ``milestones.yaml.bak``; a load that cannot read the
file returns that copy with a ``plan_unreadable`` warning instead of raising.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from open_maestro.milestones.models import Blocker
from open_maestro.milestones.store import (
    InvalidPlanError,
    MilestoneStore,
    PlanUnreadableError,
)

# What the research step wrote in round 3, reduced: blockers with neither
# ``description`` nor ``epic_id``.
_CORRUPT_BLOCKER = {"id": "b1", "title": "API contract unclear", "severity": "high"}


@pytest.fixture
def store(tmp_path: Path) -> MilestoneStore:
    store = MilestoneStore(tmp_path)
    store.load()  # writes the default plan (and its backup)
    return store


def _corrupt(store: MilestoneStore) -> None:
    raw = yaml.safe_load(store.file_path.read_text(encoding="utf-8"))
    raw["epics"][0]["milestones"][2]["blockers"] = [_CORRUPT_BLOCKER]
    store.file_path.write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")


def test_save_writes_a_backup_of_the_good_plan(store: MilestoneStore) -> None:
    assert store.backup_path.name == "milestones.yaml.bak"
    assert store.backup_path.read_bytes() == store.file_path.read_bytes()
    plan = store.load()
    plan.epics[0].milestones[0].progress = 40
    store.save(plan)
    assert store.backup_path.read_bytes() == store.file_path.read_bytes()
    leftovers = [p.name for p in store.open_maestro_dir.iterdir() if p.name.endswith(".tmp")]
    assert leftovers == []


def test_invalid_plan_is_refused_and_the_file_kept(store: MilestoneStore) -> None:
    before = store.file_path.read_bytes()
    plan = store.load()
    # Bypasses validation, as an in-memory edit can.
    plan.epics[0].milestones[2].blockers.append(Blocker.model_construct(id="x"))
    with pytest.raises(InvalidPlanError, match="description"):
        store.save(plan)
    assert store.file_path.read_bytes() == before
    assert store.backup_path.read_bytes() == before


def test_externally_corrupted_plan_loads_the_last_good_one(store: MilestoneStore) -> None:
    good = store.load()
    _corrupt(store)
    fresh = MilestoneStore(store.project_path)
    plan = fresh.load(create_if_missing=False)
    assert plan.model_dump() == good.model_dump()
    (warning,) = fresh.load_warnings
    assert warning.startswith("plan_unreadable: ")
    assert "description" in warning and "epic_id" in warning
    assert fresh.read_failed


def test_yaml_syntax_error_also_falls_back(store: MilestoneStore) -> None:
    good = store.load()
    store.file_path.write_text("epics: [unclosed\n", encoding="utf-8")
    fresh = MilestoneStore(store.project_path)
    assert fresh.load().project_id == good.project_id
    assert fresh.load_warnings and fresh.load_warnings[0].startswith("plan_unreadable: ")


def test_corrupt_plan_without_backup_raises_a_typed_error(store: MilestoneStore) -> None:
    store.backup_path.unlink()
    _corrupt(store)
    with pytest.raises(PlanUnreadableError) as excinfo:
        MilestoneStore(store.project_path).load(create_if_missing=False)
    assert isinstance(excinfo.value, RuntimeError)  # existing handlers still catch it
    assert "description" in excinfo.value.detail


def test_fallback_can_be_refused(store: MilestoneStore) -> None:
    _corrupt(store)
    with pytest.raises(PlanUnreadableError):
        MilestoneStore(store.project_path).load(fallback=False)


def test_restore_puts_the_backup_back_and_keeps_the_bad_file(store: MilestoneStore) -> None:
    good = store.backup_path.read_bytes()
    _corrupt(store)
    bad = store.file_path.read_bytes()
    fresh = MilestoneStore(store.project_path)
    fresh.restore_backup()
    assert store.file_path.read_bytes() == good
    assert fresh.unreadable_path.read_bytes() == bad
    again = MilestoneStore(store.project_path)
    again.load()
    assert again.load_warnings == [] and not again.read_failed


def test_restore_without_backup_raises(store: MilestoneStore) -> None:
    store.backup_path.unlink()
    with pytest.raises(FileNotFoundError):
        MilestoneStore(store.project_path).restore_backup()


def test_save_after_a_fallback_keeps_the_unreadable_file(store: MilestoneStore) -> None:
    _corrupt(store)
    bad = store.file_path.read_bytes()
    fresh = MilestoneStore(store.project_path)
    plan = fresh.load()
    plan.epics[0].milestones[0].progress = 10
    fresh.save(plan)
    assert fresh.unreadable_path.read_bytes() == bad
    assert (
        MilestoneStore(store.project_path).load(fallback=False).epics[0].milestones[0].progress
        == 10
    )


def test_a_plan_saved_before_backups_existed_gets_one_on_load(store: MilestoneStore) -> None:
    store.backup_path.unlink()
    MilestoneStore(store.project_path).load()
    assert store.backup_path.read_bytes() == store.file_path.read_bytes()


def test_a_valid_hand_edit_becomes_the_last_good_plan(store: MilestoneStore) -> None:
    raw = yaml.safe_load(store.file_path.read_text(encoding="utf-8"))
    raw["project_name"] = "Hand edited"
    store.file_path.write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")
    MilestoneStore(store.project_path).load()
    _corrupt(store)
    fresh = MilestoneStore(store.project_path)
    assert fresh.load().project_name == "Hand edited"
