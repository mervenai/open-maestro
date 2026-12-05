"""The depth-1 follow-up queue and its source run (e2.1 S3: MAE-194, MAE-272/AC2).

Characterization first (build plan §3 delivery rule): the queue and the
record ``amend`` as they behaved before S3, pinned so S3 changes only what it
means to. Then MAE-194: cancelling a source drops the rulings queued behind it
and restores the Inbox batch; and MAE-272/AC2: a follow-up cancelled before it
starts leaves the source record unchanged.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("sse_starlette")

from ui_console_support import (  # noqa: E402
    RULINGS_TURN,
    console_client,
    init_project,
    slow_turn,
    wait_for,
    write_script,
)

from open_maestro.awaiting_input import (  # noqa: E402
    AwaitedQuestion,
    AwaitingInputBatch,
    load,
    marker_path,
    write,
)
from open_maestro.events.bus import EventBus  # noqa: E402
from open_maestro.turns.models import TurnRequest  # noqa: E402
from open_maestro.turns.records import (  # noqa: E402
    RunNotTerminal,
    RunRecord,
    RunRecordStore,
    RunStatus,
)


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Why/What: initialised project; design-001 is slow (stays running) so
    rulings can be queued behind it. Test: fixture."""
    init_project(tmp_path)
    monkeypatch.setenv(
        "OPEN_MAESTRO_SCRIPT",
        str(write_script(tmp_path, [slow_turn("design-001", seconds=30), RULINGS_TURN])),
    )
    monkeypatch.delenv("OPEN_MAESTRO_SCRIPT_FAST", raising=False)
    return tmp_path


def _source_request() -> TurnRequest:
    return TurnRequest(
        text="x",
        prompt_id="design-001",
        input_answers={"focus": "claims"},
        runtime="scripted",
        chain=False,
        surface="ui",
    )


def _rulings() -> TurnRequest:
    return TurnRequest(text="rulings", synthesized=True, chain=False, surface="ui")


def _batch() -> AwaitingInputBatch:
    return AwaitingInputBatch(
        source="design-001 kickoff",
        questions=[
            AwaitedQuestion(id="OQ-1", question="Question 1?"),
            AwaitedQuestion(id="OQ-2", question="Question 2?"),
        ],
    )


# -- characterization (behaviour before S3, kept) ------------------------------


async def test_char_cancelling_the_queued_follow_up_drops_it(project: Path) -> None:
    """Why: characterization: ``cancel`` on the queued id drops the queue and
    the source runs on. What: cancel(queued) is True; once the source is
    cancelled too, no follow-up record exists. Test: this test."""
    async with console_client(project) as (_client, app):
        manager = app.state.runs
        source = manager.start(_source_request())
        follow = manager.queue_follow_up(_rulings(), behind=source)
        assert manager.cancel(follow) is True
        assert manager.cancel(follow) is False
        await wait_for(lambda: RunRecordStore(project).get(source) is not None)
        assert manager.cancel(source) is True
        await manager.wait_idle(timeout=10)
    ids = {r.id for r in RunRecordStore(project).list_recent()}
    assert ids == {source}


async def test_char_queue_refuses_a_second_follow_up(project: Path) -> None:
    """Why: characterization: the queue is depth 1 (design §7.8).
    What: a second queue_follow_up behind the same run raises RunInProgress.
    Test: this test."""
    from open_maestro.ui.runs import RunInProgress

    async with console_client(project) as (_client, app):
        manager = app.state.runs
        source = manager.start(_source_request())
        manager.queue_follow_up(_rulings(), behind=source)
        with pytest.raises(RunInProgress):
            manager.queue_follow_up(_rulings(), behind=source)
        await wait_for(lambda: RunRecordStore(project).get(source) is not None)
        manager.cancel(source)
        await manager.wait_idle(timeout=10)


