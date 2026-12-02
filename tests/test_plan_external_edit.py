"""A plan changed outside Maestro is detected (MAE-234 (b), qa-003 D-25).

Round 4: design-001's writer subagent ``Edit``ed ``milestones.yaml`` directly,
so ``MilestoneStore.save`` (validation, atomic write, ``.bak``) never ran.
Deny rules now stop that on Claude; as defence in depth the store records the
hash of every plan it writes (``milestones.yaml.sha256``) and a load that finds
different content says so: a valid external edit is served with a
``plan_externally_modified`` warning, an invalid one takes the existing
``plan_unreadable`` path.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
import yaml

from open_maestro.milestones.models import MilestonePlan
from open_maestro.milestones.store import (
    EXTERNALLY_MODIFIED,
    MilestoneStore,
    PlanUnreadableError,
)
from open_maestro.ui.app import create_app

# What design-001's writer subagent appended (seven of these): no
# ``description``, no ``epic_id``.
_ROUND_4_BLOCKER = {"id": "blk-1", "title": "Data contract unsigned", "status": "open"}


@pytest.fixture
def store(tmp_path: Path) -> MilestoneStore:
    store = MilestoneStore(tmp_path)
    store.load()  # Maestro writes the default plan, its backup and its hash
    return store


def _edit_outside(store: MilestoneStore, mutate) -> None:  # noqa: ANN001
    raw = yaml.safe_load(store.file_path.read_text(encoding="utf-8"))
    mutate(raw)
    store.file_path.write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")


def _rename_epic(raw: dict) -> None:
    raw["epics"][0]["name"] = "Renamed by an agent"


def _round_4_blockers(raw: dict) -> None:
    raw["epics"][0]["milestones"][2]["blockers"] = [_ROUND_4_BLOCKER] * 7


def test_maestro_save_records_the_hash_and_loads_without_warning(store: MilestoneStore) -> None:
    assert store.hash_path.name == "milestones.yaml.sha256"
    assert store.hash_path.exists()
    plan = store.load()
    assert store.load_warnings == []
    plan.epics[0].milestones[0].progress = 30
    store.save(plan)
    fresh = MilestoneStore(store.project_path)
    fresh.load()
    assert fresh.load_warnings == []
    assert not fresh.externally_modified


def test_external_valid_edit_is_served_with_a_warning(store: MilestoneStore) -> None:
    _edit_outside(store, _rename_epic)
    fresh = MilestoneStore(store.project_path)
    plan = fresh.load()
    assert plan.epics[0].name == "Renamed by an agent"
    assert fresh.externally_modified
    assert not fresh.read_failed
    (warning,) = fresh.load_warnings
    assert warning.startswith(f"{EXTERNALLY_MODIFIED}: ")
    # The backup still holds Maestro's last save, so Restore can undo the edit.
    assert "Renamed by an agent" not in fresh.backup_path.read_text(encoding="utf-8")


def test_external_edit_warning_persists_until_maestro_saves(store: MilestoneStore) -> None:
    _edit_outside(store, _rename_epic)
    assert MilestoneStore(store.project_path).load() is not None
    again = MilestoneStore(store.project_path)
    plan = again.load()
    assert again.externally_modified
    again.save(plan)  # an edit through Maestro accepts the plan
    after = MilestoneStore(store.project_path)
    after.load()
    assert after.load_warnings == []


def test_external_invalid_edit_takes_the_unreadable_path(store: MilestoneStore) -> None:
    _edit_outside(store, _round_4_blockers)
    fresh = MilestoneStore(store.project_path)
    plan = fresh.load()
    assert fresh.read_failed
    (warning,) = fresh.load_warnings
    assert warning.startswith("plan_unreadable: ")
    assert not fresh.externally_modified
    assert plan.epics[0].milestones[2].blockers == []  # the last good plan
    with pytest.raises(PlanUnreadableError):
        MilestoneStore(store.project_path).load(fallback=False)


def test_round_4_blocker_shape_does_not_validate(store: MilestoneStore) -> None:
    """``Blocker.description`` and ``Blocker.epic_id`` are required already."""
    raw = yaml.safe_load(store.file_path.read_text(encoding="utf-8"))
    _round_4_blockers(raw)
    with pytest.raises(ValueError) as info:
        MilestonePlan(**raw)
    assert "description" in str(info.value)
    assert "epic_id" in str(info.value)


def test_restore_after_an_external_edit_puts_back_maestros_plan(store: MilestoneStore) -> None:
    before = store.file_path.read_bytes()
    _edit_outside(store, _rename_epic)
    MilestoneStore(store.project_path).restore_backup()
    assert store.file_path.read_bytes() == before
    fresh = MilestoneStore(store.project_path)
    fresh.load()
    assert fresh.load_warnings == []


def test_a_plan_from_before_hashes_existed_gets_a_baseline(tmp_path: Path) -> None:
    store = MilestoneStore(tmp_path)
    store.load()
    store.hash_path.unlink()
    fresh = MilestoneStore(tmp_path)
    fresh.load()
    assert fresh.load_warnings == []
    assert fresh.hash_path.exists()
    _edit_outside(fresh, _rename_epic)
    later = MilestoneStore(tmp_path)
    later.load()
    assert later.externally_modified


def test_restoring_a_missing_plan_records_its_hash(store: MilestoneStore) -> None:
    store.file_path.unlink()
    fresh = MilestoneStore(store.project_path)
    fresh.load()  # plan_restored from the backup
    again = MilestoneStore(store.project_path)
    again.load()
    assert again.load_warnings == []


# -- console API -------------------------------------------------------------------


TOKEN = "test-token-ext"
PORT = 8767
BASE = f"http://127.0.0.1:{PORT}"


@pytest.fixture
async def client(store: MilestoneStore, tmp_path: Path) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(store.project_path, token=TOKEN, port=PORT, static_dir=tmp_path / "static")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=BASE) as c:
        assert (await c.post("/api/auth", json={"token": TOKEN})).status_code == 204
        yield c


async def test_get_milestones_surfaces_the_external_edit(
    client: httpx.AsyncClient, store: MilestoneStore
) -> None:
    resp = await client.get("/api/milestones")
    assert resp.status_code == 200
    assert resp.json()["warnings"] == []
    _edit_outside(store, _rename_epic)
    resp = await client.get("/api/milestones")
    assert resp.status_code == 200
    (warning,) = resp.json()["warnings"]
    assert warning.startswith(f"{EXTERNALLY_MODIFIED}: ")


async def test_restore_endpoint_reverts_an_external_edit(
    client: httpx.AsyncClient, store: MilestoneStore
) -> None:
    before = store.file_path.read_bytes()
    _edit_outside(store, _rename_epic)
    resp = await client.post("/api/milestones/restore")
    assert resp.status_code == 200, resp.text
    assert resp.json()["warnings"] == []
    assert store.file_path.read_bytes() == before


async def test_restore_endpoint_still_refuses_a_clean_plan(client: httpx.AsyncClient) -> None:
    resp = await client.post("/api/milestones/restore")
    assert resp.status_code == 409
