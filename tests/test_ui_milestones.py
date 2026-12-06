"""Milestone board mutations over the console API (MAE-122, DN-14; design §6)."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("fastapi")

import httpx  # noqa: E402

from open_maestro.events.bus import EventBus  # noqa: E402
from open_maestro.milestones import mutations  # noqa: E402
from open_maestro.milestones.store import MilestoneStore  # noqa: E402
from open_maestro.ui.app import create_app  # noqa: E402
from open_maestro.ui.routes import milestones as route  # noqa: E402

TOKEN = "test-token-ms"
PORT = 8766
BASE = f"http://127.0.0.1:{PORT}"
EPIC = "default"
INTAKE = f"/api/milestones/{EPIC}/intake-discovery"
BLUEPRINT = f"/api/milestones/{EPIC}/design-blueprint"


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """Why/What: an initialised project (default 8-milestone plan). Test: fixture."""
    root = tmp_path / "proj"
    root.mkdir()
    MilestoneStore(root).load()
    return root


@asynccontextmanager
async def _authed_client(root: Path, tmp_path: Path) -> AsyncIterator[httpx.AsyncClient]:
    """Why/What: an in-process client that already exchanged the token. Test: helper."""
    app = create_app(root, token=TOKEN, port=PORT, static_dir=tmp_path / "static")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=BASE) as client:
        assert (await client.post("/api/auth", json={"token": TOKEN})).status_code == 204
        yield client


@pytest.fixture
async def authed(project: Path, tmp_path: Path) -> AsyncIterator[httpx.AsyncClient]:
    """Why/What: client holding a console session for ``project``. Test: fixture."""
    async with _authed_client(project, tmp_path) as client:
        yield client


@pytest.fixture
def events() -> Iterator[list[tuple[str, dict[str, Any]]]]:
    """Why/What: records every bus event emitted during a test. Test: fixture."""
    seen: list[tuple[str, dict[str, Any]]] = []

    def handler(event_type: str, payload: dict[str, Any]) -> None:
        seen.append((event_type, payload))

    bus = EventBus()
    bus.on("*", handler)
    yield seen
    bus.off("*", handler)


def _ms(body: dict[str, Any], milestone_id: str) -> dict[str, Any]:
    return next(m for m in body["epics"][0]["milestones"] if m["id"] == milestone_id)


def _write_synthesis(root: Path) -> None:
    """Intake's required output (MAE-206)."""
    (root / "docs" / "intake").mkdir(parents=True, exist_ok=True)
    (root / "docs" / "intake" / "synthesis-2026-12-01.md").write_text("synthesis")


def _plan(root: Path):  # noqa: ANN202 - MilestonePlan
    return MilestoneStore(root).load(create_if_missing=False)


async def test_get_includes_artifact_check_and_etag(
    authed: httpx.AsyncClient, project: Path
) -> None:
    (project / "requirements").mkdir()
    (project / "requirements" / "brief.md").write_text("x")
    _write_synthesis(project)
    resp = await authed.get("/api/milestones")
    assert resp.status_code == 200
    body = resp.json()
    assert resp.headers["etag"] == body["etag"]
    intake = _ms(body, "intake-discovery")
    assert intake["artifact_check"]["required_missing"] == []
    assert "requirements/brief.md" in intake["artifact_check"]["detected"]
    assert "docs/intake/synthesis-2026-12-01.md" in intake["artifact_check"]["detected"]
    assert intake["artifacts"][0]["detected"] is True
    blueprint = _ms(body, "design-blueprint")
    assert "docs/blueprint*.md" in blueprint["artifact_check"]["required_missing"]
    assert blueprint["gate_advisory"] == []
    # The GET is read-only: detected flags are not written back.
    assert _plan(project).epics[0].milestones[0].artifacts[0].detected is False


