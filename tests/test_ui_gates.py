"""Post-hoc critic-gate decisions and the merged gate view (e2 B1.3, MAE-132/AC3).

Build plan ``docs/build-plan-e2-gates-review.md`` §3.1 row B1.3 and DN-e2-4;
spec ``docs/spec-critic-blocking.md`` §5.2 (``critic.decision``), §5.3
(``decisions[]``, terminal runs only, gates view merge).
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import yaml

pytest.importorskip("fastapi")
pytest.importorskip("sse_starlette")

from ui_console_support import (  # noqa: E402
    DESIGN_LAUNCH,
    console_client,
    design_turn,
    init_project,
    wait_for,
    wait_run_done,
    write_script,
)

from open_maestro.events.context import run_id as run_id_var  # noqa: E402
from open_maestro.review import gate as gate_mod  # noqa: E402
from open_maestro.turns.critic_gates import CriticDecision, CriticGate  # noqa: E402
from open_maestro.turns.records import (  # noqa: E402
    RunNotFound,
    RunNotTerminal,
    RunRecord,
    RunRecordStore,
    RunStatus,
)
from open_maestro.ui.contract import (  # noqa: E402
    CriticDecisionEvent,
    CriticDecisionResult,
    GateDocList,
    GateStatus,
    PersonaReport,
)

SPEC = "docs/spec-claims.md"

BLOCK_GATE: dict[str, Any] = {
    "n": 1,
    "verdict": "BLOCK",
    "critic": "code-critic",
    "scope": "chain",
    "mode": "advisory",
    "step": 1,
    "total": 2,
    "step_agent": "engineer",
    "files": ["src/app.py", SPEC],
    "findings": [{"loc": "src/app.py:9", "text": "HIGH — unchecked input"}],
}
WARN_GATE: dict[str, Any] = {**BLOCK_GATE, "n": 2, "verdict": "WARN", "step": 2}


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """Why/What: the initialised fixture project (cwd). Test: fixture."""
    init_project(tmp_path)
    return tmp_path


def seed(
    root: Path,
    run_id: str = "01SEEDRUN",
    *,
    status: RunStatus = RunStatus.COMPLETED,
    surface: str = "repl",
    gates: list[dict[str, Any]] | None = None,
    ended: datetime | None = None,
) -> RunRecord:
    """Why/What: a record as a REPL/CLI/UI run leaves it: opened ``running``,
    then finalized with ``status`` unless that is ``running``/``queued``."""
    store = RunRecordStore(root)
    record = RunRecord(
        id=run_id,
        surface=surface,  # type: ignore[arg-type]
        prompt="build it",
        critic_verdict="BLOCK",
        critic_gates=[CriticGate.model_validate(g) for g in (gates or [BLOCK_GATE, WARN_GATE])],
    )
    if ended is not None:
        record.started = ended - timedelta(minutes=5)
    store.open(record)
    record.ended = ended
    if status not in (RunStatus.RUNNING, RunStatus.QUEUED):
        record.status = status
        store.finalize(record)
    elif status is RunStatus.QUEUED:
        record.status = status
        store._write(record)
    return record


def decide_url(run_id: str, n: int) -> str:
    return f"/api/runs/{run_id}/critic-gates/{n}/decision"


def ndjson(root: Path, run_id: str) -> list[dict[str, Any]]:
    path = RunRecordStore(root).path(run_id, ".ndjson")
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


# -- the decision endpoint ------------------------------------------------------


async def test_acknowledge_a_warn_gate_records_event_and_sse(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Plan row B1.3: acknowledge a WARN; ``critic.decision`` in ``.ndjson`` and
    on SSE. The run is a real console run (scripted ``chain.critic_gate``,
    ending ``awaiting_input``, which counts as terminal)."""
    path = write_script(project, [design_turn(critic_gate=True)])
    monkeypatch.setenv("OPEN_MAESTRO_SCRIPT", str(path))
    monkeypatch.setenv("OPEN_MAESTRO_SCRIPT_FAST", "1")
    async with console_client(project) as (client, app):
        run_id = (await client.post("/api/runs", json=DESIGN_LAUNCH)).json()["run_id"]
        record = await wait_run_done(client, app, run_id)
        assert record["status"] == "awaiting_input"
        assert [g["decisions"] for g in record["critic_gates"]] == [[]]
        before = app.state.feed.last_seq

        resp = await client.post(decide_url(run_id, 1), json={"decision": "acknowledged"})

        assert resp.status_code == 200, resp.text
        CriticDecisionResult.model_validate(resp.json())
        gate = resp.json()["gate"]
        assert (gate["n"], gate["verdict"]) == (1, "WARN")
        (decision,) = gate["decisions"]
        assert {k: decision[k] for k in ("decision", "decided_by", "note", "surface")} == {
            "decision": "acknowledged",
            "decided_by": "operator",
            "note": None,
            "surface": "ui",
        }
        assert datetime.fromisoformat(decision["at"]).tzinfo is not None
        # Persisted on the record: who, when, note (MAE-132/AC3).
        again = (await client.get(f"/api/runs/{run_id}")).json()
        assert again["critic_gates"][0]["decisions"] == [decision]
        assert again["status"] == "awaiting_input"
        # The run's log ends with the decision event, as served by /events.
        expected = {
            "run_id": run_id,
            "n": 1,
            "decision": "acknowledged",
            "note": None,
            "decided_by": "operator",
        }
        last = ndjson(project, run_id)[-1]
        assert last["event"] == "critic.decision"
        assert {k: last[k] for k in expected} == expected
        events = (await client.get(f"/api/runs/{run_id}/events")).json()["events"]
        assert events[-1]["event"] == "critic.decision"
        # SSE: one frame after ``before``, tagged with the run id.
        frames = [f for f in app.state.feed.replay(before) if f["event"] == "critic.decision"]
        (frame,) = frames
        assert frame["run_id"] == run_id and frame["run_seq"] >= 1
        body = {k: v for k, v in frame.items() if k not in {"seq", "ts", "event", "run_seq"}}
        assert body == expected
        CriticDecisionEvent.model_validate(body)


