"""Tests for the maestro MCP server and the mutation service beneath it."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
import yaml

from open_maestro.mcp.init_config import write_mcp_config
from open_maestro.milestones import mutations
from open_maestro.milestones.commands import handle_add_epic_command
from open_maestro.milestones.models import (
    Blocker,
    Epic,
    Milestone,
    MilestonePlan,
    MilestoneStatus,
)
from open_maestro.milestones.store import MilestoneStore
from open_maestro.milestones.templates import default_software_template

# The MCP server needs the optional [mcp] extra (MAE-131).
pytest.importorskip("mcp")
from open_maestro.mcp import server as mcp_server  # noqa: E402


def _sample_plan(project_path: Path) -> MilestonePlan:
    plan = MilestonePlan(
        project_id="demo",
        project_name="Demo",
        project_path=str(project_path),
        epics=[
            Epic(
                id="default",
                name="Default Track",
                order=1,
                milestones=[
                    Milestone(
                        id="intake-discovery",
                        name="Intake & Discovery",
                        order=1,
                        weight=10,
                        status=MilestoneStatus.COMPLETED,
                    ),
                    Milestone(
                        id="design-blueprint",
                        name="Design Blueprint",
                        order=2,
                        weight=15,
                        status=MilestoneStatus.IN_PROGRESS,
                        blockers=[
                            Blocker(
                                id="2026-10-20T00:00:00.000001",
                                description="OPEN-1: waiting on Product sign-off",
                                epic_id="default",
                                milestone_id="design-blueprint",
                                created_at="2026-10-20T00:00:00",
                            )
                        ],
                    ),
                    Milestone(
                        id="build-planning",
                        name="Build Planning",
                        order=3,
                        weight=10,
                        status=MilestoneStatus.NOT_STARTED,
                    ),
                ],
            )
        ],
    )
    store = MilestoneStore(project_path)
    store.save(plan)
    return store.load()


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / ".open-maestro").mkdir()
    _sample_plan(tmp_path)
    return tmp_path


# --- mutation service -------------------------------------------------------


def test_open_session_refuses_missing_plan(tmp_path: Path):
    with pytest.raises(mutations.NoPlanError):
        mutations.open_session(tmp_path)


def test_add_blocker_updates_summary(project: Path):
    session = mutations.open_session(project)
    result = mutations.add_blocker(
        session, "default", "build-planning", "NEW-1: DnA date outstanding"
    )
    mutations.commit(session)

    fresh = MilestoneStore(project).load()
    assert len(fresh.summary.active_blockers) == 2
    assert result["location"] == "default/build-planning"
    assert "NEW-1" in result["memory"]


def test_resolve_blocker_appends_dated_resolution(project: Path):
    session = mutations.open_session(project)
    result = mutations.resolve_blocker(
        session,
        "2026-10-20T00:00:00.000001",
        "Product confirmed sign-off by email",
        when="2026-10-24",
    )
    mutations.commit(session)

    assert result["resolved_at"] == "2026-10-24"
    fresh = MilestoneStore(project).load()
    milestone = fresh.get_milestone("default", "design-blueprint")
    blocker = milestone.blockers[0]
    assert blocker.resolved_at is not None
    assert "Resolved 2026-10-24: Product confirmed" in blocker.description
    # two-list invariant after recompute
    assert fresh.summary.active_blockers == []


def test_resolve_unknown_blocker_lists_active_ids(project: Path):
    session = mutations.open_session(project)
    with pytest.raises(mutations.UnknownRefError) as exc:
        mutations.resolve_blocker(session, "nope", "done")
    assert "2026-10-20T00:00:00.000001" in str(exc.value)


def test_cannot_resolve_twice(project: Path):
    session = mutations.open_session(project)
    mutations.resolve_blocker(session, "2026-10-20T00:00:00.000001", "first", "2026-10-24")
    with pytest.raises(mutations.UnknownRefError):
        mutations.resolve_blocker(session, "2026-10-20T00:00:00.000001", "again")


def test_set_milestone_status_with_note(project: Path):
    session = mutations.open_session(project)
    result = mutations.set_milestone_status(
        session,
        "default",
        "build-planning",
        "in_progress",
        note="kicked off after client call",
        when="2026-10-24",
    )
    mutations.commit(session)

    assert result["old_status"] == "not_started"
    fresh = MilestoneStore(project).load()
    milestone = fresh.get_milestone("default", "build-planning")
    assert milestone.status == MilestoneStatus.IN_PROGRESS
    assert milestone.started_at is not None
    assert "[2026-10-24] kicked off after client call" in milestone.notes
    assert "default/build-planning" in fresh.summary.current_milestone_ids


def test_add_milestone_note_appends_a_dated_line(project: Path):
    """MAE-234 review: notes are recorded through the store, not by editing the file."""
    session = mutations.open_session(project)
    mutations.add_milestone_note(session, "default", "build-planning", "first", when="2026-10-24")
    mutations.add_milestone_note(
        session, "default", "build-planning", " second ", when="2026-10-25"
    )
    mutations.commit(session)

    store = MilestoneStore(project)
    notes = store.load().get_milestone("default", "build-planning").notes
    assert notes == "[2026-10-24] first [2026-10-25] second"
    assert store.load_warnings == []  # written by Maestro: hash and backup current
    assert store.backup_path.read_text(encoding="utf-8") == store.file_path.read_text(
        encoding="utf-8"
    )


@pytest.mark.parametrize("text", ["", "   ", "two\nlines"])
def test_add_milestone_note_rejects_empty_or_multiline(project: Path, text: str):
    session = mutations.open_session(project)
    with pytest.raises(ValueError, match="one non-empty line"):
        mutations.add_milestone_note(session, "default", "build-planning", text)


def test_add_milestone_note_unknown_milestone(project: Path):
    session = mutations.open_session(project)
    with pytest.raises(mutations.UnknownRefError):
        mutations.add_milestone_note(session, "default", "nope", "x")


def test_set_milestone_status_rejects_bad_status(project: Path):
    session = mutations.open_session(project)
    with pytest.raises(mutations.UnknownRefError):
        mutations.set_milestone_status(session, "default", "build-planning", "done-ish")


def test_drift_guard_refuses_stale_write(project: Path):
    session = mutations.open_session(project)
    mutations.add_blocker(session, "default", "build-planning", "DRIFT-TEST")

    # Someone else writes in between.
    other = mutations.open_session(project)
    mutations.add_blocker(other, "default", "build-planning", "concurrent edit")
    mutations.commit(other)

    with pytest.raises(mutations.DriftError):
        mutations.commit(session)


def test_compact_state_lists_everything(project: Path):
    session = mutations.open_session(project)
    state = mutations.compact_state(session)
    assert "Demo" in state
    assert "design-blueprint(active)" in state
    assert "active blockers (1)" in state
    assert "OPEN-1" in state


# --- MCP tools (in-memory transport) ----------------------------------------


def _call(client_cm, name: str, arguments: dict) -> str:
    async def _run():
        async with client_cm as session:
            result = await session.call_tool(name, arguments)
            text = result.content[0].text
            if result.isError:
                raise RuntimeError(text)
            return text

    return asyncio.run(_run())


@pytest.fixture
def make_client(project: Path, monkeypatch):
    # Tools resolve the project root from the environment.
    monkeypatch.setenv("MAESTRO_PROJECT_ROOT", str(project))
    # No kuzu-memory CLI in tests: memory writes must silently no-op.
    monkeypatch.setattr(mcp_server, "_record_memory", lambda root, content: asyncio.sleep(0))
    from mcp.shared.memory import create_connected_server_and_client_session

    # The in-memory session context manager is single-use; hand out fresh ones.
    return lambda: create_connected_server_and_client_session(mcp_server.mcp)


def test_mcp_get_state(make_client):
    text = _call(make_client(), "get_state", {})
    assert "design-blueprint(active)" in text


def test_mcp_add_and_resolve_blocker_roundtrip(make_client, project: Path):
    text = _call(
        make_client(),
        "add_blocker",
        {"epic_id": "default", "milestone_id": "build-planning", "description": "RT-1: roundtrip"},
    )
    assert "recorded on default/build-planning" in text

    store = MilestoneStore(project)
    plan = store.load()
    new_id = plan.summary.active_blockers[-1].id
    new_blocker = next(b for b in plan.summary.active_blockers if b.id == new_id)
    assert "RT-1" in new_blocker.description

    text = _call(
        make_client(),
        "resolve_blocker",
        {"blocker_id": new_id, "resolution": "answered in client call", "date": "2026-10-24"},
    )
    assert "resolved 2026-10-24" in text

    plan = store.load()
    assert len(plan.summary.active_blockers) == 1  # only the fixture blocker remains


def test_mcp_set_milestone_status(make_client, project: Path):
    text = _call(
        make_client(),
        "set_milestone_status",
        {"epic_id": "default", "milestone_id": "build-planning", "status": "in_progress"},
    )
    assert "not_started -> in_progress" in text
    plan = MilestoneStore(project).load()
    assert plan.get_milestone("default", "build-planning").status == MilestoneStatus.IN_PROGRESS


def test_mcp_add_milestone_note(make_client, project: Path):
    text = _call(
        make_client(),
        "add_milestone_note",
        {"epic_id": "default", "milestone_id": "design-blueprint", "text": "v1.3: OQ-2 closed"},
    )
    assert text.startswith("Note added to default/design-blueprint (")
    notes = MilestoneStore(project).load().get_milestone("default", "design-blueprint").notes
    assert notes.endswith("] v1.3: OQ-2 closed")


def test_mcp_unknown_milestone_returns_error(make_client):
    with pytest.raises(Exception) as exc:
        _call(
            make_client(),
            "add_blocker",
            {"epic_id": "default", "milestone_id": "nope", "description": "x"},
        )
    assert "Unknown milestone" in repr(exc.value)


@pytest.fixture
def uninit_client(tmp_path: Path, monkeypatch):
    """Client bound to a project directory with no milestone plan."""
    monkeypatch.setenv("MAESTRO_PROJECT_ROOT", str(tmp_path))
    from mcp.shared.memory import create_connected_server_and_client_session

    return lambda: create_connected_server_and_client_session(mcp_server.mcp)


@pytest.mark.parametrize("tool", ["get_state", "list_blockers"])
def test_mcp_read_tools_report_not_initialized(uninit_client, tmp_path: Path, tool: str):
    """MAE-115: read tools answer 'not initialized' and never create a plan."""
    text = _call(uninit_client(), tool, {})
    assert text.startswith(mcp_server.NOT_INITIALIZED)
    assert str(tmp_path / ".open-maestro" / "milestones.yaml") in text
    assert not (tmp_path / ".open-maestro" / "milestones.yaml").exists()
    assert not (tmp_path / ".open-maestro").exists()


_ALL_TOOL_CALLS = [
    ("get_state", {}),
    ("list_blockers", {}),
    ("add_blocker", {"epic_id": "default", "milestone_id": "build-planning", "description": "x"}),
    ("resolve_blocker", {"blocker_id": "B-1", "resolution": "done"}),
    (
        "set_milestone_status",
        {"epic_id": "default", "milestone_id": "build-planning", "status": "in_progress"},
    ),
    ("add_epic", {"epic_id": "feat-x", "name": "Feature X"}),
    (
        "add_milestone_note",
        {"epic_id": "default", "milestone_id": "build-planning", "text": "v1.2 frozen"},
    ),
]


@pytest.mark.parametrize(
    ("tool", "arguments"), _ALL_TOOL_CALLS, ids=[t for t, _ in _ALL_TOOL_CALLS]
)
def test_mcp_all_tools_reply_not_initialized_identically(
    uninit_client, tmp_path: Path, tool: str, arguments: dict
):
    """MAE-149: every milestone tool answers a missing plan with the same
    non-error `not_initialized:` text, and write tools create nothing."""
    text = _call(uninit_client(), tool, arguments)
    assert text.startswith(mcp_server.NOT_INITIALIZED)
    assert str(tmp_path / ".open-maestro" / "milestones.yaml") in text
    assert not (tmp_path / ".open-maestro").exists()


# --- config init ------------------------------------------------------------


def test_write_mcp_config_creates_and_merges(tmp_path: Path):
    report = write_mcp_config(tmp_path)
    assert report["created"] is True
    assert report["servers"] == ["maestro"]

    data = json.loads((tmp_path / ".mcp.json").read_text())
    entry = data["mcpServers"]["maestro"]
    assert entry["type"] == "stdio"
    assert entry["args"] == ["--mcp-serve"]
    assert Path(entry["command"]).is_absolute()


def test_write_mcp_config_preserves_other_servers(tmp_path: Path):
    existing = {
        "mcpServers": {
            "mcp-vector-search": {
                "type": "stdio",
                "command": "mcp-vector-search",
                "args": ["mcp"],
            }
        }
    }
    (tmp_path / ".mcp.json").write_text(json.dumps(existing))

    report = write_mcp_config(tmp_path)
    assert report["created"] is False
    assert report["servers"] == ["maestro", "mcp-vector-search"]

    data = json.loads((tmp_path / ".mcp.json").read_text())
    assert data["mcpServers"]["mcp-vector-search"]["args"] == ["mcp"]
    # unrelated top-level keys survive too
    data["extra"] = {"keep": "me"}
    (tmp_path / ".mcp.json").write_text(json.dumps(data))
    write_mcp_config(tmp_path)
    assert json.loads((tmp_path / ".mcp.json").read_text())["extra"] == {"keep": "me"}


def test_write_mcp_config_rejects_broken_json(tmp_path: Path):
    (tmp_path / ".mcp.json").write_text("{not json")
    with pytest.raises(ValueError):
        write_mcp_config(tmp_path)


# --- add_epic (MAE-139) -----------------------------------------------------

_TEMPLATE_IDS = [
    "intake-discovery",
    "execution-planning",
    "design-blueprint",
    "build-planning",
    "implementation",
    "qa-integration",
    "demo-delivery",
    "retrospective-findings",
]


def test_add_epic_appends_epic_with_template_milestones(project: Path):
    before = len(MilestoneStore(project).load().epics)
    session = mutations.open_session(project)
    result = mutations.add_epic(session, "e1-console-mvp", "Console MVP")
    mutations.commit(session)

    fresh = MilestoneStore(project).load()
    assert len(fresh.epics) == before + 1
    epic = fresh.get_epic("e1-console-mvp")
    assert epic is not None and epic.name == "Console MVP"
    assert epic.order == 2 == result["order"]
    assert [m.id for m in epic.milestones] == _TEMPLATE_IDS
    assert sorted(m.order for m in epic.milestones) == list(range(1, 9))
    assert [m["id"] for m in result["milestones"]] == _TEMPLATE_IDS
    assert "e1-console-mvp" in result["memory"]


def test_add_epic_skips_project_wide_phases_by_default(project: Path):
    session = mutations.open_session(project)
    mutations.add_epic(session, "e1", "One")
    mutations.add_epic(session, "e2", "Two", skip_intake=False)
    mutations.commit(session)

    fresh = MilestoneStore(project).load()
    one = {m.id: m.status for m in fresh.get_epic("e1").milestones}
    assert one["intake-discovery"] == MilestoneStatus.SKIPPED
    assert one["execution-planning"] == MilestoneStatus.SKIPPED
    assert all(
        s == MilestoneStatus.NOT_STARTED
        for mid, s in one.items()
        if mid not in ("intake-discovery", "execution-planning")
    )
    two = fresh.get_epic("e2").milestones
    assert all(m.status == MilestoneStatus.NOT_STARTED for m in two)


def test_add_epic_orders_are_unique_and_auto_assigned(project: Path):
    session = mutations.open_session(project)
    mutations.add_epic(session, "late", "Late", order=10)
    auto = mutations.add_epic(session, "next", "Next")
    mutations.commit(session)
    assert auto["order"] == 11
    orders = [e.order for e in MilestoneStore(project).load().epics]
    assert len(orders) == len(set(orders))


def test_add_epic_description_becomes_notes(project: Path):
    session = mutations.open_session(project)
    mutations.add_epic(session, "e1", "One", description="  Phase 1 epic ")
    mutations.commit(session)
    assert MilestoneStore(project).load().get_epic("e1").notes == "Phase 1 epic"


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"epic_id": "default", "name": "Dup"}, "already exists"),
        ({"epic_id": "Bad Id", "name": "Bad"}, "Invalid epic id"),
        ({"epic_id": "e1/x", "name": "Bad"}, "Invalid epic id"),
        ({"epic_id": "e1", "name": "   "}, "name must not be empty"),
        ({"epic_id": "e1", "name": "Dup order", "order": 1}, "already used by 'default'"),
        ({"epic_id": "e1", "name": "Zero", "order": 0}, "must be >= 1"),
    ],
)
def test_add_epic_rejects_invalid_input(project: Path, kwargs: dict, message: str):
    session = mutations.open_session(project)
    with pytest.raises(mutations.InvalidEpicError, match=message):
        mutations.add_epic(session, **kwargs)
    assert len(session.plan.epics) == 1  # nothing appended


def test_add_epic_drift_guard(project: Path):
    session = mutations.open_session(project)
    mutations.add_epic(session, "e1", "One")

    other = mutations.open_session(project)
    mutations.add_epic(other, "e2", "Two")
    mutations.commit(other)

    with pytest.raises(mutations.DriftError):
        mutations.commit(session)
    assert MilestoneStore(project).load().get_epic("e1") is None


def test_add_epic_builds_build_plan_appendix_epics(tmp_path: Path):
    """The operator-console build plan's four phase epics are producible."""
    MilestoneStore(tmp_path).save(default_software_template("open-maestro", str(tmp_path)))
    session = mutations.open_session(tmp_path)
    for epic_id, name in [
        ("e0-backend-seams", "Backend seams"),
        ("e1-console-mvp", "Console MVP"),
        ("e2-gates-review", "Gates and review"),
        ("e3-admin", "Admin"),
    ]:
        mutations.add_epic(session, epic_id, name)
    mutations.commit(session)

    store = MilestoneStore(tmp_path)
    plan = MilestonePlan.model_validate(yaml.safe_load(store.file_path.read_text("utf-8")))
    assert [(e.id, e.order) for e in plan.epics] == [
        ("default", 1),
        ("e0-backend-seams", 2),
        ("e1-console-mvp", 3),
        ("e2-gates-review", 4),
        ("e3-admin", 5),
    ]
    for epic in plan.epics:
        assert [m.id for m in epic.milestones] == _TEMPLATE_IDS
    assert store.load().summary.next_milestone_ids == ["default/intake-discovery"]


