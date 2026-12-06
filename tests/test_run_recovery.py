"""Orphaned run records are finalised at console start (e2.1 S3, MAE-192, H-4).

Records, locks and ``.ndjson`` sidecars are written by hand here, as a
``kill -9``-ed console leaves them: a ``running`` record, a ``run.lock`` whose
pid is dead, and whatever ``run.usage``/``runtime.usage`` lines (e2.1 S2) the
run managed to log.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from open_maestro.timeutil import utc_now
from open_maestro.turns import recovery
from open_maestro.turns.lock import LockHolder, RunLock
from open_maestro.turns.records import (
    REVIEW_GRACE,
    RunRecord,
    RunRecordStore,
    RunStatus,
    TokenUsage,
)
from open_maestro.turns.recovery import (
    PROCESS_DIED,
    read_ndjson,
    recovered_end,
    usage_from_events,
)

T0 = datetime(2026, 12, 6, 9, 0, tzinfo=UTC)
#: Recovery's clock: a recovered ``ended`` is clamped to now (MAE-280), and the
#: logs below are dated around T0 whatever the real date.
NOW = T0 + timedelta(days=1)


@pytest.fixture(autouse=True)
def _recovery_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """Why/What: pins ``turns.recovery``'s now to NOW. Test: fixture."""
    monkeypatch.setattr(recovery, "utc_now", lambda: NOW)


def _dead_pid() -> int:
    """Why/What: the pid of a child that has exited and been reaped. Test: helper."""
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait()
    return child.pid


def _lock(root: Path, pid: int, run_id: str) -> Path:
    path = RunLock(root).path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(LockHolder(pid, "ui", run_id, "2026-12-06T09:00:00+00:00").to_json())
    return path


def _running(root: Path, run_id: str, status: RunStatus = RunStatus.RUNNING) -> RunRecordStore:
    store = RunRecordStore(root)
    store.open(RunRecord(id=run_id, started=T0, surface="ui", prompt_id="design-001"))
    if status is not RunStatus.RUNNING:
        record = store.get(run_id)
        assert record is not None
        record.status = status
        store._write(record)
    return store


def _ndjson(root: Path, run_id: str, lines: list[dict[str, Any]]) -> None:
    path = RunRecordStore(root).path(run_id, ".ndjson")
    path.parent.mkdir(parents=True, exist_ok=True)
    body = "".join(json.dumps({"run_id": run_id, **line}) + "\n" for line in lines)
    path.write_text(body, encoding="utf-8")


def test_dead_pid_record_is_failed_with_usage_from_run_usage(tmp_path: Path) -> None:
    """Why: MAE-192/AC1 and H-4: a ``kill -9``-ed run is finalised, keeping its spend.
    What: running record + dead-pid lock + hand-written run.usage lines ->
    failed, ``process died``, ended = last ts, tokens/cost = the last frame,
    usage_partial; the stale lock is removed. Test: this test."""
    store = _running(tmp_path, "R1")
    lock_path = _lock(tmp_path, _dead_pid(), "R1")
    _ndjson(
        tmp_path,
        "R1",
        [
            {"event": "run.started", "ts": "2026-12-06T09:00:01+00:00"},
            {
                "event": "run.usage",
                "tokens_in": 1000,
                "tokens_out": 50,
                "cost": None,
                "cost_partial": True,
                "ts": "2026-12-06T09:00:05+00:00",
            },
            {
                "event": "run.usage",
                "tokens_in": 2400,
                "tokens_out": 180,
                "cost": 0.012,
                "cost_partial": True,
                "ts": "2026-12-06T09:00:09+00:00",
            },
            {"event": "runtime.text", "delta": "x", "ts": "2026-12-06T09:00:12+00:00"},
        ],
    )

    recovered = store.recover_orphans(RunLock(tmp_path))

    assert [r.id for r in recovered] == ["R1"]
    record = store.get("R1")
    assert record is not None
    assert record.status is RunStatus.FAILED
    assert record.error == PROCESS_DIED == "process died"
    assert record.ended == datetime(2026, 12, 6, 9, 0, 12, tzinfo=UTC)
    assert record.tokens == TokenUsage(input=2400, output=180)
    assert record.cost == 0.012
    assert record.usage_partial is True
    assert not lock_path.exists()


