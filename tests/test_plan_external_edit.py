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

from open_maestro.milestones import mutations
from open_maestro.milestones.commands import handle_complete_command
from open_maestro.milestones.models import MilestonePlan
from open_maestro.milestones.store import (
    EXTERNALLY_MODIFIED,
    MilestoneStore,
    NothingToAcknowledgeError,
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


def _external_copies(store: MilestoneStore) -> list[Path]:
    return sorted(store.open_maestro_dir.glob("milestones.yaml.external-*"))


def test_maestro_save_keeps_the_external_edit_and_the_warning(store: MilestoneStore) -> None:
    """MAE-234 review: a save must not launder an outside edit."""
    good = store.file_path.read_text(encoding="utf-8")
    _edit_outside(store, _rename_epic)
    edited = store.file_path.read_text(encoding="utf-8")
    again = MilestoneStore(store.project_path)
    plan = again.load()
    assert again.externally_modified
    again.save(plan)  # e.g. the after-turn milestone advance: not blocked
    (copy,) = _external_copies(store)
    assert copy.read_text(encoding="utf-8") == edited
    assert again.pending_external_copies() == [copy.name]
    assert again.externally_modified
    after = MilestoneStore(store.project_path)
    after.load()
    (warning,) = after.load_warnings
    assert warning.startswith(f"{EXTERNALLY_MODIFIED}: ")
    assert copy.name in warning
    # The backup still holds the plan from before the outside change.
    assert after.backup_path.read_text(encoding="utf-8") == good


def test_acknowledge_clears_the_warning_and_keeps_the_copy(store: MilestoneStore) -> None:
    _edit_outside(store, _rename_epic)
    saver = MilestoneStore(store.project_path)
    saver.save(saver.load())
    plan = MilestoneStore(store.project_path).acknowledge_external()
    assert plan.epics[0].name == "Renamed by an agent"
    fresh = MilestoneStore(store.project_path)
    fresh.load()
    assert fresh.load_warnings == []
    assert not fresh.state_path.exists()
    assert len(_external_copies(store)) == 1
    assert fresh.backup_path.read_bytes() == fresh.file_path.read_bytes()
    # The next save refreshes the backup again.
    fresh.save(fresh.load())
    assert fresh.backup_path.read_bytes() == fresh.file_path.read_bytes()


def test_acknowledge_without_a_save_accepts_the_edit(store: MilestoneStore) -> None:
    _edit_outside(store, _rename_epic)
    MilestoneStore(store.project_path).acknowledge_external()
    fresh = MilestoneStore(store.project_path)
    assert fresh.load().epics[0].name == "Renamed by an agent"
    assert fresh.load_warnings == []
    assert _external_copies(store) == []


def test_acknowledge_refuses_a_clean_or_unreadable_plan(store: MilestoneStore) -> None:
    with pytest.raises(NothingToAcknowledgeError):
        MilestoneStore(store.project_path).acknowledge_external()
    _edit_outside(store, _round_4_blockers)
    with pytest.raises(PlanUnreadableError):
        MilestoneStore(store.project_path).acknowledge_external()


def test_restore_after_a_laundering_save_reverts_and_clears(store: MilestoneStore) -> None:
    before = store.file_path.read_bytes()
    _edit_outside(store, _rename_epic)
    saver = MilestoneStore(store.project_path)
    saver.save(saver.load())
    MilestoneStore(store.project_path).restore_backup()
    assert store.file_path.read_bytes() == before
    fresh = MilestoneStore(store.project_path)
    fresh.load()
    assert fresh.load_warnings == []
    assert len(_external_copies(store)) == 1


def test_a_second_edit_after_a_save_is_kept_too(store: MilestoneStore) -> None:
    _edit_outside(store, _rename_epic)
    first = MilestoneStore(store.project_path)
    first.save(first.load())
    _edit_outside(store, lambda raw: raw["epics"][0].update(name="Second edit"))
    second = MilestoneStore(store.project_path)
    second.save(second.load())
    assert len(second.pending_external_copies()) == 2


def test_mutations_commit_keeps_the_external_edit(store: MilestoneStore) -> None:
    """The console/MCP path: open_session + commit."""
    _edit_outside(store, _rename_epic)
    session = mutations.open_session(store.project_path)
    mutations.add_milestone_note(session, "default", "intake-discovery", "x")
    mutations.commit(session, auto_populate=False)
    assert len(_external_copies(store)) == 1
    fresh = MilestoneStore(store.project_path)
    fresh.load()
    assert fresh.externally_modified


def test_repl_complete_keeps_the_external_edit(store: MilestoneStore) -> None:
    _edit_outside(store, _rename_epic)
    reply = handle_complete_command(
        store.project_path, ["default/intake-discovery", "--force", "ok"]
    )
    assert reply.startswith("Marked ")
    assert len(_external_copies(store)) == 1
    fresh = MilestoneStore(store.project_path)
    fresh.load()
    assert fresh.externally_modified


def test_the_hash_is_rolled_back_when_the_plan_write_fails(
    store: MilestoneStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """LOW: the hash is written first; a failed plan write puts the old one back."""
    from open_maestro.milestones import store as store_module

    hash_before = store.hash_path.read_text(encoding="utf-8")
    real = store_module._atomic_write_text

    def fail_on_plan(path: Path, text: str) -> None:
        if path == store.file_path:
            raise OSError("disk full")
        real(path, text)

    monkeypatch.setattr(store_module, "_atomic_write_text", fail_on_plan)
    plan = store.load()
    plan.epics[0].name = "never written"
    with pytest.raises(RuntimeError, match="disk full"):
        store.save(plan)
    assert store.hash_path.read_text(encoding="utf-8") == hash_before


def test_an_external_edit_never_seeds_a_missing_backup(store: MilestoneStore) -> None:
    """LOW: the hash check runs before the load-time backup refresh."""
    store.backup_path.unlink()
    _edit_outside(store, _rename_epic)
    fresh = MilestoneStore(store.project_path)
    fresh.load()
    assert fresh.externally_modified
    assert not fresh.backup_path.exists()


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


async def test_acknowledge_endpoint_clears_the_warning(
    client: httpx.AsyncClient, store: MilestoneStore
) -> None:
    _edit_outside(store, _rename_epic)
    saver = MilestoneStore(store.project_path)
    saver.save(saver.load())  # Maestro saved over the outside edit
    (warning,) = (await client.get("/api/milestones")).json()["warnings"]
    assert warning.startswith(f"{EXTERNALLY_MODIFIED}: ")
    resp = await client.post("/api/milestones/acknowledge-external")
    assert resp.status_code == 200, resp.text
    assert resp.json()["warnings"] == []
    assert resp.json()["epics"][0]["name"] == "Renamed by an agent"
    assert (await client.get("/api/milestones")).json()["warnings"] == []
    assert len(_external_copies(store)) == 1


async def test_acknowledge_endpoint_refuses_without_an_outside_change(
    client: httpx.AsyncClient,
) -> None:
    resp = await client.post("/api/milestones/acknowledge-external")
    assert resp.status_code == 409
    assert resp.json()["error"] == "nothing_to_acknowledge"


async def test_acknowledge_endpoint_refuses_an_unreadable_plan(
    client: httpx.AsyncClient, store: MilestoneStore
) -> None:
    _edit_outside(store, _round_4_blockers)
    resp = await client.post("/api/milestones/acknowledge-external")
    assert resp.status_code == 409
    assert resp.json()["error"] == "plan_unreadable"