async def test_override_a_block_with_and_without_a_note(project: Path) -> None:
    """Plan row B1.3: override a BLOCK with and without a note (both 200);
    decisions are appended in order, never edited; a blank note is null. A
    terminal REPL-surface record accepts decisions (the decision's surface is ui)."""
    seed(project, surface="repl")
    async with console_client(project) as (client, _app):
        with_note = await client.post(
            decide_url("01SEEDRUN", 1),
            json={"decision": "overridden", "note": "  accepted risk: input is internal  "},
        )
        without = await client.post(decide_url("01SEEDRUN", 1), json={"decision": "overridden"})
        blank = await client.post(
            decide_url("01SEEDRUN", 1), json={"decision": "overridden", "note": "   "}
        )
    assert [r.status_code for r in (with_note, without, blank)] == [200, 200, 200]
    decisions = blank.json()["gate"]["decisions"]
    assert [(d["decision"], d["note"]) for d in decisions] == [
        ("overridden", "accepted risk: input is internal"),
        ("overridden", None),
        ("overridden", None),
    ]
    record = RunRecordStore(project).get("01SEEDRUN")
    assert record is not None and record.surface == "repl"
    assert [d.note for d in record.critic_gates[0].decisions] == [d["note"] for d in decisions]
    assert record.critic_gates[1].decisions == []  # gate 2 untouched
    # OQ-e2-2: an override changes nothing else on the record.
    assert (record.status, record.critic_verdict) == (RunStatus.COMPLETED, "BLOCK")


async def test_a_secret_in_the_note_is_redacted_everywhere(project: Path) -> None:
    """MAE-167: the note is operator text; a pasted key must not reach the
    record, the log, the bus or the response."""
    secret = "sk-" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4"
    seed(project)
    async with console_client(project) as (client, app):
        before = app.state.feed.last_seq
        resp = await client.post(
            decide_url("01SEEDRUN", 1),
            json={"decision": "overridden", "note": f"rotated {secret} already"},
        )
        frames = app.state.feed.replay(before)
    assert resp.status_code == 200
    stored = RunRecordStore(project).path("01SEEDRUN").read_text(encoding="utf-8")
    logged = RunRecordStore(project).path("01SEEDRUN", ".ndjson").read_text(encoding="utf-8")
    for text in (resp.text, stored, logged, json.dumps(frames)):
        assert secret not in text
    (decision,) = resp.json()["gate"]["decisions"]
    assert decision["note"].startswith("rotated ") and "REDACTED" in decision["note"]


@pytest.mark.parametrize("status", ["awaiting_input", "completed", "failed", "cancelled"])
async def test_every_terminal_status_accepts_a_decision(project: Path, status: str) -> None:
    """DN-e2-4: terminal = anything but queued and running."""
    seed(project, status=RunStatus(status))
    async with console_client(project) as (client, _app):
        resp = await client.post(decide_url("01SEEDRUN", 2), json={"decision": "acknowledged"})
    assert resp.status_code == 200, resp.text