async def test_patch_in_progress_persists_and_recomputes_summary(
    authed: httpx.AsyncClient, project: Path, events: list[tuple[str, dict[str, Any]]]
) -> None:
    resp = await authed.patch(INTAKE, json={"status": "in_progress", "progress": 40})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["milestone"]["status"] == "in_progress"
    assert body["milestone"]["progress"] == 40
    assert body["summary"]["current_milestone_ids"] == [f"{EPIC}/intake-discovery"]
    # weight 10 of 100 at 40% -> floor(400/100) = 4
    assert body["summary"]["overall_completion"] == 4
    reloaded = _plan(project)
    assert reloaded.epics[0].milestones[0].status.value == "in_progress"
    assert reloaded.summary.overall_completion == 4
    after = (await authed.get("/api/milestones")).json()
    assert after["summary"]["overall_completion"] == 4
    assert resp.headers["etag"] == after["etag"]
    assert (
        "milestone.updated",
        {"epic_id": EPIC, "milestone_id": "intake-discovery", "status": "in_progress"},
    ) in events


async def test_complete_with_missing_artifact_is_409_then_200_once_created(
    authed: httpx.AsyncClient, project: Path
) -> None:
    resp = await authed.patch(INTAKE, json={"status": "completed"})
    assert resp.status_code == 409
    body = resp.json()
    assert body["error"] == "artifact_check_failed"
    assert body["required_missing"] == ["requirements/*", "docs/intake/synthesis*.md"]
    assert _plan(project).epics[0].milestones[0].status.value == "not_started"

    (project / "requirements").mkdir()
    (project / "requirements" / "brief.md").write_text("x")
    # MAE-206: the brief alone (Intake's input) is not enough.
    resp = await authed.patch(INTAKE, json={"status": "completed"})
    assert resp.status_code == 409
    assert resp.json()["required_missing"] == ["docs/intake/synthesis*.md"]
    _write_synthesis(project)
    resp = await authed.patch(INTAKE, json={"status": "completed"})
    assert resp.status_code == 200, resp.text
    # store.update may auto-populate work epics once intake completes, so the
    # overall % is whatever the reloaded plan says, and it moved off 0.
    reloaded = _plan(project)
    assert resp.json()["summary"]["overall_completion"] == reloaded.summary.overall_completion > 0
    ms = reloaded.epics[0].milestones[0]
    assert ms.status.value == "completed"
    assert ms.completed_at is not None and ms.started_at is not None


async def test_force_bypasses_artifact_check(authed: httpx.AsyncClient, project: Path) -> None:
    resp = await authed.patch(
        BLUEPRINT, json={"status": "completed", "force": True, "reason": "signed off on paper"}
    )
    assert resp.status_code == 200, resp.text
    assert _plan(project).get_milestone(EPIC, "design-blueprint").status.value == "completed"