def test_char_amend_accepts_awaiting_input_and_refuses_running(tmp_path: Path) -> None:
    """Why: characterization: DN-e2.1-5 relies on ``amend`` accepting an
    ``awaiting_input`` record (TERMINAL_STATUSES) and refusing a running one.
    What: amend of an awaiting record writes; of a running record raises.
    Test: this test."""
    store = RunRecordStore(tmp_path)
    started = datetime(2026, 12, 6, 9, 0, tzinfo=UTC)
    store.finalize(RunRecord(id="A", started=started, status=RunStatus.AWAITING_INPUT, awaiting=2))
    store.open(RunRecord(id="B", started=started))
    record, _ = store.amend("A", lambda r: setattr(r, "awaiting", 0))
    assert record.awaiting == 0 and store.get("A").awaiting == 0  # type: ignore[union-attr]
    with pytest.raises(RunNotTerminal):
        store.amend("B", lambda r: None)


# -- MAE-194 and MAE-272/AC2 ---------------------------------------------------


async def _rulings_queued_behind_a_running_source(
    client: Any, app: Any, project: Path
) -> tuple[str, str, str]:
    """Why/What: the source runs (slow), writes its batch mid-run, and the
    lead's rulings are posted -> they queue behind it and the marker clears.
    Returns (source, follow-up, batch id). Test: helper."""
    manager = app.state.runs
    source = manager.start(_source_request())
    await wait_for(lambda: RunRecordStore(project).get(source) is not None)
    write(project, _batch())
    batch = (await client.get("/api/awaiting-input")).json()["batch"]
    assert batch["source_run_id"] == source
    resp = await client.post(
        "/api/awaiting-input", json={"batch_id": batch["id"], "answers": {"1": "REST"}}
    )
    assert resp.status_code == 202, resp.text
    assert manager._queued is not None and manager._queued.run_id == resp.json()["run_id"]
    assert not marker_path(project).exists()
    return source, resp.json()["run_id"], batch["id"]


async def test_cancelling_the_source_drops_its_follow_up_and_restores_the_batch(
    project: Path,
) -> None:
    """Why: MAE-194/AC1: a follow-up must not start against a run the operator
    cancelled, and the questions must come back to the Inbox.
    What: rulings queued behind a running source; cancel the source -> the
    follow-up never starts (no record), the marker is back with the same
    batch id and source, ``awaiting.updated {count: 2, source_run_id}`` is
    emitted, and the source record is cancelled with no answered_* fields
    (MAE-272/AC2). Test: this test."""
    seen: list[tuple[str, dict[str, Any]]] = []

    def on_event(event: str, payload: dict[str, Any]) -> None:
        if event == "awaiting.updated":
            seen.append((event, payload))

    EventBus().on("*", on_event)
    try:
        async with console_client(project) as (client, app):
            source, follow, batch_id = await _rulings_queued_behind_a_running_source(
                client, app, project
            )
            resp = await client.post(f"/api/runs/{source}/cancel")
            assert resp.status_code == 202
            await app.state.runs.wait_idle(timeout=10)
            await wait_for(lambda: seen)
            restored = (await client.get("/api/awaiting-input")).json()["batch"]
    finally:
        EventBus().off("*", on_event)

    assert restored["id"] == batch_id
    assert restored["source_run_id"] == source
    assert [q["register_id"] for q in restored["questions"]] == ["OQ-1", "OQ-2"]
    assert seen == [("awaiting.updated", {"count": 2, "source_run_id": source})]
    store = RunRecordStore(project)
    assert store.get(follow) is None
    record = store.get(source)
    assert record is not None and record.status is RunStatus.CANCELLED
    assert (record.answered_by, record.answered_at, record.answered_count) == (None, None, 0)