@pytest.mark.parametrize("status", [RunStatus.RUNNING, RunStatus.QUEUED])
async def test_a_live_record_is_409_run_in_progress(project: Path, status: RunStatus) -> None:
    """Plan row B1.3: a decision on a ``running`` (or ``queued``) record is 409
    ``run_in_progress`` and nothing is written."""
    seed(project, status=status)
    path = RunRecordStore(project).path("01SEEDRUN")
    before = path.read_bytes()
    async with console_client(project) as (client, _app):
        resp = await client.post(decide_url("01SEEDRUN", 1), json={"decision": "overridden"})
    assert resp.status_code == 409
    assert resp.json()["error"] == "run_in_progress"
    assert resp.json()["run_status"] == status.value
    assert path.read_bytes() == before
    assert not RunRecordStore(project).path("01SEEDRUN", ".ndjson").exists()


async def test_pending_critic_gate_interaction_is_409(project: Path) -> None:
    """Plan row B1.3: a running record with a pending ``critic.gate`` confirm
    is 409: the live gate is answered through ``POST /api/interactions/{id}``."""
    seed(project, status=RunStatus.RUNNING)
    async with console_client(project) as (client, app):
        token = run_id_var.set("01SEEDRUN")
        try:
            ask = asyncio.create_task(
                app.state.webio.confirm("critic.gate", "BLOCK at gate 1 (step 1/2)")
            )
        finally:
            run_id_var.reset(token)
        try:
            await wait_for(lambda: app.state.webio.pending())
            pending = (await client.get("/api/interactions")).json()["pending"]
            assert [(p["key"], p["run_id"]) for p in pending] == [("critic.gate", "01SEEDRUN")]
            resp = await client.post(decide_url("01SEEDRUN", 1), json={"decision": "overridden"})
            assert resp.status_code == 409 and resp.json()["error"] == "run_in_progress"
            assert "Inbox" in resp.json()["detail"]
        finally:
            app.state.webio.cancel_all()
            assert await ask is None
    record = RunRecordStore(project).get("01SEEDRUN")
    assert record is not None and record.critic_gates[0].decisions == []


@pytest.mark.parametrize(
    ("run_id", "n", "error"),
    [
        ("01NOSUCHRUN", 1, "unknown_run"),
        ("%2E%2E", 1, "unknown_run"),
        ("01SEEDRUN", 3, "unknown_gate"),
        ("01SEEDRUN", 0, "unknown_gate"),
        ("01SEEDRUN", -1, "unknown_gate"),
    ],
)
async def test_unknown_run_or_gate_is_404(project: Path, run_id: str, n: int, error: str) -> None:
    """Plan row B1.3: unknown run/gate -> 404; nothing is rewritten."""
    seed(project)
    path = RunRecordStore(project).path("01SEEDRUN")
    before = path.read_bytes()
    async with console_client(project) as (client, _app):
        resp = await client.post(decide_url(run_id, n), json={"decision": "acknowledged"})
    assert resp.status_code == 404, resp.text
    assert resp.json()["error"] == error
    assert path.read_bytes() == before


@pytest.mark.parametrize(
    ("body", "error"),
    [
        ({"decision": "approved"}, "invalid_decision"),
        ({"decision": "rejected"}, "invalid_decision"),
        ({"decision": "ACKNOWLEDGED"}, "invalid_decision"),
        ({"decision": "acknowledge"}, "invalid_decision"),
        ({}, "invalid_request"),
        ({"decision": 3}, "invalid_request"),
        ({"decision": "overridden", "note": "x" * 2001}, "invalid_request"),
    ],
)
async def test_invalid_body_is_422(project: Path, body: dict[str, Any], error: str) -> None:
    """Spec §5.3: 422 ``invalid_decision`` for a word other than the two
    post-hoc ones (the live words are B1.4's); a malformed body is
    ``invalid_request``."""
    seed(project)
    async with console_client(project) as (client, _app):
        resp = await client.post(decide_url("01SEEDRUN", 1), json=body)
    assert resp.status_code == 422
    assert resp.json()["error"] == error
    if error == "invalid_decision":
        assert resp.json()["allowed"] == ["acknowledged", "overridden"]


