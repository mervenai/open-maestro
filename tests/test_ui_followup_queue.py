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
)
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
