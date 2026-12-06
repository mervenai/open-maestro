"""The Inbox: awaiting-input batches and rulings follow-ups (MAE-127, design §7.8)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("sse_starlette")

from ui_console_support import (  # noqa: E402
    DESIGN_LAUNCH,
    RULINGS_TURN,
    assert_holder_started_iso,
    console_client,
    console_context,
    design_turn,
    init_project,
    slow_turn,
    wait_for,
    wait_run_done,
    write_script,
)

from open_maestro.awaiting_input import marker_path  # noqa: E402
from open_maestro.events.bus import EventBus  # noqa: E402


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Why/What: initialised project + FAST 2-turn script (design-001, rulings)."""
    init_project(tmp_path)
    monkeypatch.setenv(
        "OPEN_MAESTRO_SCRIPT", str(write_script(tmp_path, [design_turn(), RULINGS_TURN]))
    )
    monkeypatch.setenv("OPEN_MAESTRO_SCRIPT_FAST", "1")
    return tmp_path


async def test_rulings_start_follow_up_in_same_session(project: Path) -> None:
    """Why: the demo's step 7: rule on one question, defer the other, and the
    agent continues in the same backend session (MAE-127).
    What: a scripted turn writes 2 questions -> GET lists them (ids "1","2",
    register ids OQ-1/OQ-2, source run); POST with one DEFER -> 202 follow-up,
    marker cleared, follow-up record has the same session_id, synthesized
    prompt carries the ruling and the DECLINED line. Test: this test."""
    seen: list[tuple[str, dict[str, Any]]] = []

    def on_awaiting(event: str, payload: dict[str, Any]) -> None:
        if event.startswith("awaiting."):
            seen.append((event, payload))

    EventBus().on("*", on_awaiting)
    try:
        await _rule_one_defer_one(project, seen)
    finally:
        EventBus().off("*", on_awaiting)


async def _rule_one_defer_one(project: Path, seen: list[tuple[str, dict[str, Any]]]) -> None:
    async with console_client(project) as (client, app):
        source = (await client.post("/api/runs", json=DESIGN_LAUNCH)).json()["run_id"]
        first = await wait_run_done(client, app, source)
        assert first["status"] == "awaiting_input"
        # The Inbox badge updates live (PR #51 contract).
        assert seen == [("awaiting.updated", {"count": 2, "source_run_id": source})]

        batch = (await client.get("/api/awaiting-input")).json()["batch"]
        assert batch["source_run_id"] == source
        assert [q["id"] for q in batch["questions"]] == ["1", "2"]
        assert [q["register_id"] for q in batch["questions"]] == ["OQ-1", "OQ-2"]
        assert batch["questions"][0]["prompt"] == "Question 1?"
        assert batch["questions"][0]["recommendation"] == "Recommend 1."
        assert batch["questions"][0]["blocks"] == "contract sign-off"

        resp = await client.post(
            "/api/awaiting-input",
            json={"batch_id": batch["id"], "answers": {"1": "Use REST.", "2": "DEFER"}},
        )
        assert resp.status_code == 202, resp.text
        follow = resp.json()["run_id"]
        assert not marker_path(project).exists()
        assert seen[1] == ("awaiting.cleared", {"batch_id": batch["id"]})
        second = await wait_run_done(client, app, follow)
        assert (await client.get("/api/awaiting-input")).json() == {"batch": None}

    assert second["status"] == "completed"
    assert second["session_id"] == first["session_id"] is not None
    assert second["result_text"].startswith("Rulings recorded.")
    assert "OQ-1 [lead] Question 1? → Use REST." in second["prompt"]
    assert "OQ-2 [lead] Question 2? → DECLINED to rule" in second["prompt"]


async def test_no_batch_stale_batch_and_unknown_question(project: Path) -> None:
    """What: no marker -> GET null, POST 404 no_batch; wrong batch_id -> 409
    stale_batch (marker kept); unknown question -> 422. Test: this test."""
    async with console_client(project) as (client, app):
        assert (await client.get("/api/awaiting-input")).json() == {"batch": None}
        resp = await client.post("/api/awaiting-input", json={"batch_id": "x", "answers": {}})
        assert resp.status_code == 404 and resp.json()["error"] == "no_batch"

        run_id = (await client.post("/api/runs", json=DESIGN_LAUNCH)).json()["run_id"]
        await wait_run_done(client, app, run_id)
        batch = (await client.get("/api/awaiting-input")).json()["batch"]
        stale = await client.post("/api/awaiting-input", json={"batch_id": "old", "answers": {}})
        assert stale.status_code == 409 and stale.json()["error"] == "stale_batch"
        unknown = await client.post(
            "/api/awaiting-input", json={"batch_id": batch["id"], "answers": {"9": "x"}}
        )
        assert unknown.status_code == 422 and unknown.json()["error"] == "unknown_question"
        assert marker_path(project).exists()