async def test_old_record_without_decisions_loads_and_accepts_one(project: Path) -> None:
    """A record written by B1.2 (no ``decisions`` key, a raw ``APPROVE``) loads
    with ``decisions: []`` and accepts a decision."""
    store = RunRecordStore(project)
    old = {
        "id": "01OLDRUN",
        "surface": "cli",
        "status": "completed",
        "started": "2026-12-01T10:00:00Z",
        "ended": "2026-12-01T10:05:00Z",
        "critic_verdict": "APPROVE",
        "critic_gates": [{k: v for k, v in WARN_GATE.items()} | {"n": 1}],
    }
    store.runs_dir.mkdir(parents=True)
    store.path("01OLDRUN").write_text(yaml.safe_dump(old), encoding="utf-8")
    record = store.get("01OLDRUN")
    assert record is not None and record.critic_gates[0].decisions == []
    async with console_client(project) as (client, _app):
        detail = (await client.get("/api/runs/01OLDRUN")).json()
        assert detail["critic_gates"][0]["decisions"] == []
        resp = await client.post(decide_url("01OLDRUN", 1), json={"decision": "acknowledged"})
    assert resp.status_code == 200
    assert [d["decision"] for d in resp.json()["gate"]["decisions"]] == ["acknowledged"]


# -- RunRecordStore.amend --------------------------------------------------------


def _decision(note: str) -> CriticDecision:
    return CriticDecision(decision="acknowledged", note=note, at=datetime.now(UTC), surface="ui")


def _append(note: str) -> Any:
    def apply(record: RunRecord) -> None:
        record.critic_gates[0].decisions.append(_decision(note))

    return apply


def test_two_amends_in_sequence_keep_both(project: Path) -> None:
    """Re-read -> append -> write: the second amend sees the first."""
    seed(project)
    store = RunRecordStore(project)
    store.amend("01SEEDRUN", _append("one"))
    record, _ = store.amend("01SEEDRUN", _append("two"))
    assert [d.note for d in record.critic_gates[0].decisions] == ["one", "two"]
    reloaded = store.get("01SEEDRUN")
    assert reloaded is not None
    assert [d.note for d in reloaded.critic_gates[0].decisions] == ["one", "two"]
    assert not list(store.runs_dir.glob(".*.tmp"))


def test_concurrent_amends_lose_nothing(project: Path) -> None:
    """Racing amends (threads, each with its own lock handle) keep every
    decision: the lock serialises the read-modify-write."""
    seed(project)
    store = RunRecordStore(project)
    barrier = threading.Barrier(8)

    def worker(i: int) -> None:
        barrier.wait()
        for j in range(5):
            RunRecordStore(project).amend("01SEEDRUN", _append(f"{i}-{j}"))

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    record = store.get("01SEEDRUN")
    assert record is not None
    notes = [d.note for d in record.critic_gates[0].decisions]
    assert sorted(notes) == sorted(f"{i}-{j}" for i in range(8) for j in range(5))


_PROCESS_AMENDS = """
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from open_maestro.turns.critic_gates import CriticDecision
from open_maestro.turns.records import RunRecordStore

root, tag = Path(sys.argv[1]), sys.argv[2]
for j in range(15):
    def apply(record, note=f"{tag}-{j}"):
        record.critic_gates[0].decisions.append(
            CriticDecision(decision="overridden", note=note, at=datetime.now(UTC), surface="ui")
        )
    RunRecordStore(root).amend("01SEEDRUN", apply)
"""


@pytest.mark.skipif(sys.platform == "win32", reason="flock is POSIX-only")
def test_amends_from_two_processes_lose_nothing(project: Path) -> None:
    """DN-e2-4: correctness does not rely on an in-process lock (a REPL and
    the console are different processes)."""
    seed(project)
    procs = [
        subprocess.Popen([sys.executable, "-c", _PROCESS_AMENDS, str(project), tag])
        for tag in ("a", "b")
    ]
    assert [p.wait(timeout=60) for p in procs] == [0, 0]
    record = RunRecordStore(project).get("01SEEDRUN")
    assert record is not None
    notes = sorted(d.note or "" for d in record.critic_gates[0].decisions)
    assert notes == sorted(f"{t}-{j}" for t in ("a", "b") for j in range(15))