def test_live_holder_is_untouched_and_others_are_recovered(tmp_path: Path) -> None:
    """Why: the critic's risk: recovery must never finalise a live REPL run.
    What: the lock names R-live with this (live) pid -> R-live stays running and
    the lock stays; R-dead (running, not the holder) and R-queued -> failed;
    terminal records keep their status. Test: this test."""
    store = _running(tmp_path, "R-live")
    _running(tmp_path, "R-dead")
    _running(tmp_path, "R-queued", RunStatus.QUEUED)
    store.finalize(RunRecord(id="R-done", started=T0, status=RunStatus.COMPLETED))
    store.finalize(RunRecord(id="R-ask", started=T0, status=RunStatus.AWAITING_INPUT, awaiting=2))
    lock_path = _lock(tmp_path, os.getpid(), "R-live")

    recovered = store.recover_orphans(RunLock(tmp_path))

    assert sorted(r.id for r in recovered) == ["R-dead", "R-queued"]
    status = {r.id: r.status for r in store.list_recent(limit=10)}
    assert status == {
        "R-live": RunStatus.RUNNING,
        "R-dead": RunStatus.FAILED,
        "R-queued": RunStatus.FAILED,
        "R-done": RunStatus.COMPLETED,
        "R-ask": RunStatus.AWAITING_INPUT,
    }
    assert lock_path.exists()


def test_runtime_usage_lines_are_summed_per_call(tmp_path: Path) -> None:
    """Why: H-4: with no ``run.usage`` frame the per-call estimates still count.
    What: two calls' runtime.usage lines (growing) -> each call's latest
    summed; cost null (estimates carry none). Test: this test."""
    store = _running(tmp_path, "R2")
    _ndjson(
        tmp_path,
        "R2",
        [
            {"event": "runtime.usage", "call_id": "a", "input_tokens": 10, "output_tokens": 2},
            {"event": "runtime.usage", "call_id": "a", "input_tokens": 10, "output_tokens": 9},
            {"event": "runtime.usage", "call_id": "b", "input_tokens": 30, "output_tokens": 4},
        ],
    )
    store.recover_orphans(RunLock(tmp_path))
    record = store.get("R2")
    assert record is not None
    assert record.tokens == TokenUsage(input=40, output=13)
    assert record.cost is None and record.usage_partial is True


def test_no_usage_lines_leave_tokens_null_and_partial(tmp_path: Path) -> None:
    """Why: H-4: unknown spend is null, never zero, and flagged partial.
    What: no sidecar at all -> tokens null, cost null, usage_partial, ended =
    started; no lock file is fine. Test: this test."""
    store = _running(tmp_path, "R3")
    store.recover_orphans(RunLock(tmp_path))
    record = store.get("R3")
    assert record is not None
    assert record.status is RunStatus.FAILED
    assert record.tokens is None and record.cost is None
    assert record.usage_partial is True
    assert record.ended == T0


def test_a_torn_last_line_is_skipped(tmp_path: Path) -> None:
    """Why: the writer may die mid-line. What: a half JSON line is ignored and
    the earlier frame still counts. Test: this test."""
    _ndjson(tmp_path, "R4", [{"event": "run.usage", "tokens_in": 5, "tokens_out": 1, "cost": 0.1}])
    path = RunRecordStore(tmp_path).path("R4", ".ndjson")
    with path.open("a", encoding="utf-8") as handle:
        handle.write('{"event": "run.usage", "tokens_in": 9')
    usage = usage_from_events(path)
    assert (usage.tokens_in, usage.tokens_out, usage.cost) == (5, 1, 0.1)