async def test_rulings_refused_while_another_run_is_active(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Why: rulings must not run beside an unrelated active run (design §7.8).
    What: batch from a finished run; a slow free-form run is active -> 409
    run_in_progress and the marker stays. Test: this test."""
    async with console_client(project) as (client, app):
        run_id = (await client.post("/api/runs", json=DESIGN_LAUNCH)).json()["run_id"]
        await wait_run_done(client, app, run_id)
        batch = (await client.get("/api/awaiting-input")).json()["batch"]

        monkeypatch.setenv("OPEN_MAESTRO_SCRIPT", str(write_script(project, [slow_turn("ask")])))
        monkeypatch.delenv("OPEN_MAESTRO_SCRIPT_FAST")
        busy = (await client.post("/api/runs", json={"text": "slow", "chain": False})).json()[
            "run_id"
        ]
        await wait_for(lambda: app.state.runs.active_run_id == busy)
        resp = await client.post(
            "/api/awaiting-input", json={"batch_id": batch["id"], "answers": {"1": "ok"}}
        )
        assert resp.status_code == 409 and resp.json()["error"] == "run_in_progress"
        assert_holder_started_iso(resp.json())
        assert marker_path(project).exists()
        await client.post(f"/api/runs/{busy}/cancel")
        await app.state.runs.wait_idle(timeout=10)


async def test_rulings_queue_behind_their_own_source_run(project: Path) -> None:
    """Why: the depth-1 queue: rulings posted while the asking run is still
    finishing wait for it instead of bouncing (design §7.8).
    What: queue_follow_up behind the active source run -> the follow-up starts
    after it ends, in the same session. Test: this test."""
    from open_maestro.turns.models import TurnRequest

    async with console_client(project) as (client, app):
        manager = app.state.runs
        source = manager.start(
            TurnRequest(
                text="x",
                prompt_id="design-001",
                input_answers={"focus": "claims"},
                runtime="scripted",
                chain=False,
                surface="ui",
            )
        )
        follow = manager.queue_follow_up(
            TurnRequest(text="rulings", synthesized=True, chain=False, surface="ui"), behind=source
        )
        await manager.wait_idle(timeout=15)
        runs = {r["id"]: r for r in (await client.get("/api/runs")).json()["runs"]}
    assert set(runs) == {source, follow}
    assert runs[source]["status"] == "awaiting_input"
    # (status stays awaiting_input: this test bypasses the route that clears the marker)
    assert runs[follow]["result_excerpt"].startswith("Rulings recorded.")
    assert runs[follow]["runtime"] == "scripted"
    assert runs[follow]["session_id"] == runs[source]["session_id"] is not None
    assert runs[follow]["started"] >= runs[source]["ended"]


async def test_queued_follow_up_resumes_on_the_source_runtime(project: Path) -> None:
    """Why: a follow-up queued while its source run is still finishing must use
    the runtime that run ended on (resume needs it), not the one known when the
    rulings were posted (code review finding 6).
    What: no console default runtime; source pinned to scripted; the queued
    follow-up (runtime unset) runs on scripted in the same session.
    Test: this test."""
    from open_maestro.turns.models import TurnRequest

    ctx = console_context(project)
    ctx.default_runtime = None
    async with console_client(project, ctx) as (client, app):
        manager = app.state.runs
        source = manager.start(
            TurnRequest(
                text="x",
                prompt_id="design-001",
                input_answers={"focus": "claims"},
                runtime="scripted",
                chain=False,
            )
        )
        follow = manager.queue_follow_up(
            TurnRequest(text="rulings", synthesized=True, chain=False, surface="ui"), behind=source
        )
        await manager.wait_idle(timeout=15)
        runs = {r["id"]: r for r in (await client.get("/api/runs")).json()["runs"]}
    assert runs[follow]["runtime"] == "scripted"
    assert runs[follow]["session_id"] == runs[source]["session_id"]


async def test_source_is_amended_when_its_follow_up_starts(project: Path) -> None:
    """Why: MAE-272/AC1 (DN-e2.1-5): after the rulings follow-up starts, the
    source must stop reading "awaiting input" (Run detail, Runs, Gates).
    What: at the follow-up's ``run.started`` the source record already reads
    completed, awaiting 0, answered_by = the follow-up, answered_count 2 and an
    aware answered_at; GET /api/runs lists the same. Test: this test."""
    from open_maestro.turns.records import RunRecordStore

    at_start: list[Any] = []
    holder: dict[str, str] = {}

    def on_started(event: str, payload: dict[str, Any]) -> None:
        if event == "run.started" and payload.get("run_id") == holder.get("follow"):
            at_start.append(RunRecordStore(project).get(holder["source"]))

    EventBus().on("*", on_started)
    try:
        async with console_client(project) as (client, app):
            source = (await client.post("/api/runs", json=DESIGN_LAUNCH)).json()["run_id"]
            holder["source"] = source
            await wait_run_done(client, app, source)
            batch = (await client.get("/api/awaiting-input")).json()["batch"]
            # The follow-up id is known only from the 202, after the task is
            # created; its run.started cannot fire before the next await.
            resp = await client.post(
                "/api/awaiting-input",
                json={"batch_id": batch["id"], "answers": {"1": "REST", "2": "DEFER"}},
            )
            holder["follow"] = resp.json()["run_id"]
            await wait_run_done(client, app, holder["follow"])
            listed = {r["id"]: r for r in (await client.get("/api/runs")).json()["runs"]}
            detail = (await client.get(f"/api/runs/{source}")).json()
    finally:
        EventBus().off("*", on_started)

    assert len(at_start) == 1 and at_start[0] is not None
    amended = at_start[0]
    assert str(amended.status) == "completed" and amended.awaiting == 0
    assert amended.answered_by == holder["follow"] and amended.answered_count == 2
    assert amended.answered_at is not None and amended.answered_at.tzinfo is not None
    for view in (listed[source], detail):
        assert view["status"] == "completed" and view["awaiting"] == 0
        assert view["answered_by"] == holder["follow"] and view["answered_count"] == 2
        assert view["answered_at"].endswith("Z")


# -- e3 S4 (MAE-295/AC1, DN-e3.6): Inbox follow-ups count under the source ----


async def test_rulings_follow_up_inherits_the_source_milestone(project: Path) -> None:
    """Why: MAE-295/AC1: answering a playbook run's questions in the Inbox is
    still that milestone's work; the route resolves the source run before it
    builds the request.
    What: design-001 asks 2 questions; rulings -> the follow-up record carries
    the source's epic/milestone and ``attributed_from``; the amended source
    (answered_by) keeps its own. Test: this test."""
    async with console_client(project) as (client, app):
        source = (await client.post("/api/runs", json=DESIGN_LAUNCH)).json()["run_id"]
        first = await wait_run_done(client, app, source)
        batch = (await client.get("/api/awaiting-input")).json()["batch"]
        resp = await client.post(
            "/api/awaiting-input",
            json={"batch_id": batch["id"], "answers": {"1": "REST", "2": "DEFER"}},
        )
        follow = await wait_run_done(client, app, resp.json()["run_id"])
        amended = (await client.get(f"/api/runs/{source}")).json()
    assert first["milestone_id"] is not None
    assert (follow["epic_id"], follow["milestone_id"]) == (first["epic_id"], first["milestone_id"])
    assert follow["attributed_from"] == source
    assert amended["answered_by"] == follow["id"]
    assert (amended["epic_id"], amended["milestone_id"]) == (
        first["epic_id"],
        first["milestone_id"],
    )
    assert amended["attributed_from"] is None


async def test_rulings_without_a_source_record_stay_unattributed(project: Path) -> None:
    """Why: MAE-295/AC1: a batch with no source record (a REPL-sourced batch
    whose run this console cannot read) is not guessed onto a milestone.
    What: a marker written outside any run, no run records -> the follow-up
    has no epic/milestone and no ``attributed_from``. Test: this test."""
    marker = marker_path(project)
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(
        "source: analyst\nquestions:\n  - id: Q1\n    question: Ship on Friday?\n",
        encoding="utf-8",
    )
    async with console_client(project) as (client, app):
        batch = (await client.get("/api/awaiting-input")).json()["batch"]
        assert batch["source_run_id"] is None
        resp = await client.post(
            "/api/awaiting-input", json={"batch_id": batch["id"], "answers": {"1": "Yes."}}
        )
        assert resp.status_code == 202, resp.text
        follow = await wait_run_done(client, app, resp.json()["run_id"])
    assert (follow["epic_id"], follow["milestone_id"], follow["attributed_from"]) == (
        None,
        None,
        None,
    )