def test_amend_refuses_live_and_missing_records(project: Path) -> None:
    seed(project, status=RunStatus.RUNNING)
    store = RunRecordStore(project)
    called: list[RunRecord] = []
    with pytest.raises(RunNotTerminal) as exc:
        store.amend("01SEEDRUN", called.append)
    assert exc.value.status is RunStatus.RUNNING and called == []
    with pytest.raises(RunNotFound):
        store.amend("01MISSING", called.append)
    with pytest.raises(ValueError):
        store.amend("../x", called.append)


def test_amend_writes_to_the_file_it_read_not_the_yaml_id(project: Path) -> None:
    """A record whose YAML ``id`` names another path is rewritten in place."""
    seed(project)
    store = RunRecordStore(project)
    path = store.path("01SEEDRUN")
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["id"] = "../../escaped"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    store.amend("01SEEDRUN", _append("x"))
    assert not (project / "escaped.yaml").exists()
    assert yaml.safe_load(path.read_text(encoding="utf-8"))["critic_gates"][0]["decisions"]


# -- GET /api/gates?doc= ---------------------------------------------------------


def _write_spec(root: Path, text: str) -> Path:
    path = root / SPEC
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _full_round(ledger: gate_mod.GateLedger, doc: Path) -> None:
    ledger.record_counts(doc, "blind-reader", {"correct": 10, "reconciles": 0, "blocking": 0})
    ledger.record_counts(doc, "fidelity", {"blockers": 0, "contradictions": 0, "weakened": 0})
    ledger.record_counts(doc, "quote-context", {"blockers": 0, "framing": 0})


def test_ledger_history_maps_carried_rows(tmp_path: Path) -> None:
    """DN-e2-4: ``GateLedger.history`` (public) returns the latest row per
    gate; rows written by ``carry()`` read ``carried`` with ``carried_from``;
    a later fresh record on the same sha replaces the carried one."""
    ledger = gate_mod.GateLedger(tmp_path / "gates")
    old = tmp_path / "old.md"
    old.write_text("v1\n")
    _full_round(ledger, old)
    new = tmp_path / "new.md"
    new.write_text("v2\n")
    ledger.carry(old, new, {"changed": 1, "should_fix": 0, "blockers": 0})
    rows = ledger.history(new)
    assert [(r["gate"], r["result"], r["carried_from"]) for r in rows] == [
        ("blind-reader", "carried", gate_mod.sha(old)),
        ("fidelity", "carried", gate_mod.sha(old)),
        ("quote-context", "carried", gate_mod.sha(old)),
    ]
    assert {r["carried_result"] for r in rows} == {"pass"}
    assert ledger.check(new, "deep-review") == []  # history is a view; check unchanged
    ledger.record_counts(new, "fidelity", {"blockers": 1, "contradictions": 0, "weakened": 0})
    assert [r["result"] for r in ledger.history(new)] == ["carried", "fail", "carried"]
    assert ledger.history(tmp_path / "old.md")[0]["result"] == "pass"


async def test_gates_view_merges_ledger_and_critic_rows(project: Path) -> None:
    """DN-e2-4 read-time merge: persona rows from the ledger (carried, not
    missing), critic rows from retained records whose gate files include the
    doc, with the latest decision, the doc's sha and ``current``."""
    old = project / "old-spec.md"
    old.write_text("# Spec v1\n")
    ledger = gate_mod.GateLedger(gate_mod.default_store(project))
    _full_round(ledger, old)
    doc = _write_spec(project, "# Spec v2\n")
    ledger.carry(old, doc, {"changed": 1, "should_fix": 0, "blockers": 0})
    seed(
        project,
        gates=[BLOCK_GATE, {**WARN_GATE, "files": ["src/other.py"]}],
        ended=datetime.now(UTC) - timedelta(hours=1),
    )
    async with console_client(project) as (client, _app):
        await client.post(
            decide_url("01SEEDRUN", 1), json={"decision": "overridden", "note": "known"}
        )
        resp = await client.get("/api/gates", params={"doc": SPEC})
    assert resp.status_code == 200, resp.text
    status = GateStatus.model_validate(resp.json())
    assert (status.doc, status.sha, status.profile) == (SPEC, gate_mod.sha(doc), "deep-review")
    assert status.gate_passed is True and status.problems == []
    personas = [(r.gate, r.result, r.carried_from) for r in status.rows if r.kind == "persona"]
    assert personas == [
        ("persona:blind-reader", "carried", gate_mod.sha(old)),
        ("persona:fidelity", "carried", gate_mod.sha(old)),
        ("persona:quote-context", "carried", gate_mod.sha(old)),
    ]
    (critic,) = [r for r in status.rows if r.kind == "critic"]  # gate 2 is another file
    assert (critic.gate, critic.result, critic.mode, critic.decision) == (
        "code-critic",
        "BLOCK",
        "advisory",
        "overridden",
    )
    assert (critic.run_id, critic.n, critic.sha) == ("01SEEDRUN", 1, gate_mod.sha(doc))
    # The ledger (local time, no zone) was written after the run ended.
    assert critic.current is False


