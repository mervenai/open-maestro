"""Timestamps under non-UTC zones (e2.1 S4: MAE-273, MAE-253; DN-e2.1-3).

Rule: every timestamp Maestro writes is aware UTC ISO-8601 with ``Z``; a stored
naive value written before the rule is read per file: local time for the
GateLedger, prompt history, milestone plan and awaiting batch; UTC for run
records. Each test runs under two zones with different UTC offsets (and
hemispheres), so a naive value read the wrong way is hours off. Only the
standard library checks the output, so the tests also pin the old behaviour
(step 0: they failed on ``main`` at 487cd84).
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import yaml

from open_maestro import awaiting_input
from open_maestro.awaiting_input import AwaitedQuestion, AwaitingInputBatch
from open_maestro.milestones import mutations
from open_maestro.milestones.prompt_history import (
    PromptHistoryStore,
    PromptRunHistory,
    format_run_indicator,
)
from open_maestro.milestones.store import MilestoneStore
from open_maestro.review import gate as gate_mod
from open_maestro.review.listing import gate_status
from open_maestro.turns.records import RunRecord
from open_maestro.ui.init import initialize_project

pytestmark = pytest.mark.skipif(not hasattr(time, "tzset"), reason="needs time.tzset")

ZONES = ["Pacific/Auckland", "America/Los_Angeles"]
#: A naive value as the old writers stored it (local wall time, no zone).
NAIVE = "2026-12-03T09:44:00"


@pytest.fixture(params=ZONES)
def tz(request: pytest.FixtureRequest, pin_tz: Callable[[str], None]) -> str:
    """Why/What: runs the test under each zone in ZONES (restored after). Test: fixture."""
    pin_tz(request.param)
    return str(request.param)


def as_local(naive: str) -> datetime:
    """Why/What: the instant a naive value names when read as local time. Test: helper."""
    return datetime.fromisoformat(naive).astimezone()


def z_time(value: object) -> datetime:
    """Why/What: asserts *value* is an aware UTC ``...Z`` string and parses it. Test: helper."""
    assert isinstance(value, str) and value.endswith("Z"), value
    parsed = datetime.fromisoformat(value)
    assert parsed.utcoffset() == timedelta(0), value
    return parsed


def near_now(value: object) -> bool:
    return abs((z_time(value) - datetime.now(UTC)).total_seconds()) < 60


@pytest.fixture
def project(tmp_path: Path) -> Path:
    initialize_project(tmp_path)
    return tmp_path


# -- MAE-273/AC1, MAE-253/AC1: what Maestro writes ---------------------------------


def test_gate_ledger_rows_are_utc_z(tz: str, tmp_path: Path) -> None:
    """MAE-253/AC1: all four ``GateLedger`` writers (record, record_counts,
    record_skip, carry) stamp ``at`` as UTC ``Z``."""
    old = tmp_path / "old.md"
    old.write_text("# Spec\n", encoding="utf-8")
    ledger = gate_mod.GateLedger(tmp_path / "gates")
    ledger.record(old, "blind-reader", "RESULT correct=10 reconciles=0 blocking=0\n")
    ledger.record_counts(old, "fidelity", {"blockers": 0, "contradictions": 0, "weakened": 0})
    ledger.record_skip(old, "quote-context", "no companion document")
    rows = ledger.history_sha(gate_mod.sha(old))
    assert len(rows) == 3 and all(near_now(row["at"]) for row in rows)
    new = tmp_path / "new.md"
    new.write_text("# Spec\n\nv2\n", encoding="utf-8")
    ledger.carry(old, new, {"changed": 1, "blockers": 0, "should_fix": 0})
    carried = ledger.history_sha(gate_mod.sha(new))
    assert len(carried) == 3 and all(near_now(row["at"]) for row in carried)


def test_prompt_history_writes_utc_z(tz: str, project: Path) -> None:
    store = PromptHistoryStore(project)
    history = PromptRunHistory()
    history.record("e1", "intake", "intake-001", "Kick-off")
    store.save(history)
    raw = yaml.safe_load(store.file_path.read_text(encoding="utf-8"))
    assert near_now(raw["runs"][0]["last_run_at"])


def test_milestone_plan_writes_utc_z(tz: str, project: Path) -> None:
    session = mutations.open_session(project)
    epic = session.plan.epics[0]
    mutations.add_blocker(session, epic.id, epic.milestones[0].id, "Waiting on access")
    mutations.commit(session)
    store = MilestoneStore(project)
    raw = yaml.safe_load(store.file_path.read_text(encoding="utf-8"))
    assert near_now(raw["last_updated"])
    [blocker] = [b for m in raw["epics"][0]["milestones"] for b in m.get("blockers", [])]
    assert near_now(blocker["created_at"])
    # MAE-234's outside-edit record: kept as a UTC instant too.
    store.file_path.write_text(store.file_path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    store.save(store.load(create_if_missing=False))
    state = json.loads(store.state_path.read_text(encoding="utf-8"))
    assert near_now(state["external_edit"]["detected_at"])


def test_resolving_a_blocker_writes_utc_z_and_keeps_the_local_day(tz: str, project: Path) -> None:
    session = mutations.open_session(project)
    epic = session.plan.epics[0]
    added = mutations.add_blocker(session, epic.id, epic.milestones[0].id, "Waiting")
    done = mutations.resolve_blocker(session, added["blocker_id"], "Granted", "2026-12-03")
    assert done["resolved_at"] == "2026-12-03"
    mutations.commit(session)
    raw = yaml.safe_load(MilestoneStore(project).file_path.read_text(encoding="utf-8"))
    [blocker] = [b for m in raw["epics"][0]["milestones"] for b in m.get("blockers", [])]
    assert z_time(blocker["resolved_at"]) == as_local("2026-12-03T00:00:00")


def test_awaiting_batch_writes_utc_z(tz: str, project: Path) -> None:
    batch = AwaitingInputBatch(
        source="design-001", questions=[AwaitedQuestion(id="q1", question="?")]
    )
    path = awaiting_input.write(project, batch)
    assert near_now(yaml.safe_load(path.read_text(encoding="utf-8"))["created_at"])


# -- MAE-273/AC2: what was stored before -------------------------------------------


def _naive_plan(project: Path) -> None:
    store = MilestoneStore(project)
    raw = yaml.safe_load(store.file_path.read_text(encoding="utf-8"))
    raw["last_updated"] = NAIVE
    raw["epics"][0]["milestones"][0]["blockers"] = [
        {
            "id": "2026-12-01T10:00:00.000001",
            "description": "Waiting on access",
            "epic_id": raw["epics"][0]["id"],
            "milestone_id": raw["epics"][0]["milestones"][0]["id"],
            "created_at": NAIVE,
            "resolved_at": None,
        }
    ]
    store.file_path.write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")


def test_naive_plan_times_read_as_local(tz: str, project: Path) -> None:
    _naive_plan(project)
    plan = MilestoneStore(project).load(create_if_missing=False)
    sent = plan.model_dump(mode="json")
    assert z_time(sent["last_updated"]) == as_local(NAIVE)
    [blocker] = sent["summary"]["active_blockers"]
    assert z_time(blocker["created_at"]) == as_local(NAIVE)
    session = mutations.open_session(project)
    [row] = mutations.active_blockers(session)
    assert row["created_at"] == as_local(NAIVE).date().isoformat()


def test_naive_prompt_history_reads_as_local(tz: str, project: Path) -> None:
    from open_maestro.ui.routes.prompts import _history

    store = PromptHistoryStore(project)
    store.file_path.write_text(
        yaml.safe_dump(
            {
                "schema_version": "1.0",
                "runs": [
                    {
                        "epic_id": "e1",
                        "milestone_id": "intake",
                        "prompt_id": "intake-001",
                        "prompt_title": "Kick-off",
                        "last_run_at": NAIVE,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    history = store.load()
    sent = _history(history, None, "e1", "intake", "intake-001")
    assert sent is not None and z_time(sent["last_run_at"]) == as_local(NAIVE)
    # The REPL's "[Ran ...]" label stays in local wall time.
    record = history.get("e1", "intake", "intake-001")
    assert format_run_indicator(record) == " [Ran 2026-12-03 09:44]"


def test_naive_ledger_rows_read_as_local(tz: str, tmp_path: Path) -> None:
    doc = tmp_path / "docs" / "spec.md"
    doc.parent.mkdir()
    doc.write_text("# Spec\n", encoding="utf-8")
    store = gate_mod.default_store(tmp_path)
    store.mkdir(parents=True)
    counts = {"correct": 10, "reconciles": 0, "blocking": 0}
    row = {"gate": "blind-reader", "result": "pass", "counts": counts, "at": NAIVE}
    (store / f"{gate_mod.sha(doc)}.json").write_text(json.dumps([row]), encoding="utf-8")
    status = gate_status(tmp_path, "docs/spec.md")
    [persona] = [r for r in status["rows"] if r["gate"] == "persona:blind-reader"]
    assert z_time(persona["at"]) == as_local(NAIVE)


def test_naive_run_record_times_read_as_utc(tz: str) -> None:
    record = RunRecord(id="01JE1A9R6K2TX5HB8N3VD0QZ7K", surface="ui", prompt="x", agent="a")  # type: ignore[arg-type]
    record.started = datetime.fromisoformat(NAIVE)
    again = RunRecord.model_validate(record.model_dump(mode="json"))
    assert again.started == datetime.fromisoformat(NAIVE).replace(tzinfo=UTC)
    assert z_time(again.model_dump(mode="json")["started"]) == again.started


def test_pending_naive_awaiting_marker_survives_the_upgrade(tz: str, project: Path) -> None:
    """The batch id is the marker's ``created_at`` as stored: an old naive
    marker keeps its id (no rewrite), so an open Inbox still answers it."""
    path = awaiting_input.marker_path(project)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        yaml.safe_dump(
            {
                "source": "design-001",
                "created_at": NAIVE,
                "questions": [{"id": "q1", "question": "Which region?"}],
            }
        ),
        encoding="utf-8",
    )
    batch = awaiting_input.load(project)
    assert batch is not None and batch.created_at == NAIVE