def test_add_epic_repl_command(project: Path):
    out = handle_add_epic_command(project, ["e1-x", "Console", "MVP", "--order", "5"])
    assert out == "Added epic 'Console MVP' (e1-x) at order 5 with 8 milestones."
    assert "already exists" in handle_add_epic_command(project, ["e1-x", "Again"])
    assert handle_add_epic_command(project, ["e1-y"]).startswith("Usage:")
    assert handle_add_epic_command(project, ["e1-y", "Y", "--order", "x"]).startswith("Usage:")
    assert MilestoneStore(project).load().get_epic("e1-x").order == 5


def test_mcp_add_epic_listed(make_client):
    async def _run():
        async with make_client() as session:
            return [t.name for t in (await session.list_tools()).tools]

    assert "add_epic" in asyncio.run(_run())


def test_mcp_add_epic_roundtrip(make_client, project: Path):
    text = _call(make_client(), "add_epic", {"epic_id": "e1-console-mvp", "name": "Console MVP"})
    assert "Epic e1-console-mvp ('Console MVP') added at order 2" in text
    assert "intake-discovery(skipped)" in text
    assert "implementation(not_started)" in text

    state = _call(make_client(), "get_state", {})
    assert "2 epic(s)" in state
    assert "- e1-console-mvp: intake-discovery(skipped)" in state
    assert MilestoneStore(project).load().get_epic("e1-console-mvp") is not None


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        ({"epic_id": "default", "name": "Dup"}, "already exists"),
        ({"epic_id": "Not Valid", "name": "X"}, "Invalid epic id"),
        ({"epic_id": "e9", "name": "X", "order": 1}, "already used"),
    ],
)
def test_mcp_add_epic_errors(make_client, arguments: dict, message: str):
    with pytest.raises(Exception) as exc:
        _call(make_client(), "add_epic", arguments)
    assert message in repr(exc.value)