async def test_cancelling_the_queued_follow_up_restores_the_batch(project: Path) -> None:
    """Why: MAE-272/AC2: a follow-up cancelled before it starts amends nothing
    and gives the questions back.
    What: cancel the queued follow-up's id -> 202, batch restored (same id),
    the source keeps running and, once cancelled, carries no answered_*.
    Test: this test."""
    async with console_client(project) as (client, app):
        source, follow, batch_id = await _rulings_queued_behind_a_running_source(
            client, app, project
        )
        assert (await client.post(f"/api/runs/{follow}/cancel")).status_code == 202
        batch = load(project)
        assert batch is not None and batch.created_at == batch_id
        assert app.state.runs.active_run_id == source
        await client.post(f"/api/runs/{source}/cancel")
        await app.state.runs.wait_idle(timeout=10)
    record = RunRecordStore(project).get(source)
    assert record is not None and record.answered_by is None
    assert RunRecordStore(project).get(follow) is None


async def test_a_newer_marker_is_not_overwritten(project: Path) -> None:
    """Why: restoring must never clobber questions written after the rulings.
    What: a different marker exists when the source is cancelled -> it stays.
    Test: this test."""
    async with console_client(project) as (client, app):
        source, _follow, _batch_id = await _rulings_queued_behind_a_running_source(
            client, app, project
        )
        write(project, AwaitingInputBatch(source="newer", questions=[AwaitedQuestion(id="N-1")]))
        await client.post(f"/api/runs/{source}/cancel")
        await app.state.runs.wait_idle(timeout=10)
    batch = load(project)
    assert batch is not None and batch.source == "newer"


async def test_a_started_follow_up_cancelled_before_its_record_opens_restores_the_batch(
    project: Path,
) -> None:
    """Why: review finding 3: a rulings follow-up started at once (source
    ended) and cancelled before ``started`` neither amends the source nor
    may lose the rulings' batch.
    What: answering follow-up started and cancelled in the same tick -> the
    batch is back, ``awaiting.updated`` emitted, the follow-up ends cancelled.
    Test: this test."""
    from open_maestro.ui.runs import Answering

    seen: list[dict[str, Any]] = []

    def on_event(event: str, payload: dict[str, Any]) -> None:
        if event == "awaiting.updated":
            seen.append(payload)

    EventBus().on("*", on_event)
    try:
        async with console_client(project) as (_client, app):
            manager = app.state.runs
            write(project, _batch())
            batch = load(project)
            assert batch is not None
            marker_path(project).unlink()
            follow = manager.start(_rulings(), answering=Answering(batch, "SRC"))
            assert manager.cancel(follow) is True
            await manager.wait_idle(timeout=10)
    finally:
        EventBus().off("*", on_event)
    restored = load(project)
    assert restored is not None and restored.created_at == batch.created_at
    assert seen == [{"count": 2, "source_run_id": "SRC"}]
    # A cancel before the task runs is deferred until the record opens, so
    # the follow-up still ends as a cancelled record (RunManager contract).
    record = RunRecordStore(project).get(follow)
    assert record is not None and record.status is RunStatus.CANCELLED


async def test_a_refused_follow_up_restores_the_batch(project: Path) -> None:
    """Why: review finding 3: ``TurnService.run`` refuses a turn whose lock
    another process took (no record, ``started`` never runs).
    What: a live foreign lock; the follow-up's turn is refused -> the batch
    is back. Test: this test."""
    import os as _os

    from open_maestro.turns.lock import LockHolder, RunLock
    from open_maestro.ui.runs import Answering

    async with console_client(project) as (_client, app):
        manager = app.state.runs
        write(project, _batch())
        batch = load(project)
        assert batch is not None
        marker_path(project).unlink()
        follow = manager.start(_rulings(), answering=Answering(batch, "SRC"))
        # Taken by "another process" after the pre-check, before the turn's acquire.
        RunLock(project).path.write_text(
            LockHolder(_os.getppid(), "repl", "OTHER", "2026-12-06T09:00:00Z").to_json()
        )
        await manager.wait_idle(timeout=10)
        RunLock(project).path.unlink()
    restored = load(project)
    assert restored is not None and restored.created_at == batch.created_at
    assert RunRecordStore(project).get(follow) is None
