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
    assert fresh.unreadable_copy is not None
    assert fresh.unreadable_copy.name.startswith("milestones.yaml.unreadable-")
    assert fresh.unreadable_copy.read_bytes() == bad
    again = MilestoneStore(store.project_path)
    again.load()
    assert again.load_warnings == [] and not again.read_failed


def test_restore_without_backup_raises(store: MilestoneStore) -> None:
    store.backup_path.unlink()
    with pytest.raises(FileNotFoundError):
        MilestoneStore(store.project_path).restore_backup()


def test_save_after_a_fallback_is_refused(store: MilestoneStore) -> None:
    """Code review I5: an automatic load-then-save must not silently replace
    the unreadable file with an edit of the backup."""
    _corrupt(store)
    bad = store.file_path.read_bytes()
    fresh = MilestoneStore(store.project_path)
    plan = fresh.load()
    plan.epics[0].milestones[0].progress = 10
    with pytest.raises(PlanUnreadableError, match="restore"):
        fresh.save(plan)
    assert store.file_path.read_bytes() == bad


def test_after_turn_milestone_advance_leaves_an_unreadable_plan_alone(
    store: MilestoneStore,
) -> None:
    """The D-22 path: a playbook turn's step corrupted the plan; the after-turn
    advance (TurnService) must not restore it behind the operator's back."""
    from open_maestro.milestones.commands import advance_milestone_on_prompt

    _corrupt(store)
    bad = store.file_path.read_bytes()
    with pytest.raises(PlanUnreadableError):
        advance_milestone_on_prompt(store.project_path, "default", "intake-discovery")
    assert store.file_path.read_bytes() == bad
    assert MilestoneStore(store.project_path).load().epics  # still served from the backup


def test_a_plan_saved_before_backups_existed_gets_one_on_load(store: MilestoneStore) -> None:
    store.backup_path.unlink()
    MilestoneStore(store.project_path).load()
    assert store.backup_path.read_bytes() == store.file_path.read_bytes()


def test_a_load_never_replaces_an_existing_backup(store: MilestoneStore) -> None:
    """A valid but wrong plan written by an agent must not become the only
    recovery copy just because something read it (code review M1)."""
    good_backup = store.backup_path.read_bytes()
    raw = yaml.safe_load(store.file_path.read_text(encoding="utf-8"))
    raw["project_name"] = "Rewritten by an agent"
    store.file_path.write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")
    assert MilestoneStore(store.project_path).load().project_name == "Rewritten by an agent"
    assert store.backup_path.read_bytes() == good_backup


def test_every_incident_keeps_its_own_unreadable_copy(store: MilestoneStore) -> None:
    copies = []
    for _ in range(2):
        _corrupt(store)
        fresh = MilestoneStore(store.project_path)
        fresh.restore_backup()
        copies.append(fresh.unreadable_copy)
    assert copies[0] != copies[1]
    assert all(c is not None and c.exists() for c in copies)


def test_empty_plan_file_says_so(store: MilestoneStore) -> None:
    store.backup_path.unlink()
    store.file_path.write_text("", encoding="utf-8")
    with pytest.raises(PlanUnreadableError, match="the file is empty"):
        MilestoneStore(store.project_path).load()


def test_save_keeps_the_file_mode(store: MilestoneStore) -> None:
    store.file_path.chmod(0o600)
    store.save(store.load())
    assert store.file_path.stat().st_mode & 0o777 == 0o600


def test_concurrent_saves_do_not_collide(store: MilestoneStore) -> None:
    """Code review I4: the console saves and reads from several threads."""
    from concurrent.futures import ThreadPoolExecutor

    def save(progress: int) -> None:
        s = MilestoneStore(store.project_path)
        plan = s.load()
        plan.epics[0].milestones[0].progress = progress
        s.save(plan)

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(save, range(1, 41)))
    plan = MilestoneStore(store.project_path).load(fallback=False)
    assert 1 <= plan.epics[0].milestones[0].progress <= 40
    assert not [p for p in store.open_maestro_dir.iterdir() if p.name.endswith(".tmp")]


def test_edit_sessions_refuse_an_unreadable_plan(store: MilestoneStore) -> None:
    """Code review I5: open_session (board, REPL, MCP edits) does not fall back;
    a read-only caller may ask for the last good plan."""
    from open_maestro.milestones import mutations

    _corrupt(store)
    with pytest.raises(PlanUnreadableError):
        mutations.open_session(store.project_path)
    session = mutations.open_session(store.project_path, fallback=True)
    assert session.store.read_failed


def test_a_missing_plan_is_restored_from_its_backup(store: MilestoneStore) -> None:
    """Review item 4: a deleted plan comes back from ``.bak`` instead of the
    default template being written over the last good plan."""
    plan = store.load()
    plan.epics[0].milestones[0].progress = 40
    store.save(plan)
    good = store.backup_path.read_bytes()
    store.file_path.unlink()
    fresh = MilestoneStore(store.project_path)
    restored = fresh.load()
    assert restored.epics[0].milestones[0].progress == 40
    assert fresh.file_path.read_bytes() == good
    assert fresh.backup_path.read_bytes() == good
    (warning,) = fresh.load_warnings
    assert warning.startswith("plan_restored:")
    assert "milestones.yaml.bak" in warning
    assert not fresh.read_failed  # the restored plan is a normal, savable plan
    fresh.save(restored)


def test_a_missing_plan_with_an_unreadable_backup_gets_the_template(
    store: MilestoneStore,
) -> None:
    store.file_path.unlink()
    store.backup_path.write_text("epics: [", encoding="utf-8")
    fresh = MilestoneStore(store.project_path)
    plan = fresh.load()
    assert plan.epics  # the default template
    assert fresh.load_warnings == []


def test_a_missing_plan_without_create_is_still_not_initialized(store: MilestoneStore) -> None:
    from open_maestro.milestones.store import MilestoneNotInitialized

    store.file_path.unlink()
    with pytest.raises(MilestoneNotInitialized):
        MilestoneStore(store.project_path).load(create_if_missing=False)
    assert not store.file_path.exists()