async def test_console_start_recovers_the_orphan(tmp_path: Path) -> None:
    """Why: OQ-e2.1-4: recovery runs at console start (ui/bootstrap.py).
    What: build_console_context on a project with an orphan -> the record is
    failed before the console serves. Test: this test."""
    from ui_console_support import init_project

    from open_maestro.cli import _build_parser
    from open_maestro.ui.bootstrap import build_console_context

    init_project(tmp_path)
    store = _running(tmp_path, "R5")
    _lock(tmp_path, _dead_pid(), "R5")
    agents = tmp_path.parent / f"{tmp_path.name}-agents"
    args = _build_parser().parse_args(
        ["--ui", "--skip-sync", "--no-memory", "--agents-dir", str(agents)]
    )
    await build_console_context(args, tmp_path)
    record = store.get("R5")
    assert record is not None and record.status is RunStatus.FAILED


@pytest.mark.parametrize("status", [RunStatus.RUNNING])
def test_recovery_never_raises_on_an_unreadable_record(tmp_path: Path, status: RunStatus) -> None:
    """Why: one corrupt file must not stop the others being recovered.
    What: garbage YAML beside an orphan -> the orphan is recovered. Test: this test."""
    store = _running(tmp_path, "R6", status)
    (store.runs_dir / "junk.yaml").write_text(":\n- [", encoding="utf-8")
    assert [r.id for r in store.recover_orphans(RunLock(tmp_path))] == ["R6"]


def test_a_run_that_takes_the_lock_during_recovery_is_left_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Why: review finding 2: the holder must be read per record, not once
    before the scan, or a run that starts meanwhile is marked failed.
    What: reclaim_stale sees no holder; by the time R7 is read, a live process
    (this one) holds the lock for R7 -> R7 stays running. Test: this test."""
    store = _running(tmp_path, "R7")
    monkeypatch.setattr(RunLock, "reclaim_stale", lambda self: None)
    _lock(tmp_path, os.getpid(), "R7")
    assert store.recover_orphans(RunLock(tmp_path)) == []
    record = store.get("R7")
    assert record is not None and record.status is RunStatus.RUNNING


def _review(root: Path, run_id: str, started: datetime) -> RunRecordStore:
    store = RunRecordStore(root)
    store.open(RunRecord(id=run_id, started=started, surface="cli-review"))
    return store


def test_a_fresh_review_record_is_left_alone(tmp_path: Path) -> None:
    """Why: critique HIGH 1: ``maestro --review`` holds no run lock, so a
    console started during a review must not fail it.
    What: a running cli-review record started a minute ago, no lock ->
    untouched. Test: this test."""
    store = _review(tmp_path, "REV-NEW", utc_now() - timedelta(minutes=1))
    assert store.recover_orphans(RunLock(tmp_path)) == []
    record = store.get("REV-NEW")
    assert record is not None and record.status is RunStatus.RUNNING


def test_an_old_review_record_is_recovered(tmp_path: Path) -> None:
    """Why: a review whose process died must not stay running forever.
    What: a running cli-review record older than REVIEW_GRACE -> failed,
    ``process died``. Test: this test."""
    store = _review(tmp_path, "REV-OLD", utc_now() - REVIEW_GRACE - timedelta(minutes=1))
    assert [r.id for r in store.recover_orphans(RunLock(tmp_path))] == ["REV-OLD"]
    record = store.get("REV-OLD")
    assert record is not None and record.status is RunStatus.FAILED
    assert record.error == PROCESS_DIED


def test_a_run_that_finishes_during_recovery_is_left_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Why: critique MEDIUM: a run finishing between the load and the holder
    check releases the lock, so the holder check alone would fail it.
    What: the holder read finalises R8 as completed (as its own process
    would) and returns no holder -> R8 stays completed, nothing recovered.
    Test: this test."""
    store = _running(tmp_path, "R8")

    def finish_then_release(self: RunLock) -> None:
        store.finalize(RunRecord(id="R8", started=T0, status=RunStatus.COMPLETED))
        return None

    monkeypatch.setattr(RunLock, "holder", finish_then_release)
    assert store.recover_orphans(RunLock(tmp_path)) == []
    record = store.get("R8")
    assert record is not None and record.status is RunStatus.COMPLETED