async def test_gates_view_reports_missing_personas_and_current_critic_rows(
    project: Path,
) -> None:
    """No ledger rows: every deep-review persona is ``missing``, the gate
    fails as ``maestro --review`` would say, and a critic row is ``current``."""
    _write_spec(project, "# Spec\n")
    seed(project)
    async with console_client(project) as (client, _app):
        body = (await client.get("/api/gates", params={"doc": f"./{SPEC}"})).json()
    assert body["doc"] == SPEC
    assert [(r["gate"], r["result"]) for r in body["rows"] if r["kind"] == "persona"] == [
        ("persona:blind-reader", "missing"),
        ("persona:fidelity", "missing"),
        ("persona:quote-context", "missing"),
    ]
    assert body["gate_passed"] is False and len(body["problems"]) == 3
    critic = [r for r in body["rows"] if r["kind"] == "critic"]
    assert [(r["n"], r["result"], r["current"], r["decision"]) for r in critic] == [
        (1, "BLOCK", True, None),
        (2, "WARN", True, None),
    ]


async def test_a_run_before_an_unreviewed_edit_is_not_current(project: Path) -> None:
    """The doc changed after its review (no ledger record for its bytes): a
    run that ended before the change is not ``current``; one after it is."""
    import os

    seed(project, "01OLDER", ended=datetime.now(UTC) - timedelta(hours=2))
    doc = _write_spec(project, "# Spec, edited after review\n")
    hour_ago = (datetime.now(UTC) - timedelta(hours=1)).timestamp()
    os.utime(doc, (hour_ago, hour_ago))
    seed(project, "01NEWER")
    async with console_client(project) as (client, _app):
        body = (await client.get("/api/gates", params={"doc": SPEC})).json()
    current = {(r["run_id"], r["n"]): r["current"] for r in body["rows"] if r["kind"] == "critic"}
    assert current == {
        ("01NEWER", 1): True,
        ("01NEWER", 2): True,
        ("01OLDER", 1): False,
        ("01OLDER", 2): False,
    }


@pytest.mark.parametrize(
    ("doc", "status", "error"),
    [
        ("docs/spec\x00.md", 422, "doc_out_of_scope"),
        ("docs/spec-" + "x" * 300 + ".md", 404, "unknown_doc"),  # ENAMETOOLONG, not a 500
        ("../outside/docs/spec-x.md", 422, "doc_out_of_scope"),
        ("/etc/passwd", 422, "doc_out_of_scope"),
        ("src/app.py", 422, "doc_out_of_scope"),  # not .md, not an artifact
        ("docs/other.csv", 422, "doc_out_of_scope"),  # "docs/jira*.csv" is not it
        ("docs/spec-missing.md", 404, "unknown_doc"),
        ("docs/a/x-spec-missing.md", 404, "unknown_doc"),  # any .md is in scope
    ],
)
async def test_gates_view_refuses_out_of_scope_and_unknown_docs(
    project: Path, doc: str, status: int, error: str
) -> None:
    async with console_client(project) as (client, _app):
        resp = await client.get("/api/gates", params={"doc": doc})
    assert resp.status_code == status, resp.text
    assert resp.json()["error"] == error


def _write_doc(root: Path, rel: str, text: str = "# Doc\n") -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@pytest.mark.parametrize(
    "doc",
    [
        "docs/build-plan-e2-gates-review.md",  # milestone artifact "docs/build-plan*.md"
        "docs/jira-export.csv",  # a non-markdown milestone artifact ("docs/jira*.csv")
        "README.md",  # any in-project .md: the artifact critic gates markdown
        "docs/a/x-spec.md",  # "docs/*spec*.md" matches per segment: not a blueprint doc
    ],
)
async def test_gates_view_serves_artifacts_and_any_md_with_critic_rows_only(
    project: Path, doc: str
) -> None:
    """Review follow-up (PR #96): a doc outside ``BLUEPRINT_PATTERNS`` is in
    scope as a milestone artifact or any ``.md``; it is not persona-gated, so
    it has no persona rows, ``gate_passed`` true, and its critic rows."""
    _write_doc(project, doc)
    seed(project, gates=[{**BLOCK_GATE, "files": ["src/app.py", f"./{doc}"]}, WARN_GATE])
    async with console_client(project) as (client, _app):
        resp = await client.get("/api/gates", params={"doc": doc})
    assert resp.status_code == 200, resp.text
    status = GateStatus.model_validate(resp.json())
    assert (status.doc, status.gate_passed, status.problems) == (doc, True, [])
    assert [(r.kind, r.gate, r.n, r.result) for r in status.rows] == [
        ("critic", "code-critic", 1, "BLOCK")
    ]