def test_mcp_add_epic_drift_returns_error(make_client, monkeypatch):
    real_open = mutations.open_session

    def _open_then_concurrent_write(root):
        session = real_open(root)
        other = real_open(root)
        mutations.add_epic(other, "concurrent", "Concurrent")
        mutations.commit(other)
        return session

    monkeypatch.setattr(mutations, "open_session", _open_then_concurrent_write)
    with pytest.raises(Exception) as exc:
        _call(make_client(), "add_epic", {"epic_id": "e1", "name": "One"})
    assert "changed on disk" in repr(exc.value)


def _write_unreadable_plan(root: Path, *, keep_backup: bool) -> Path:
    store = MilestoneStore(root)
    store.load()  # default plan + backup
    raw = yaml.safe_load(store.file_path.read_text(encoding="utf-8"))
    raw["epics"][0]["milestones"][2]["blockers"] = [{"id": "b1", "title": "no description"}]
    store.file_path.write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")
    if not keep_backup:
        store.backup_path.unlink()
    return store.file_path


_READ_TOOLS = {"get_state", "list_blockers"}
_WRITE_TOOL_CALLS = [call for call in _ALL_TOOL_CALLS if call[0] not in _READ_TOOLS]


@pytest.mark.parametrize("keep_backup", [True, False])
@pytest.mark.parametrize(
    ("tool", "arguments"), _WRITE_TOOL_CALLS, ids=[t for t, _ in _WRITE_TOOL_CALLS]
)
def test_mcp_mutators_reply_plan_unreadable(
    uninit_client, tmp_path: Path, tool: str, arguments: dict, keep_backup: bool
):
    """MAE-228 review: an unreadable plan is a normal reply, like NoPlanError."""
    path = _write_unreadable_plan(tmp_path, keep_backup=keep_backup)
    before = path.read_bytes()
    text = _call(uninit_client(), tool, arguments)
    assert text.startswith(mcp_server.PLAN_UNREADABLE)
    assert "description" in text
    assert path.read_bytes() == before


@pytest.mark.parametrize("tool", ["get_state", "list_blockers"])
def test_mcp_read_tools_reply_plan_unreadable_without_backup(uninit_client, tmp_path: Path, tool):
    _write_unreadable_plan(tmp_path, keep_backup=False)
    text = _call(uninit_client(), tool, {})
    assert text.startswith(mcp_server.PLAN_UNREADABLE)