def test_estimates_after_the_last_frame_still_count(tmp_path: Path) -> None:
    """Why: critique LOW: a call that reported estimates after the last
    ``run.usage`` frame was dropped; both are lower bounds, so take the max.
    What: call a 80/5, then frame 100/10, then call b 50/40 -> per field
    max(frame, sum) = 130/45; the frame's cost kept. Test: this test."""
    _ndjson(
        tmp_path,
        "R9",
        [
            {"event": "runtime.usage", "call_id": "a", "input_tokens": 80, "output_tokens": 5},
            {"event": "run.usage", "tokens_in": 100, "tokens_out": 10, "cost": 0.5},
            {"event": "runtime.usage", "call_id": "b", "input_tokens": 50, "output_tokens": 40},
        ],
    )
    usage = usage_from_events(RunRecordStore(tmp_path).path("R9", ".ndjson"))
    assert (usage.tokens_in, usage.tokens_out, usage.cost) == (130, 45, 0.5)


def test_one_bad_sidecar_does_not_stop_the_others(tmp_path: Path) -> None:
    """Why: MAE-280 (V3-01): an out-of-range ``ts`` raised inside
    ``recover_orphans`` and every later orphan stayed "Running" (probe 6 A).
    What: R-a and R-c with ordinary logs, R-b's with ``9999-12-31T23:59:59-05:00``
    -> all three recovered (R-b ends at its start). Test: this test."""
    store = _running(tmp_path, "R-a")
    _running(tmp_path, "R-b")
    _running(tmp_path, "R-c")
    _ndjson(tmp_path, "R-a", [{"event": "x", "ts": "2026-12-06T09:01:00+00:00"}])
    _ndjson(tmp_path, "R-b", [{"event": "x", "ts": "9999-12-31T23:59:59-05:00"}])
    _ndjson(tmp_path, "R-c", [{"event": "x", "ts": "2026-12-06T09:02:00+00:00"}])
    assert [r.id for r in store.recover_orphans(RunLock(tmp_path))] == ["R-a", "R-b", "R-c"]
    record = store.get("R-b")
    assert record is not None and record.status is RunStatus.FAILED and record.ended == T0