async def test_a_blueprint_doc_keeps_its_persona_rows_beside_any_md(project: Path) -> None:
    """The persona gate still applies to ``BLUEPRINT_PATTERNS`` docs only."""
    _write_spec(project, "# Spec\n")
    _write_doc(project, "notes.md")
    async with console_client(project) as (client, _app):
        spec = (await client.get("/api/gates", params={"doc": SPEC})).json()
        notes = (await client.get("/api/gates", params={"doc": "notes.md"})).json()
    assert [r["kind"] for r in spec["rows"]] == ["persona"] * 3
    assert spec["gate_passed"] is False
    assert (notes["rows"], notes["gate_passed"]) == ([], True)


async def test_a_record_with_naive_timestamps_is_read_as_utc(project: Path) -> None:
    """Review follow-up (PR #96): a hand-edited record whose ``started``/
    ``ended`` carry no zone is read as UTC: the gates view answers 200 (no
    TypeError against the aware ``since``) and ``list_recent`` sorts it
    among aware records."""
    _write_spec(project, "# Spec\n")
    seed(project, "01AWARE", gates=[BLOCK_GATE], ended=datetime.now(UTC) - timedelta(hours=3))
    seed(project, "01NAIVE", gates=[BLOCK_GATE])
    store = RunRecordStore(project)
    path = store.path("01NAIVE", ".yaml")
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["started"], data["ended"] = "2099-01-01T09:00:00", "2099-01-01T10:00:00"
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    assert [r.id for r in store.list_recent()] == ["01NAIVE", "01AWARE"]
    async with console_client(project) as (client, _app):
        resp = await client.get("/api/gates", params={"doc": SPEC})
    assert resp.status_code == 200, resp.text
    rows = {r["run_id"]: r for r in resp.json()["rows"] if r["kind"] == "critic"}
    assert rows["01NAIVE"]["at"] == "2099-01-01T10:00:00Z"
    # Ended before the doc's mtime vs after it (aware vs coerced naive compare).
    assert (rows["01NAIVE"]["current"], rows["01AWARE"]["current"]) == (True, False)


async def test_gates_view_refuses_a_symlink_out_of_the_project(
    project: Path, tmp_path_factory: pytest.TempPathFactory
) -> None:
    outside = tmp_path_factory.mktemp("outside") / "secret.md"
    outside.write_text("secret\n")
    (project / "docs").mkdir(exist_ok=True)
    (project / "docs" / "spec-link.md").symlink_to(outside)
    async with console_client(project) as (client, _app):
        resp = await client.get("/api/gates", params={"doc": "docs/spec-link.md"})
    assert resp.status_code == 422 and resp.json()["error"] == "doc_out_of_scope"


async def test_gates_view_needs_an_initialised_project(tmp_path: Path) -> None:
    async with console_client(tmp_path) as (client, _app):
        resp = await client.get("/api/gates", params={"doc": SPEC})
        missing = await client.get("/api/gates")
    assert resp.status_code == 404 and resp.json()["error"] == "not_initialized"
    assert missing.status_code == 422 and missing.json()["error"] == "invalid_request"


# -- e2 B2: the doc picker and persona reports ---------------------------------