async def test_review_gate_problems_are_409_unless_forced(
    authed: httpx.AsyncClient, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import open_maestro.review.blueprint as blueprint

    (project / "requirements").mkdir()
    (project / "requirements" / "a.md").write_text("x")
    _write_synthesis(project)
    monkeypatch.setattr(
        blueprint, "milestone_review_problems", lambda _root, _ms: ["doc: no audit"]
    )
    resp = await authed.patch(INTAKE, json={"status": "completed"})
    assert resp.status_code == 409
    assert resp.json()["error"] == "review_gate_failed"
    assert resp.json()["problems"] == ["doc: no audit"]
    forced = await authed.patch(
        INTAKE, json={"status": "completed", "force": True, "reason": "signed off on paper"}
    )
    assert forced.status_code == 200


async def test_reopen_clears_completed_at(authed: httpx.AsyncClient, project: Path) -> None:
    assert (
        await authed.patch(
            BLUEPRINT, json={"status": "completed", "force": True, "reason": "signed off on paper"}
        )
    ).status_code == 200
    resp = await authed.patch(BLUEPRINT, json={"status": "in_progress"})
    assert resp.status_code == 200
    ms = _plan(project).get_milestone(EPIC, "design-blueprint")
    assert ms.status.value == "in_progress"
    assert ms.completed_at is None


async def test_drift_mid_session_is_409_and_file_untouched(
    authed: httpx.AsyncClient, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_open = mutations.open_session
    plan_file = MilestoneStore(project).file_path

    def drifting_open(path: str | Path) -> mutations.MutationSession:
        session = real_open(path)
        plan_file.write_text(plan_file.read_text() + "\n# edited elsewhere\n")
        st = plan_file.stat()
        os.utime(plan_file, (st.st_atime, session.baseline_mtime + 5))
        return session

    monkeypatch.setattr(route, "open_session", drifting_open)
    resp = await authed.patch(INTAKE, json={"status": "in_progress"})
    assert resp.status_code == 409
    assert resp.json()["error"] == "drift"
    assert plan_file.read_text().endswith("# edited elsewhere\n")
    assert _plan(project).epics[0].milestones[0].status.value == "not_started"


async def test_stale_etag_is_409_drift(authed: httpx.AsyncClient, project: Path) -> None:
    etag = (await authed.get("/api/milestones")).json()["etag"]
    plan_file = MilestoneStore(project).file_path
    st = plan_file.stat()
    os.utime(plan_file, (st.st_atime, st.st_mtime + 5))  # another writer saved
    before = plan_file.read_bytes()
    resp = await authed.patch(INTAKE, json={"status": "in_progress", "etag": etag})
    assert resp.status_code == 409
    assert resp.json()["error"] == "drift"
    assert plan_file.read_bytes() == before
    via_header = await authed.patch(
        INTAKE, json={"status": "in_progress"}, headers={"If-Match": etag}
    )
    assert via_header.status_code == 409
    fresh = (await authed.get("/api/milestones")).json()["etag"]
    ok = await authed.patch(INTAKE, json={"status": "in_progress", "etag": fresh})
    assert ok.status_code == 200


async def test_blocker_round_trip(
    authed: httpx.AsyncClient, project: Path, events: list[tuple[str, dict[str, Any]]]
) -> None:
    resp = await authed.post(
        f"{BLUEPRINT}/blockers", json={"description": "Waiting on legal", "owner": "Dana"}
    )
    assert resp.status_code == 201, resp.text
    blocker = resp.json()["blocker"]
    assert blocker["description"] == "Waiting on legal (owner: Dana)"
    assert resp.json()["milestone_status"] == "blocked"
    plan = (await authed.get("/api/milestones")).json()
    assert [b["id"] for b in plan["summary"]["active_blockers"]] == [blocker["id"]]
    assert _ms(plan, "design-blueprint")["blockers"][0]["id"] == blocker["id"]
    assert (
        "blocker.added",
        {"epic_id": EPIC, "milestone_id": "design-blueprint", "blocker_id": blocker["id"]},
    ) in events

    url = f"{BLUEPRINT}/blockers/{blocker['id']}"
    resolved = await authed.request("DELETE", url, json={"resolution": "legal signed"})
    assert resolved.status_code == 200, resolved.text
    assert resolved.json()["blocker"]["resolved_at"] is not None
    assert resolved.json()["summary"]["active_blockers"] == []
    plan = (await authed.get("/api/milestones")).json()
    assert plan["summary"]["active_blockers"] == []
    kept = _ms(plan, "design-blueprint")["blockers"][0]
    assert "legal signed" in kept["description"]
    assert any(e[0] == "blocker.resolved" for e in events)

    again = await authed.delete(url)
    assert again.status_code == 409
    assert again.json()["error"] == "already_resolved"


async def test_resolve_unknown_or_foreign_blocker_is_404(authed: httpx.AsyncClient) -> None:
    made = await authed.post(f"{BLUEPRINT}/blockers", json={"description": "x"})
    bid = made.json()["blocker"]["id"]
    assert (await authed.delete(f"{INTAKE}/blockers/{bid}")).status_code == 404
    assert (await authed.delete(f"{BLUEPRINT}/blockers/nope")).json()["error"] == "unknown_ref"


async def test_invalid_status_is_422(authed: httpx.AsyncClient) -> None:
    resp = await authed.patch(INTAKE, json={"status": "done"})
    assert resp.status_code == 422
    assert resp.json()["error"] == "invalid_status"


async def test_unknown_ids_are_404(authed: httpx.AsyncClient) -> None:
    resp = await authed.patch(f"/api/milestones/{EPIC}/nope", json={"status": "in_progress"})
    assert resp.status_code == 404
    assert resp.json()["error"] == "unknown_ref"
    resp = await authed.post(
        "/api/milestones/nope/intake-discovery/blockers", json={"description": "x"}
    )
    assert resp.status_code == 404


async def test_not_initialised_is_404(tmp_path: Path) -> None:
    root = tmp_path / "empty"
    root.mkdir()
    async with _authed_client(root, tmp_path) as client:
        resp = await client.patch(INTAKE, json={"status": "in_progress"})
        assert resp.status_code == 404
        assert resp.json()["error"] == "not_initialized"
        resp = await client.post(f"{INTAKE}/blockers", json={"description": "x"})
        assert resp.status_code == 404
    assert list(root.iterdir()) == []


async def test_mutations_without_cookie_are_401(project: Path, tmp_path: Path) -> None:
    app = create_app(project, token=TOKEN, port=PORT, static_dir=tmp_path / "static")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=BASE) as c:
        assert (await c.patch(INTAKE, json={"status": "in_progress"})).status_code == 401
        assert (await c.post(f"{INTAKE}/blockers", json={"description": "x"})).status_code == 401
        assert (await c.delete(f"{INTAKE}/blockers/x")).status_code == 401
    assert _plan(project).epics[0].milestones[0].status.value == "not_started"


# -- MAE-205: Mark complete has no discovery side effects ---------------------

SYNTHESIS_WITH_SCOPE = """# Intake synthesis: Ledgerly CSV export

## Summary

Finance wants expense reports exported to CSV.

## Scope IN / OUT

**Constraints**

Exports must run inside the existing Ledgerly deployment.

**Not mentioned \u2260 excluded**

Anything the brief does not mention is still open.
"""


async def test_mark_intake_complete_creates_no_epics_or_dashboard(
    authed: httpx.AsyncClient, project: Path
) -> None:
    """Why: UAT qa-003 D-5; Mark complete on Intake generated
    docs/intake/epics.md from the synthesis scope section, added junk work
    epics ("Constraints", "Not mentioned != excluded") and wrote dashboard.html.
    What: PATCH complete -> 200; the plan keeps its one epic, no epics doc, no
    dashboard.html; overall moves by exactly Intake's weight (0 -> 10) and the
    summary's weights agree with it.
    Test: this test.
    """
    (project / "requirements").mkdir()
    (project / "requirements" / "brief.md").write_text("Export expense reports to CSV.")
    intake_dir = project / "docs" / "intake"
    intake_dir.mkdir(parents=True)
    (intake_dir / "synthesis-2026-12-01.md").write_text(SYNTHESIS_WITH_SCOPE, encoding="utf-8")
    before = _plan(project).summary.overall_completion

    resp = await authed.patch(INTAKE, json={"status": "completed"})

    assert resp.status_code == 200, resp.text
    plan = _plan(project)
    assert [e.id for e in plan.epics] == [EPIC]
    assert not (intake_dir / "epics.md").exists()
    assert not (project / "dashboard.html").exists()
    assert before == 0
    summary = resp.json()["summary"]
    assert summary["overall_completion"] == plan.summary.overall_completion == 10
    assert (summary["completed_weight"], summary["total_weight"]) == (10, 100)


async def test_mark_complete_ignores_an_existing_epics_doc(
    authed: httpx.AsyncClient, project: Path
) -> None:
    """Why/What: even a real epic breakdown is not expanded into work epics by
    the console's Mark complete; that stays an explicit operator action.
    Test: this test."""
    (project / "requirements").mkdir()
    (project / "requirements" / "brief.md").write_text("x")
    _write_synthesis(project)
    (project / "docs" / "intake" / "epics.md").write_text("### E1 \u2014 Audit Capture\n")

    resp = await authed.patch(INTAKE, json={"status": "completed"})

    assert resp.status_code == 200, resp.text
    assert [e.id for e in _plan(project).epics] == [EPIC]
    assert not (project / "dashboard.html").exists()


# -- MAE-228: an unreadable plan never takes the console down ------------------


def _corrupt_plan(root: Path) -> bytes:
    """What D-22's research step did: blockers without description/epic_id."""
    import yaml

    path = MilestoneStore(root).file_path
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    raw["epics"][0]["milestones"][2]["blockers"] = [{"id": "b1", "title": "unclear"}]
    path.write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")
    return path.read_bytes()


async def test_get_has_no_warnings_for_a_clean_plan(
    authed: httpx.AsyncClient, project: Path
) -> None:
    body = (await authed.get("/api/milestones")).json()
    assert body["warnings"] == []


async def test_corrupt_plan_serves_the_last_good_one_with_a_warning(
    authed: httpx.AsyncClient, project: Path
) -> None:
    good = (await authed.get("/api/milestones")).json()
    _corrupt_plan(project)
    resp = await authed.get("/api/milestones")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    (warning,) = body["warnings"]
    assert warning.startswith("plan_unreadable: ")
    assert "description" in warning
    assert [m["id"] for m in body["epics"][0]["milestones"]] == [
        m["id"] for m in good["epics"][0]["milestones"]
    ]
    # Launch reads the plan too: it no longer answers 500.
    assert (await authed.get("/api/prompts")).status_code == 200


async def test_restore_puts_the_last_good_plan_back(
    authed: httpx.AsyncClient, project: Path, events: list[tuple[str, dict[str, Any]]]
) -> None:
    store = MilestoneStore(project)
    good = store.backup_path.read_bytes()
    bad = _corrupt_plan(project)
    resp = await authed.post("/api/milestones/restore")
    assert resp.status_code == 200, resp.text
    assert resp.json()["warnings"] == []
    assert store.file_path.read_bytes() == good
    (copy,) = store.open_maestro_dir.glob("milestones.yaml.unreadable-*")
    assert copy.read_bytes() == bad
    assert (await authed.get("/api/milestones")).json()["warnings"] == []
    assert ("milestone.updated", {"restored": True}) in events


async def test_restore_of_a_readable_plan_is_409(authed: httpx.AsyncClient, project: Path) -> None:
    before = MilestoneStore(project).file_path.read_bytes()
    resp = await authed.post("/api/milestones/restore")
    assert resp.status_code == 409
    assert resp.json()["error"] == "plan_readable"
    assert MilestoneStore(project).file_path.read_bytes() == before


async def test_corrupt_plan_without_backup_is_500_and_restore_404(
    authed: httpx.AsyncClient, project: Path
) -> None:
    MilestoneStore(project).backup_path.unlink()
    _corrupt_plan(project)
    resp = await authed.get("/api/milestones")
    assert resp.status_code == 500
    assert resp.json()["error"] == "plan_unreadable"
    restore = await authed.post("/api/milestones/restore")
    assert restore.status_code == 404
    assert restore.json()["error"] == "no_backup"


async def test_restore_without_a_plan_is_404(authed: httpx.AsyncClient, project: Path) -> None:
    store = MilestoneStore(project)
    store.file_path.unlink()
    resp = await authed.post("/api/milestones/restore")
    assert resp.status_code == 404
    assert resp.json()["error"] == "not_initialized"


async def test_edits_are_refused_while_the_plan_is_unreadable(
    authed: httpx.AsyncClient, project: Path
) -> None:
    """Code review I5: an edit on the last good plan would silently replace
    the unreadable file; the board must restore first."""
    bad = _corrupt_plan(project)
    resp = await authed.patch(INTAKE, json={"status": "in_progress"})
    assert resp.status_code == 409
    assert resp.json()["error"] == "plan_unreadable"
    assert "restore" in resp.json()["detail"].lower()
    blocker = await authed.post(f"{INTAKE}/blockers", json={"description": "x"})
    assert blocker.status_code == 409
    assert MilestoneStore(project).file_path.read_bytes() == bad


# --- e2.1 S5 (MAE-242, MAE-275; DN-e2.1-2) ----------------------------------------

CRITERIA = [
    "Data/API contracts frozen and signed off",
    "UX/template/spec artifacts approved",
    "Jira stories with BDD acceptance criteria created",
]
CRITERION = f"{BLUEPRINT}/criteria"


async def test_get_names_the_prompt_producing_each_missing_artifact(
    authed: httpx.AsyncClient,
) -> None:
    # MAE-242/AC1: producers come from the playbook's artifact_target, matched
    # against each missing glob with detector.match_artifact.
    body = (await authed.get("/api/milestones")).json()
    check = _ms(body, "design-blueprint")["artifact_check"]
    assert check["producers"] == {
        "docs/blueprint*.md": ["design-001"],
        "docs/*spec*.md": ["design-003"],
        "docs/*contract*.md": ["design-001"],
    }
    assert set(check["producers"]) == set(check["required_missing"])
    # requirements/* is the client's brief: no prompt writes it.
    assert _ms(body, "intake-discovery")["artifact_check"]["producers"]["requirements/*"] == []


async def test_board_parses_the_playbook_once(
    authed: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Review M3: one GET with several milestones missing artifacts parses the
    # playbook once, and an unchanged playbook is not parsed again.
    from open_maestro.milestones import playbook

    route._PRODUCERS_CACHE.clear()
    calls: list[Path] = []
    real = playbook.load_playbook

    def counting(project_path: Path, plan: Any = None) -> Any:
        calls.append(project_path)
        return real(project_path, plan=plan)

    monkeypatch.setattr(route, "load_playbook", counting)
    body = (await authed.get("/api/milestones")).json()
    missing = [
        m for e in body["epics"] for m in e["milestones"] if m["artifact_check"]["required_missing"]
    ]
    assert len(missing) >= 2
    assert len(calls) == 1
    assert (await authed.get("/api/milestones")).json()["epics"] == body["epics"]
    assert len(calls) == 1


async def test_get_serves_exit_criteria_met_none_ticked_by_default(
    authed: httpx.AsyncClient,
) -> None:
    blueprint = _ms((await authed.get("/api/milestones")).json(), "design-blueprint")
    assert blueprint["exit_criteria"] == CRITERIA
    assert blueprint["exit_criteria_met"] == []


async def test_criterion_round_trip_with_the_plan_etag(
    authed: httpx.AsyncClient, project: Path, events: list[tuple[str, dict[str, Any]]]
) -> None:
    # MAE-275/AC2: ticked with the plan ETag, stored, survives a reload.
    etag = (await authed.get("/api/milestones")).json()["etag"]
    resp = await authed.patch(
        CRITERION, json={"criterion": CRITERIA[2], "met": True}, headers={"If-Match": etag}
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["milestone"]["exit_criteria_met"] == [CRITERIA[2]]
    assert resp.headers["etag"] == body["etag"] != etag
    assert _plan(project).get_milestone(EPIC, "design-blueprint").exit_criteria_met == [CRITERIA[2]]
    after = (await authed.get("/api/milestones")).json()
    assert _ms(after, "design-blueprint")["exit_criteria_met"] == [CRITERIA[2]]
    assert after["etag"] == body["etag"]
    assert (
        "milestone.updated",
        {"epic_id": EPIC, "milestone_id": "design-blueprint", "criterion": CRITERIA[2]},
    ) in events
    # Untick with the etag in the body (the second spelling).
    resp = await authed.patch(
        CRITERION, json={"criterion": CRITERIA[2], "met": False, "etag": body["etag"]}
    )
    assert resp.status_code == 200, resp.text
    assert _plan(project).get_milestone(EPIC, "design-blueprint").exit_criteria_met == []


async def test_criterion_with_a_stale_etag_is_409_drift_and_writes_nothing(
    authed: httpx.AsyncClient, project: Path
) -> None:
    plan_file = MilestoneStore(project).file_path
    before = plan_file.read_bytes()
    header = await authed.patch(
        CRITERION, json={"criterion": CRITERIA[0], "met": True}, headers={"If-Match": '"1.0"'}
    )
    in_body = await authed.patch(
        CRITERION, json={"criterion": CRITERIA[0], "met": True, "etag": '"1.0"'}
    )
    for resp in (header, in_body):
        assert resp.status_code == 409
        assert resp.json()["error"] == "drift"
    assert plan_file.read_bytes() == before


async def test_criterion_unknown_is_422_and_unknown_milestone_404(
    authed: httpx.AsyncClient,
) -> None:
    resp = await authed.patch(CRITERION, json={"criterion": "Not a criterion", "met": True})
    assert resp.status_code == 422
    assert resp.json()["error"] == "unknown_criterion"
    resp = await authed.patch(
        f"/api/milestones/{EPIC}/nope/criteria", json={"criterion": CRITERIA[0], "met": True}
    )
    assert resp.status_code == 404
    assert resp.json()["error"] == "unknown_ref"


async def test_force_without_a_reason_is_422_reason_required(
    authed: httpx.AsyncClient, project: Path
) -> None:
    # MAE-242/AC2: a force-complete requires a reason and records it on the plan.
    for body in (
        {"status": "completed", "force": True},
        {"status": "completed", "force": True, "reason": "   "},
    ):
        resp = await authed.patch(BLUEPRINT, json=body)
        assert resp.status_code == 422
        assert resp.json()["error"] == "reason_required"
    assert _plan(project).get_milestone(EPIC, "design-blueprint").status.value == "not_started"
    resp = await authed.patch(
        BLUEPRINT, json={"status": "completed", "force": True, "reason": "OQ-4 deferred"}
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["milestone"]["notes"].endswith("force-completed: OQ-4 deferred")
    assert (
        _plan(project)
        .get_milestone(EPIC, "design-blueprint")
        .notes.endswith("force-completed: OQ-4 deferred")
    )


async def test_criterion_and_reason_are_capped_and_the_reason_redacted(
    authed: httpx.AsyncClient, project: Path
) -> None:
    """Why: MAE-282 (V3-03): a 60 KB criterion was echoed whole by 422
    ``unknown_criterion``, and a force reason was stored uncapped and raw.
    What: criterion over 1000 chars / reason over 500 -> 422 invalid_request;
    an unknown 1000-char criterion -> unknown_criterion echoing at most 100
    of its chars; a reason holding a key is stored redacted. Test: this test."""
    long_criterion = await authed.patch(CRITERION, json={"criterion": "C" * 1001, "met": True})
    long_reason = await authed.patch(
        BLUEPRINT, json={"status": "completed", "force": True, "reason": "R" * 501}
    )
    for resp in (long_criterion, long_reason):
        assert (resp.status_code, resp.json()["error"]) == (422, "invalid_request")
    unknown = await authed.patch(CRITERION, json={"criterion": "C" * 1000, "met": True})
    assert (unknown.status_code, unknown.json()["error"]) == (422, "unknown_criterion")
    assert "C" * 100 in unknown.text and "C" * 101 not in unknown.text
    key = "sk-" + "ant-api03-" + "Z" * 40
    resp = await authed.patch(
        BLUEPRINT, json={"status": "completed", "force": True, "reason": f"pasted {key}"}
    )
    assert resp.status_code == 200, resp.text
    notes = _plan(project).get_milestone(EPIC, "design-blueprint").notes
    assert key not in notes and "force-completed: pasted [REDACTED]" in notes


async def test_completing_with_one_of_three_ticked_records_the_note(
    authed: httpx.AsyncClient, project: Path
) -> None:
    # MAE-275/AC1: the sheet's ticks travel with the completion in one write.
    resp = await authed.patch(
        BLUEPRINT,
        json={
            "status": "completed",
            "force": True,
            "reason": "demo",
            "exit_criteria_met": [CRITERIA[2]],
        },
    )
    assert resp.status_code == 200, resp.text
    ms = _plan(project).get_milestone(EPIC, "design-blueprint")
    assert ms.exit_criteria_met == [CRITERIA[2]]
    assert "completed with 2 of 3 exit criteria unverified" in ms.notes
    assert resp.json()["milestone"]["notes"] == ms.notes
    unknown = await authed.patch(
        INTAKE, json={"status": "completed", "exit_criteria_met": ["Not a criterion"]}
    )
    assert unknown.status_code == 422
    assert unknown.json()["error"] == "unknown_criterion"


async def test_older_plan_completed_milestone_reads_unticked(
    authed: httpx.AsyncClient, project: Path
) -> None:
    # MAE-275/AC3 through the API: no exit_criteria_met key -> [] (shown "not verified").
    import yaml

    store = MilestoneStore(project)
    raw = yaml.safe_load(store.file_path.read_text())
    for ms in raw["epics"][0]["milestones"]:
        ms.pop("exit_criteria_met", None)
        if ms["id"] == "intake-discovery":
            ms["status"] = "completed"
    store.file_path.write_text(yaml.safe_dump(raw))
    intake = _ms((await authed.get("/api/milestones")).json(), "intake-discovery")
    assert intake["status"] == "completed"
    assert intake["exit_criteria_met"] == []


async def test_recompleting_with_force_needs_no_reason_and_adds_no_note(
    authed: httpx.AsyncClient, project: Path
) -> None:
    # Review fix: an already-completed milestone records nothing new, so no reason.
    first = await authed.patch(
        BLUEPRINT, json={"status": "completed", "force": True, "reason": "first"}
    )
    assert first.status_code == 200, first.text
    notes = _plan(project).get_milestone(EPIC, "design-blueprint").notes
    again = await authed.patch(BLUEPRINT, json={"status": "completed", "force": True})
    assert again.status_code == 200, again.text
    assert _plan(project).get_milestone(EPIC, "design-blueprint").notes == notes