def test_a_record_that_fails_to_recover_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Why: MAE-280 (V3-01): any failure on one record (not only a bad time)
    must not stop the scan. What: usage_from_events raises for R-b only ->
    R-a and R-c recovered, R-b left running for the next console start.
    Test: this test."""
    from open_maestro.turns import records as records_module

    store = _running(tmp_path, "R-a")
    _running(tmp_path, "R-b")
    _running(tmp_path, "R-c")
    real = records_module.usage_from_events

    def flaky(path: Path) -> Any:
        if path.stem == "R-b":
            raise OverflowError("date value out of range")
        return real(path)

    monkeypatch.setattr(records_module, "usage_from_events", flaky)
    assert [r.id for r in store.recover_orphans(RunLock(tmp_path))] == ["R-a", "R-c"]
    record = store.get("R-b")
    assert record is not None and record.status is RunStatus.RUNNING


@pytest.mark.parametrize(
    ("ts", "ended"),
    [
        ("2999-01-01T00:00:00Z", NOW),
        ("1970-01-01T00:00:00Z", T0),
        ("2026-12-06T09:00:30Z", datetime(2026, 12, 6, 9, 0, 30, tzinfo=UTC)),
    ],
)
def test_recovered_end_is_clamped_to_started_and_now(
    tmp_path: Path, ts: str, ended: datetime
) -> None:
    """Why: MAE-280 (V3-01): a crafted log made a dead run end in 2999, or
    before it started (probe 6 B). What: ended = the last ts clamped to
    [started, now]. Test: this test."""
    store = _running(tmp_path, "R7")
    _ndjson(tmp_path, "R7", [{"event": "x", "ts": ts}])
    store.recover_orphans(RunLock(tmp_path))
    record = store.get("R7")
    assert record is not None and record.ended == ended


def test_recovered_end_clamps_a_future_start() -> None:
    """Why: a record whose own start is in the future must not end there.
    What: started 2999 with no/any last ts -> about now. Test: this test."""
    future = datetime(2999, 1, 1, tzinfo=UTC)
    for last in (None, datetime(2999, 6, 1, tzinfo=UTC)):
        assert recovered_end(last, future) == recovery.utc_now()


@pytest.mark.parametrize("cost", ["Infinity", "-Infinity", "NaN", "-1e9", "true"])
def test_only_a_finite_non_negative_cost_is_recovered(tmp_path: Path, cost: str) -> None:
    """Why: MAE-280 (V3-01): ``cost: Infinity`` or a negative cost was kept
    (probe 6 B). What: such a run.usage cost -> None; tokens still recovered.
    Test: this test."""
    path = RunRecordStore(tmp_path).path("R8", ".ndjson")
    path.parent.mkdir(parents=True, exist_ok=True)
    line = f'{{"event": "run.usage", "tokens_in": 5, "tokens_out": 1, "cost": {cost}}}\n'
    path.write_text(line, encoding="utf-8")
    usage = usage_from_events(path)
    assert (usage.tokens_in, usage.cost) == (5, None)


def _log(tmp_path: Path, *lines: bytes) -> Path:
    path = tmp_path / "x.ndjson"
    path.write_bytes(b"".join(lines))
    return path


def test_sidecar_lines_over_the_line_cap_are_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Why: MAE-280 (V3-04): a sidecar was read whole (200 MB -> 447 MB RSS).
    What: line cap 64 bytes: a line of exactly 64 bytes is read, a longer one
    (also without a newline at the end) is skipped without reading it into
    memory, and the lines after it still count. Test: this test."""
    monkeypatch.setattr(recovery, "NDJSON_LINE_MAX", 64)
    fits = b'{"event": "a", "pad": "' + b"x" * 39 + b'"}'
    assert len(fits) == 64
    long = b'{"event": "b", "pad": "' + b"y" * 500 + b'"}'
    path = _log(tmp_path, fits + b"\n", long + b"\n", b'{"event": "c"}\n', long)
    assert [i["event"] for i in read_ndjson(path)] == ["a", "c"]


def test_sidecar_reading_stops_at_the_total_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Why: MAE-280 (V3-04): a huge log of short lines must not be read
    whole either. What: total cap 100 bytes, 30-byte lines -> the first three
    read, then a warning naming the file; a file within the cap gives no
    warning. Test: this test."""
    monkeypatch.setattr(recovery, "NDJSON_TOTAL_MAX", 100)
    line = b'{"event": "e", "n": "123456"}\n'
    assert len(line) == 30
    path = _log(tmp_path, *[line] * 10)
    with caplog.at_level("WARNING"):
        assert len(list(read_ndjson(path))) == 3
    assert "x.ndjson" in caplog.text
    caplog.clear()
    with caplog.at_level("WARNING"):
        assert len(list(read_ndjson(_log(tmp_path, line, line)))) == 2
    assert caplog.text == ""


def test_sidecar_read_can_keep_only_some_events(tmp_path: Path) -> None:
    """Why: MAE-280 (V3-04): the follow-up seed needs only ``tool.call`` lines.
    What: events={"tool.call"} -> only those items; a missing file -> none.
    Test: this test."""
    path = _log(tmp_path, b'{"event": "tool.call"}\n', b'{"event": "x"}\n', b"[1]\n")
    assert list(read_ndjson(path, events={"tool.call"})) == [{"event": "tool.call"}]
    assert list(read_ndjson(tmp_path / "missing.ndjson")) == []