async def test_gate_docs_lists_blueprints_and_critic_docs(project: Path) -> None:
    """e2 B2 doc picker: a persona-gated doc on disk (reviewed or not) and any
    in-scope doc named in a retained run's gate ``files``; code files and
    missing docs are left out; an undecided BLOCK sorts first and clears once
    decided."""
    _write_spec(project, "# Spec\n")
    reviewed = project / "docs" / "blueprint-a.md"
    reviewed.write_text("# Blueprint\n")
    _full_round(gate_mod.GateLedger(gate_mod.default_store(project)), reviewed)
    (project / "NOTES.md").write_text("notes\n")
    seed(project, gates=[BLOCK_GATE, {**WARN_GATE, "files": ["./NOTES.md", "docs/gone.md"]}])
    async with console_client(project) as (client, _app):
        first = await client.get("/api/gates/docs")
        await client.post(decide_url("01SEEDRUN", 1), json={"decision": "acknowledged"})
        second = (await client.get("/api/gates/docs")).json()
    assert first.status_code == 200, first.text
    body = GateDocList.model_validate(first.json())
    rows = [
        (d.doc, d.gated, d.reviewed, d.gate_passed, d.critic_gates, d.open_blocks)
        for d in body.docs
    ]
    assert rows == [
        (SPEC, True, False, False, 1, 1),
        ("NOTES.md", False, False, True, 1, 0),
        ("docs/blueprint-a.md", True, True, True, 0, 0),
    ]
    assert body.docs[0].sha == gate_mod.sha(project / SPEC)
    assert [(d["doc"], d["open_blocks"]) for d in second["docs"]][0] == (SPEC, 0)


async def test_gate_docs_needs_an_initialised_project(tmp_path: Path) -> None:
    async with console_client(tmp_path) as (client, _app):
        resp = await client.get("/api/gates/docs")
    assert resp.status_code == 404 and resp.json()["error"] == "not_initialized"


def _write_report(root: Path, doc: Path, persona: str, text: str) -> None:
    folder = root / ".open-maestro" / "reviews" / f"{doc.stem}-{gate_mod.sha(doc)}"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{persona}.md").write_text(text, encoding="utf-8")


async def test_gate_report_reads_current_or_carried_report(project: Path) -> None:
    """MAE-133: the report of the doc's current bytes; for a ``carried`` row,
    the report of the version it was carried from; secrets redacted."""
    old = _write_spec(project, "# Spec v1\n")
    ledger = gate_mod.GateLedger(gate_mod.default_store(project))
    _full_round(ledger, old)
    _write_report(project, old, "fidelity", "old fidelity\nRESULT blockers=0\n")
    old_sha = gate_mod.sha(old)
    snapshot = project / "old-copy.md"
    snapshot.write_text("# Spec v1\n")
    doc = _write_spec(project, "# Spec v2\n")
    ledger.carry(snapshot, doc, {"changed": 1, "should_fix": 0, "blockers": 0})
    key = "OPENAI_API_KEY=sk-" + "a" * 30
    _write_report(project, doc, "blind-reader", f"# Blind reader\n{key}\nRESULT correct=10\n")

    async def get(doc_param: str, persona: str) -> Any:
        return await client.get("/api/gates/report", params={"doc": doc_param, "persona": persona})

    async with console_client(project) as (client, _app):
        current = await get(SPEC, "blind-reader")
        carried = await get(SPEC, "fidelity")
        none = await get(SPEC, "quote-context")
        bad = await get(SPEC, "../x")
        outside = await get("../x.md", "fidelity")
        gone = await get("docs/spec-gone.md", "fidelity")
    assert current.status_code == 200, current.text
    report = PersonaReport.model_validate(current.json())
    assert (report.doc, report.persona, report.sha) == (SPEC, "blind-reader", gate_mod.sha(doc))
    assert report.path == f".open-maestro/reviews/spec-claims-{gate_mod.sha(doc)}/blind-reader.md"
    assert "sk-aaaa" not in report.text and "[REDACTED]" in report.text
    assert report.truncated is False
    assert carried.status_code == 200, carried.text
    assert (carried.json()["sha"], carried.json()["text"]) == (
        old_sha,
        "old fidelity\nRESULT blockers=0\n",
    )
    assert none.status_code == 404 and none.json()["error"] == "unknown_report"
    assert bad.status_code == 422 and bad.json()["error"] == "unknown_persona"
    assert outside.status_code == 422 and outside.json()["error"] == "doc_out_of_scope"
    assert gone.status_code == 404 and gone.json()["error"] == "unknown_doc"


def test_read_report_cuts_a_huge_report(project: Path) -> None:
    from open_maestro.review.listing import REPORT_MAX_BYTES, read_report

    doc = _write_spec(project, "# Spec\n")
    _write_report(project, doc, "fidelity", "x" * (REPORT_MAX_BYTES + 10))
    report = read_report(project, SPEC, "fidelity")
    assert report["truncated"] is True
    assert len(report["text"].encode()) < REPORT_MAX_BYTES + 100
