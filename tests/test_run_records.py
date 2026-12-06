"""Per-turn run records (MAE-113) and their event log.

Turn-level tests drive ``TurnService.run`` with the recording runtime from
``tests/test_turn_service.py``; store-level tests use ``RunRecordStore``
directly with fixed timestamps. Everything lives under ``tmp_path``.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import yaml
from test_turn_service import (
    MARKER_YAML,
    RecordingRuntime,
    _playbook_request,
    _playbook_state,
    _service,
    project,  # noqa: F401 - pytest fixture
)

from open_maestro.awaiting_input import marker_path
from open_maestro.events.bus import EventBus
from open_maestro.runtime.base import AgentConfig, AgentResult, AgentRuntime
from open_maestro.runtime.stream_parse import BUS_EVENT_TYPES, parse_claude_stream_line
from open_maestro.turns import ConversationState, TurnOutcome, TurnRequest
from open_maestro.turns.records import (
    PROMPT_MAX_BYTES,
    RunRecord,
    RunRecordStore,
    RunStatus,
)
from open_maestro.turns.service import TurnService

T0 = datetime(2026, 11, 26, 14, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def fresh_bus() -> Iterator[None]:
    """Each test gets its own singleton bus, so no subscriber leaks across tests."""
    EventBus._instance = None
    yield
    EventBus._instance = None


def _free(text: str = "hello", **overrides: Any) -> TurnRequest:
    return TurnRequest(text=text, runtime="fake", chain=False, **overrides)


def _runs(root: Path) -> Path:
    return root / ".open-maestro" / "runs"


def _only_record(root: Path) -> dict[str, Any]:
    (path,) = _runs(root).glob("*.yaml")
    return yaml.safe_load(path.read_text(encoding="utf-8"))


class UsageRuntime(RecordingRuntime):
    """Why/What: the recording runtime plus tokens, a critic verdict and a
    claude-style permission denial, so every usage field is populated.
    Test: its result has input_tokens=100, output_tokens=40."""

    async def _result(self, method: str, prompt: str, session_id: str | None, config: Any):
        result: AgentResult = await super()._result(method, prompt, session_id, config)
        result.input_tokens, result.output_tokens = 100, 40
        result.metadata.update(
            critic_verdict="WARN",
            permission_denials=[{"tool_name": "Bash", "tool_input": {"command": "git push"}}],
        )
        result.text = "R" * 600
        return result


def _with_runtime(service: TurnService, runtime_cls: type[RecordingRuntime], calls, on_call=None):
    def factory(name: str, config: AgentConfig | None = None) -> AgentRuntime:
        return runtime_cls(calls, on_call)

    service.runtime_factory = factory
    return service


# --- TurnService integration ------------------------------------------------


async def test_record_is_running_while_the_turn_executes(project: Path) -> None:  # noqa: F811
    seen: list[dict[str, Any]] = []
    outcome = await _service(project, [], on_call=lambda: seen.append(_only_record(project))).run(
        _free(), ConversationState()
    )
    (during,) = seen
    assert during["id"] == outcome.run_id
    assert during["status"] == "running" and during["ended"] is None
    assert during["surface"] == "headless" and during["prompt"] == "hello"  # MAE-164 default


async def test_completed_record_has_usage_session_and_result_files(
    project: Path,  # noqa: F811
) -> None:
    calls: list[dict[str, Any]] = []
    service = _with_runtime(_service(project, calls), UsageRuntime, calls)
    outcome = await service.run(
        _playbook_request(input_answers={"client": "Acme"}), _playbook_state()
    )

    rec = _only_record(project)
    assert rec["status"] == "completed" and rec["ended"] is not None
    assert rec["started"] <= rec["ended"]
    # MAE-225: the read-only handoff makes two calls (analyst, then engineer);
    # the record has one row each and sums both.
    assert [(s["agent"], s["handoff"]) for s in rec["steps"]] == [
        ("analyst", True),
        ("engineer", False),
    ]
    assert rec["tokens"] == {"input": 200, "output": 80}
    assert rec["cost"] == 0.02
    assert rec["session_id"] == outcome.session_id == "123e4567-e89b-12d3-a456-426614174000"
    # The read-only handoff (analyst) ends on the engineer, which wrote the result.
    assert (rec["runtime"], rec["model"], rec["agent"]) == ("fake", "fake-model", "engineer")
    assert (rec["prompt_id"], rec["epic_id"], rec["milestone_id"]) == (
        "golden-001",
        "default",
        "intake-discovery",
    )
    assert rec["critic_verdict"] == "WARN"
    assert rec["permission_denials"] == [{"tool": "Bash", "input_summary": "command=git push"}]
    assert rec["awaiting"] == 0 and rec["error"] is None
    assert rec["result_excerpt"] == "R" * 500
    assert outcome.result is not None and outcome.result.text.startswith("R" * 600)
    assert (_runs(project) / f"{outcome.run_id}.md").read_text(
        encoding="utf-8"
    ) == outcome.result.text


async def test_free_form_turn_has_no_epic_and_prompt_is_capped(project: Path) -> None:  # noqa: F811
    state = ConversationState(current_epic_id="default", current_milestone_id="intake-discovery")
    await _service(project, []).run(_free("é" * 5000, surface="cli"), state)
    rec = _only_record(project)
    assert rec["epic_id"] is None and rec["milestone_id"] is None and rec["prompt_id"] is None
    assert rec["surface"] == "cli"
    assert len(rec["prompt"].encode("utf-8")) <= PROMPT_MAX_BYTES
    assert rec["prompt"] == "é" * (PROMPT_MAX_BYTES // 2)


async def test_cancelled_turn_record(project: Path) -> None:  # noqa: F811
    def cancel() -> None:
        raise asyncio.CancelledError

    outcome = await _service(project, [], on_call=cancel).run(_free(), ConversationState())
    assert outcome.cancelled
    rec = _only_record(project)
    assert rec["status"] == "cancelled" and rec["ended"] is not None
    assert not (_runs(project) / f"{outcome.run_id}.md").exists()


async def test_outer_task_cancel_finalizes_cancelled(project: Path) -> None:  # noqa: F811
    started = asyncio.Event()

    async def block() -> None:
        started.set()
        await asyncio.Event().wait()

    task = asyncio.create_task(
        _service(project, [], on_call=block).run(_free(), ConversationState())
    )
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    rec = _only_record(project)
    assert rec["status"] == "cancelled" and rec["ended"] is not None


async def test_failed_turn_record_has_error(project: Path) -> None:  # noqa: F811
    def boom() -> None:
        raise RuntimeError("backend exploded")

    await _service(project, [], on_call=boom).run(_free(), ConversationState())
    rec = _only_record(project)
    assert rec["status"] == "failed" and rec["ended"] is not None
    assert "backend exploded" in rec["error"]


async def test_aborted_turn_is_failed(project: Path) -> None:  # noqa: F811
    await _service(project, [], available=False).run(_free(), ConversationState())
    rec = _only_record(project)
    assert rec["status"] == "failed" and "not available" in rec["error"]


async def test_unexpected_exception_finalizes_failed_and_propagates(
    project: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = _service(project, [])

    async def explode(*_args: Any) -> TurnOutcome:
        raise ValueError("bug in the turn")

    monkeypatch.setattr(service, "_run", explode)
    with pytest.raises(ValueError, match="bug in the turn"):
        await service.run(_free(), ConversationState())
    rec = _only_record(project)
    assert rec["status"] == "failed" and rec["error"] == "ValueError: bug in the turn"


async def test_awaiting_input_record(project: Path) -> None:  # noqa: F811
    marker = marker_path(project)
    await _service(
        project, [], on_call=lambda: marker.write_text(MARKER_YAML, encoding="utf-8")
    ).run(_free(), ConversationState())
    rec = _only_record(project)
    assert rec["status"] == "awaiting_input" and rec["awaiting"] == 1


async def test_ndjson_sidecar_holds_only_its_turns_events(project: Path) -> None:  # noqa: F811
    """Two turns interleaved in separate tasks each log only their own events,
    including ones emitted from a child task (as chain/swarm steps are). The
    turns use two projects: the run lock (MAE-116) refuses a second concurrent
    turn in one project, and attribution is by run_id, not by project."""
    bus = EventBus()
    project_b = project.parent / "project-b"
    (project_b / ".open-maestro").mkdir(parents=True)
    a_in, b_in = asyncio.Event(), asyncio.Event()

    def emitter(name: str, mine: asyncio.Event, other: asyncio.Event):
        async def on_call() -> None:
            await bus.emit("marker", {"turn": name, "phase": 1})
            mine.set()
            await other.wait()  # the other turn is now mid-flight too
            await asyncio.create_task(bus.emit("chain.step_started", {"turn": name}))

        return on_call

    out_a, out_b = await asyncio.gather(
        _service(project, [], on_call=emitter("A", a_in, b_in)).run(_free(), ConversationState()),
        _service(project_b, [], on_call=emitter("B", b_in, a_in)).run(_free(), ConversationState()),
    )
    await bus.emit("marker", {"turn": "outside"})  # no turn: logged nowhere

    for outcome, name, root in ((out_a, "A", project), (out_b, "B", project_b)):
        path = _runs(root) / f"{outcome.run_id}.ndjson"
        events = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        assert events and {e["run_id"] for e in events} == {outcome.run_id}
        assert {e["turn"] for e in events if "turn" in e} == {name}
        names = [e["event"] for e in events]
        assert "marker" in names and "chain.step_started" in names
        assert "runtime.started" in names  # pm.handle's own events are captured
        assert all("ts" in e for e in events)
    assert len(bus._handlers["*"]) == 0  # recorder unsubscribed


# --- RunRecordStore -----------------------------------------------------------


def _record(i: int, **fields: Any) -> RunRecord:
    return RunRecord(id=f"RUN{i:04d}", started=T0 + timedelta(minutes=i), **fields)


def test_list_recent_orders_by_started_desc(tmp_path: Path) -> None:
    store = RunRecordStore(tmp_path)
    for i in (2, 0, 1):
        store.open(_record(i))
    assert [r.id for r in store.list_recent(limit=10)] == ["RUN0002", "RUN0001", "RUN0000"]
    assert [r.id for r in store.list_recent(limit=2)] == ["RUN0002", "RUN0001"]
    assert store.get("RUN0001") is not None and store.get("missing") is None


def test_prune_keeps_newest_200_and_removes_siblings(tmp_path: Path) -> None:
    store = RunRecordStore(tmp_path)
    for i in range(205):
        rec = _record(i)
        store.open(rec)
        store.append_event(rec.id, "x", {})
        (store.path(rec.id, ".md")).write_text("r", encoding="utf-8")
    assert store.prune(keep=500) == []

    store.finalize(_record(205))  # finalize prunes to the default 200
    ids = {p.stem for p in store.runs_dir.glob("*.yaml")}
    assert len(ids) == 200
    assert ids == {f"RUN{i:04d}" for i in range(6, 206)}
    for gone in range(6):
        for suffix in (".yaml", ".ndjson", ".md"):
            assert not store.path(f"RUN{gone:04d}", suffix).exists()
    assert store.path("RUN0006", ".ndjson").exists()


def test_prune_never_deletes_outside_runs_dir(tmp_path: Path) -> None:
    # impl-005 scan (2026-11-30): `.open-maestro/` is not gitignored, so a cloned
    # repo can ship records whose `id` walks out of runs/ (CWE-22).
    store = RunRecordStore(tmp_path)
    readme, outside = tmp_path / "README.md", tmp_path.parent / f"{tmp_path.name}-notes.md"
    readme.write_text("keep", encoding="utf-8")
    outside.write_text("keep", encoding="utf-8")
    for i in range(200):
        store.open(_record(i + 10))
    store.runs_dir.joinpath("evil1.yaml").write_text(
        "id: ../../README\nstarted: 1970-01-01T00:00:00Z\n", encoding="utf-8"
    )
    store.runs_dir.joinpath("evil2.yaml").write_text(
        f"id: ../../../{outside.stem}\nstarted: 1970-01-01T00:00:00Z\n", encoding="utf-8"
    )

    store.finalize(_record(500))

    assert readme.exists() and outside.exists()
    assert not store.runs_dir.joinpath("evil1.yaml").exists()  # the stale record itself goes


@pytest.mark.parametrize("bad", ["../x", "a/b", "/abs", ".."])
def test_path_rejects_ids_that_are_not_one_file_name(tmp_path: Path, bad: str) -> None:
    with pytest.raises(ValueError):
        RunRecordStore(tmp_path).path(bad)


def test_finalize_rewrites_and_writes_result(tmp_path: Path) -> None:
    store = RunRecordStore(tmp_path)
    rec = _record(1)
    store.open(rec)
    assert store.get(rec.id).status is RunStatus.RUNNING
    rec.status = RunStatus.COMPLETED
    store.finalize(rec, "full text")
    loaded = store.get(rec.id)
    assert loaded is not None and loaded.status is RunStatus.COMPLETED and loaded.ended is not None
    assert store.path(rec.id, ".md").read_text(encoding="utf-8") == "full text"


def test_atomic_write_leaves_no_tmp_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = RunRecordStore(tmp_path)
    store.open(_record(1))
    store.finalize(_record(2), "text")
    assert sorted(p.name for p in store.runs_dir.iterdir()) == [
        "RUN0001.yaml",
        "RUN0002.md",
        "RUN0002.yaml",
    ]

    def fail_replace(self: Path, target: Path) -> Path:
        raise OSError("disk full")

    monkeypatch.setattr(Path, "replace", fail_replace)
    with pytest.raises(OSError, match="disk full"):
        store.open(_record(3))
    assert not list(store.runs_dir.glob(".*"))  # temp file cleaned up
    assert not store.path("RUN0003").exists()


async def test_record_write_failure_never_breaks_the_turn(
    project: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail(*_args: Any, **_kwargs: Any) -> None:
        raise OSError("read-only fs")

    monkeypatch.setattr(RunRecordStore, "_write", fail)
    monkeypatch.setattr(RunRecordStore, "append_event", fail)
    outcome = await _service(project, []).run(_free(), ConversationState())
    assert outcome.result is not None and outcome.error is None


@pytest.mark.parametrize(
    ("request_flags", "settings_flags", "expected"),
    [
        ({}, {}, False),
        ({"dry_run": True}, {}, True),
        ({"show_plan": True}, {}, True),
        ({}, {"dry_run": True}, True),  # maestro --dry-run / REPL started with it
        ({}, {"show_plan": True}, True),
    ],
)
async def test_dry_run_turns_are_recorded_as_dry_runs(
    project: Path,  # noqa: F811
    request_flags: dict[str, bool],
    settings_flags: dict[str, bool],
    expected: bool,
) -> None:
    """DN-12: dry runs keep writing a run record, marked ``dry_run: true``."""
    outcome = await _service(project, [], **settings_flags).run(
        _free(**request_flags), ConversationState()
    )
    rec = _only_record(project)
    assert rec["id"] == outcome.run_id and rec["dry_run"] is expected
    assert rec["status"] == "completed"


@pytest.mark.parametrize("bad", ["web", "REPL", ""])
def test_run_record_rejects_an_unknown_surface(bad: str) -> None:
    """MAE-164: the record's surface is one of repl|cli|ui|headless."""
    with pytest.raises(ValueError, match="surface"):
        RunRecord(id="A", surface=bad)  # type: ignore[arg-type]
    assert RunRecord(id="A").surface == "headless"


# --- Redaction (MAE-167, scan S-04) ------------------------------------------

# Fake credentials, assembled at runtime so no scanner flags this file.
FAKE_SK = "sk-" + "proj" + "A1b2C3d4" * 4
FAKE_BEARER = "eyJhbGciOi" + "J9.fakeToken123"
FAKE_AKIA = "AKIA" + "Z" * 4 + "ABCDEFGHIJKL"
SECRETS = (FAKE_SK, FAKE_BEARER, FAKE_AKIA)
STREAM_FIXTURES = Path(__file__).parent / "fixtures" / "stream"


class SecretRuntime(RecordingRuntime):
    """Why/What: the recording runtime whose result text echoes every fake secret.
    Test: its result text contains FAKE_SK, FAKE_BEARER and FAKE_AKIA."""

    async def _result(self, method: str, prompt: str, session_id: str | None, config: Any):
        result: AgentResult = await super()._result(method, prompt, session_id, config)
        result.text = (
            f"Done. I set OPENAI_API_KEY={FAKE_SK} and called the API with "
            f"'Authorization: Bearer {FAKE_BEARER}'. AWS key: {FAKE_AKIA}. Tests pass."
        )
        return result


def _assert_no_secret_on_disk(root: Path) -> list[Path]:
    """Why/What: grep the raw bytes of every runs/ file for each fake secret.
    Returns the files checked. Test: fails naming the file that leaks."""
    files = sorted(p for p in _runs(root).iterdir() if p.is_file())
    assert files, "no run files written"
    for path in files:
        data = path.read_bytes()
        for secret in SECRETS:
            assert secret.encode() not in data, f"{secret[:6]}… leaked into {path.name}"
    return files


async def test_secrets_never_reach_run_files(project: Path) -> None:  # noqa: F811
    bus = EventBus()

    async def emit_tool_activity() -> None:
        command = f"OPENAI_API_KEY={FAKE_SK} curl -H 'Authorization: Bearer {FAKE_BEARER}' api"
        await bus.emit("tool.call", {"tool_name": "Bash", "tool_input": {"command": command}})
        await bus.emit(
            "tool.result",
            {"tool_name": "Bash", "summary": f"aws_access_key_id = {FAKE_AKIA}", "is_error": False},
        )
        await bus.emit("runtime.text", {"delta": f"Your key is {FAKE_SK}."})

    calls: list[dict[str, Any]] = []
    service = _with_runtime(_service(project, calls), SecretRuntime, calls, emit_tool_activity)
    outcome = await service.run(
        _free(f"Deploy with OPENAI_API_KEY={FAKE_SK} and keep the {FAKE_AKIA} key"),
        ConversationState(),
    )

    files = _assert_no_secret_on_disk(project)
    assert {p.suffix for p in files} == {".yaml", ".ndjson", ".md"}
    rec = _only_record(project)
    assert "[REDACTED]" in rec["prompt"] and "[REDACTED]" in rec["result_excerpt"]
    md = (_runs(project) / f"{outcome.run_id}.md").read_text(encoding="utf-8")
    assert md.startswith("Done. I set OPENAI_API_KEY=[REDACTED] and called the API")
    assert "AWS key: [REDACTED]. Tests pass." in md  # non-secret text unchanged
    log = (_runs(project) / f"{outcome.run_id}.ndjson").read_text(encoding="utf-8")
    events = [json.loads(line) for line in log.splitlines()]
    call = next(e for e in events if e["event"] == "tool.call")
    assert call["tool_name"] == "Bash"
    assert call["tool_input"]["command"] == (
        "OPENAI_API_KEY=[REDACTED] curl -H 'Authorization: [REDACTED]' api"
    )
    text = next(e for e in events if e["event"] == "runtime.text")
    assert text["delta"] == "Your key is [REDACTED]."
    # Only what is persisted is rewritten; the live result handed back is not.
    assert outcome.result is not None and FAKE_SK in outcome.result.text


async def test_claude_stream_json_fixture_with_a_key_is_redacted(project: Path) -> None:  # noqa: F811
    """MAE-167 AC: a stream-json fixture, fed through the real parser with a
    fake key spliced into a tool input, a tool result and assistant text."""
    raw = (STREAM_FIXTURES / "claude-read-tool.ndjson").read_text(encoding="utf-8")
    raw = (
        raw.replace("I'll read the README first.", f"Using {FAKE_SK} from .env")
        .replace("origin main", f"https://x:{FAKE_SK}@example.com/o/r main")
        .replace("Multi-agent orchestration.", f"AWS_SECRET_ACCESS_KEY={FAKE_AKIA}")
    )
    assert raw.count(FAKE_SK) >= 2 and FAKE_AKIA in raw
    bus = EventBus()

    async def replay() -> None:
        names: dict[str, str] = {}
        for line in raw.splitlines():
            for event in parse_claude_stream_line(line, names):
                if event.type in BUS_EVENT_TYPES:
                    await bus.emit(event.type, event.payload)

    await _service(project, [], on_call=replay).run(_free(), ConversationState())
    _assert_no_secret_on_disk(project)
    (log,) = _runs(project).glob("*.ndjson")
    text = log.read_text(encoding="utf-8")
    assert text.count("[REDACTED]") >= 3
    assert '"tool_name": "Read"' in text  # non-secret events still logged


async def test_failed_turn_error_is_redacted(project: Path) -> None:  # noqa: F811
    def boom() -> None:
        raise RuntimeError(f"401 from provider: invalid key {FAKE_SK}")

    await _service(project, [], on_call=boom).run(_free(), ConversationState())
    _assert_no_secret_on_disk(project)
    assert _only_record(project)["error"] == "401 from provider: invalid key [REDACTED]"


# -- MAE-200: per-step runtime/model/usage on chained runs ---------------------


def _step(index: int, agent: str, runtime: str, model: str, **extra: Any) -> dict[str, Any]:
    return {
        "index": index,
        "agent": agent,
        "agent_id": agent,
        "runtime": runtime,
        "model": model,
        "tokens": {"input": 10 * index, "output": index},
        "cost": 0.01 * index,
        "is_error": False,
        **extra,
    }


def _finalize_chain(
    tmp_path: Path,
    steps: list[dict[str, Any]],
    *,
    runtime: str | None,
    model: str | None,
    outcome_runtime: str | None = None,
    outcome_model: str | None = None,
    is_error: bool = False,
    **meta: Any,
) -> dict[str, Any]:
    """Finalize a record whose turn result is a chain with ``steps``; return the YAML.

    ``runtime``/``model`` are the request's pins; ``outcome_*`` (default: the
    pins) are what TurnService reported; ``meta`` adds result metadata.
    """
    from open_maestro.turns.records import RunRecorder

    record = RunRecord(id="CHAIN1", runtime=runtime, model=model)
    store = RunRecordStore(tmp_path)
    result = AgentResult(
        text="# Chain result",
        input_tokens=sum(s["tokens"]["input"] for s in steps),
        output_tokens=sum(s["tokens"]["output"] for s in steps),
        cost_usd=sum(s["cost"] or 0 for s in steps),
        is_error=is_error,
        metadata={"chain": True, "steps": steps, "critic_verdict": "BLOCK", **meta},
    )
    with RunRecorder(store, EventBus(), record) as recorder:
        recorder.outcome = TurnOutcome(
            run_id="CHAIN1",
            result=result,
            runtime=outcome_runtime or runtime,
            model=outcome_model or model,
            executed=True,
        )
    return yaml.safe_load(store.path("CHAIN1").read_text(encoding="utf-8"))


def test_chained_record_lists_steps_and_totals(tmp_path: Path) -> None:
    data = _finalize_chain(
        tmp_path,
        [
            _step(1, "research", "claude-cli", "claude-haiku"),
            _step(2, "code-critic", "claude-cli", "claude-haiku", verdict="BLOCK"),
        ],
        runtime="claude-cli",
        model="claude-haiku",
    )
    assert [(s["index"], s["agent"], s["runtime"], s["model"]) for s in data["steps"]] == [
        (1, "research", "claude-cli", "claude-haiku"),
        (2, "code-critic", "claude-cli", "claude-haiku"),
    ]
    assert data["steps"][0]["tokens"] == {"input": 10, "output": 1}
    assert data["steps"][1]["verdict"] == "BLOCK"
    assert data["tokens"] == {"input": 30, "output": 3}
    assert data["cost"] == pytest.approx(0.03)
    assert data["critic_verdict"] == "BLOCK"
    assert (data["runtime"], data["model"], data["runtime_mismatch"]) == (
        "claude-cli",
        "claude-haiku",
        False,
    )


def test_chain_off_the_pin_is_flagged_not_hidden(tmp_path: Path) -> None:
    """qa-003 D-1: the pin said claude-cli but the steps ran on kimi-cli."""
    data = _finalize_chain(
        tmp_path,
        [
            _step(1, "research", "kimi-cli", "kimi-code/kimi-for-coding"),
            _step(2, "code-critic", "kimi-cli", "kimi-code/kimi-for-coding"),
        ],
        runtime="claude-cli",
        model="claude-haiku",
    )
    assert (data["runtime"], data["model"]) == ("claude-cli", "claude-haiku")
    assert data["runtime_mismatch"] is True
    assert {s["runtime"] for s in data["steps"]} == {"kimi-cli"}


def test_unpinned_uniform_chain_reports_what_ran(tmp_path: Path) -> None:
    data = _finalize_chain(
        tmp_path,
        [_step(1, "research", "kimi-cli", "kimi-k2"), _step(2, "qa", "kimi-cli", "kimi-k2")],
        runtime=None,
        model=None,
    )
    assert (data["runtime"], data["model"], data["runtime_mismatch"]) == (
        "kimi-cli",
        "kimi-k2",
        False,
    )


def test_unpinned_mixed_chain_is_informational_not_a_mismatch(tmp_path: Path) -> None:
    """LOW: cost-selected steps on several runtimes are expected when unpinned."""
    data = _finalize_chain(
        tmp_path,
        [_step(1, "research", "kimi-cli", "kimi-k2"), _step(2, "qa", "claude-cli", "claude-haiku")],
        runtime=None,
        model=None,
    )
    assert (data["mixed_runtimes"], data["runtime_mismatch"]) == (True, False)


def test_model_swap_on_pinned_runtime_is_recorded(tmp_path: Path) -> None:
    """HIGH-1: a quota swap on the pinned runtime shows the replacement model."""
    data = _finalize_chain(
        tmp_path,
        [_step(1, "research", "claude-cli", "claude-sonnet")],
        runtime="claude-cli",
        model="claude-haiku",
        outcome_model="claude-sonnet",
        model_fallback={"from": "claude-haiku", "runtime": "claude-cli", "model": "claude-sonnet"},
    )
    assert (data["runtime"], data["model"]) == ("claude-cli", "claude-sonnet")
    assert (data["model_swapped"], data["runtime_mismatch"]) == (True, False)


def test_single_agent_swap_reports_the_replacement(tmp_path: Path) -> None:
    """HIGH-1: no steps, so the outcome's runtime/model are the record's."""
    data = _finalize_chain(
        tmp_path,
        [],
        runtime=None,
        model=None,
        outcome_runtime="openai-sdk",
        outcome_model="kimi-k3",
        model_fallback={"from": "deepseek-flash", "runtime": "openai-sdk", "model": "kimi-k3"},
    )
    assert (data["runtime"], data["model"], data["model_swapped"]) == (
        "openai-sdk",
        "kimi-k3",
        True,
    )


def test_pinned_runtime_without_a_model_fails_with_the_reason(tmp_path: Path) -> None:
    reason = "pinned runtime 'kimi-cli' has no usable model: kimi-k2 quota exhausted (402)"
    data = _finalize_chain(
        tmp_path, [], runtime="kimi-cli", model=None, is_error=True, error=reason
    )
    assert (data["status"], data["error"]) == ("failed", reason)


def test_usage_partial_is_recorded(tmp_path: Path) -> None:
    """HIGH-2 / D-7: kimi reported nothing, claude 0.01: the total is a lower bound."""
    data = _finalize_chain(
        tmp_path,
        [
            _step(1, "research", "kimi-cli", "kimi-k2", cost=None),
            _step(2, "qa", "claude-cli", "claude-haiku"),
        ],
        runtime=None,
        model=None,
        usage_partial=True,
    )
    assert data["usage_partial"] is True
    assert data["cost"] == pytest.approx(0.02)


async def test_notices_are_copied_into_the_record(tmp_path: Path) -> None:
    from open_maestro.turns.records import RunRecorder

    bus = EventBus()
    store = RunRecordStore(tmp_path)
    with RunRecorder(store, bus, RunRecord(id="N1")) as recorder:
        await bus.emit("notice", {"run_id": "N1", "level": "warning", "message": "pin swapped"})
        await bus.emit("notice", {"run_id": "OTHER", "level": "warning", "message": "not mine"})
        recorder.outcome = TurnOutcome(run_id="N1", result=AgentResult(text="ok"), executed=True)
    data = yaml.safe_load(store.path("N1").read_text(encoding="utf-8"))
    assert data["notices"] == ["pin swapped"]


def test_runtime_only_pin_with_per_step_models_is_not_a_mismatch(tmp_path: Path) -> None:
    data = _finalize_chain(
        tmp_path,
        [
            _step(1, "research", "claude-cli", "claude-haiku"),
            _step(2, "engineer", "claude-cli", "claude-sonnet"),
        ],
        runtime="claude-cli",
        model=None,
    )
    assert (data["runtime"], data["runtime_mismatch"]) == ("claude-cli", False)


def test_records_without_steps_still_load(tmp_path: Path) -> None:
    """Records written before MAE-200 have no ``steps``/``runtime_mismatch``."""
    store = RunRecordStore(tmp_path)
    store.runs_dir.mkdir(parents=True)
    legacy = {
        "id": "OLD1",
        "surface": "ui",
        "status": "completed",
        "started": "2026-11-30T19:50:09.730258Z",
        "runtime": "claude-cli",
        "model": "claude-haiku",
        "tokens": None,
        "cost": None,
    }
    store.path("OLD1").write_text(yaml.safe_dump(legacy), encoding="utf-8")
    loaded = store.get("OLD1")
    assert loaded is not None
    assert loaded.steps == [] and loaded.runtime_mismatch is False
    assert loaded.notices == [] and not loaded.usage_partial and not loaded.mixed_runtimes
    assert [r.id for r in store.list_recent()] == ["OLD1"]


def test_awaiting_record_written_before_s3_loads_unanswered(tmp_path: Path) -> None:
    """Why: MAE-272/AC3: ``answered_by/at/count`` are additive (e2.1 S3).
    What: an awaiting_input record with no answered_* keys loads as today
    (status, awaiting 2) with answered_by/at null and answered_count 0, and an
    amended one round-trips its aware answered_at. Test: this test."""
    store = RunRecordStore(tmp_path)
    store.runs_dir.mkdir(parents=True)
    legacy = {
        "id": "OLD2",
        "surface": "ui",
        "status": "awaiting_input",
        "started": "2026-12-03T10:00:00Z",
        "awaiting": 2,
    }
    store.path("OLD2").write_text(yaml.safe_dump(legacy), encoding="utf-8")
    loaded = store.get("OLD2")
    assert loaded is not None
    assert loaded.status is RunStatus.AWAITING_INPUT and loaded.awaiting == 2
    assert (loaded.answered_by, loaded.answered_at, loaded.answered_count) == (None, None, 0)
    store.amend("OLD2", lambda r: setattr(r, "answered_at", datetime(2026, 12, 3, 10, 5)))
    amended = store.get("OLD2")
    assert amended is not None
    assert amended.answered_at == datetime(2026, 12, 3, 10, 5, tzinfo=UTC)


def _gate(verdict: str, **extra: Any) -> dict[str, Any]:
    return {
        "verdict": verdict,
        "critic": "code-critic",
        "scope": "chain",
        "mode": "advisory",
        "step_agent": "engineer",
        "files": ["src/app.py"],
        "findings": [{"loc": "src/app.py:12", "text": "hardcoded secret"}],
        **extra,
    }


async def _record_with_gates(
    tmp_path: Path, gates: list[dict[str, Any]], *, meta_verdict: str | None = None
) -> dict[str, Any]:
    from open_maestro.turns.records import RunRecorder

    bus = EventBus()
    store = RunRecordStore(tmp_path)
    meta = {"critic_verdict": meta_verdict} if meta_verdict else {}
    with RunRecorder(store, bus, RunRecord(id="G1")) as recorder:
        for payload in gates:
            await bus.emit("chain.critic_gate", {"run_id": "G1", **payload})
        await bus.emit("chain.critic_gate", {"run_id": "OTHER", **_gate("BLOCK")})
        recorder.outcome = TurnOutcome(
            run_id="G1", result=AgentResult(text="ok", metadata=meta), executed=True
        )
    return yaml.safe_load(store.path("G1").read_text(encoding="utf-8"))


class TestCriticGates:
    """e2 B1.2: ``critic_gates[]`` on the record (DN-e2-4) and the verdict (DN-e2-5, MAE-204)."""

    async def test_gates_are_collected_from_events_in_order(self, tmp_path: Path) -> None:
        data = await _record_with_gates(
            tmp_path, [_gate("WARN", step=1, total=2), _gate("APPROVE", step=2, total=2)]
        )
        gates = data["critic_gates"]
        assert [(g["n"], g["verdict"], g["step"]) for g in gates] == [
            (1, "WARN", 1),
            (2, "PASS", 2),
        ]
        assert gates[0]["findings"] == [{"loc": "src/app.py:12", "text": "hardcoded secret"}]
        assert gates[0]["files"] == ["src/app.py"]
        assert "run_id" not in gates[0]
        assert data["critic_verdict"] == "WARN"  # the worst gate

    async def test_a_block_gate_wins_over_milder_metadata(self, tmp_path: Path) -> None:
        data = await _record_with_gates(tmp_path, [_gate("BLOCK")], meta_verdict="APPROVE")
        assert data["critic_verdict"] == "BLOCK"

    async def test_a_gateless_block_is_not_outranked_by_a_milder_gate(self, tmp_path: Path) -> None:
        """MAE-204: a planner-chosen critic step emits no gate (spec v0.2 §1); its
        BLOCK reaches the result metadata via the step rows and must survive a
        WARN gate from another step's critic pass."""
        data = await _record_with_gates(tmp_path, [_gate("WARN")], meta_verdict="BLOCK")
        assert [g["verdict"] for g in data["critic_gates"]] == ["WARN"]
        assert data["critic_verdict"] == "BLOCK"

    async def test_metadata_verdict_without_a_gate_is_kept(self, tmp_path: Path) -> None:
        """The demo's ``rulings`` turn sets ``critic_verdict: PASS`` with no gate event."""
        data = await _record_with_gates(tmp_path, [], meta_verdict="PASS")
        assert data["critic_gates"] == []
        assert data["critic_verdict"] == "PASS"

    async def test_metadata_approve_is_written_as_pass(self, tmp_path: Path) -> None:
        data = await _record_with_gates(tmp_path, [], meta_verdict="APPROVE")
        assert data["critic_verdict"] == "PASS"

    async def test_a_malformed_gate_event_is_skipped(self, tmp_path: Path) -> None:
        data = await _record_with_gates(tmp_path, [{"verdict": "maybe"}, _gate("WARN")])
        assert [(g["n"], g["verdict"]) for g in data["critic_gates"]] == [(1, "WARN")]

    async def test_gates_survive_a_cancelled_run(self, tmp_path: Path) -> None:
        from open_maestro.turns.records import RunRecorder

        bus = EventBus()
        store = RunRecordStore(tmp_path)
        with pytest.raises(asyncio.CancelledError):
            with RunRecorder(store, bus, RunRecord(id="C1")):
                await bus.emit("chain.critic_gate", {"run_id": "C1", **_gate("BLOCK")})
                raise asyncio.CancelledError
        data = yaml.safe_load(store.path("C1").read_text(encoding="utf-8"))
        assert data["status"] == "cancelled"
        assert data["critic_verdict"] == "BLOCK"
        assert len(data["critic_gates"]) == 1

    def test_record_written_before_e2_normalises_approve_on_read(self, tmp_path: Path) -> None:
        store = RunRecordStore(tmp_path)
        store.runs_dir.mkdir(parents=True)
        legacy = {
            "id": "OLD2",
            "status": "completed",
            "started": "2026-11-30T19:50:09.730258Z",
            "critic_verdict": "APPROVE",
            "steps": [{"index": 1, "agent": "code-critic", "verdict": "approve"}],
        }
        path = store.path("OLD2")
        path.write_text(yaml.safe_dump(legacy), encoding="utf-8")
        loaded = store.get("OLD2")
        assert loaded is not None
        assert loaded.critic_verdict == "PASS"
        assert loaded.steps[0].verdict == "PASS"
        assert loaded.critic_gates == [] and loaded.git_head is None
        # Normalised on read, never rewritten.
        assert yaml.safe_load(path.read_text(encoding="utf-8"))["critic_verdict"] == "APPROVE"

    def test_an_unknown_stored_verdict_reads_as_null(self, tmp_path: Path) -> None:
        assert RunRecord(id="X", critic_verdict="maybe").critic_verdict is None

    def test_scripted_demo_payload_round_trips(self) -> None:
        """The design-001 ``chain.critic_gate`` of the demo script is a valid gate."""
        from open_maestro.turns.critic_gates import CriticGate

        script = Path(__file__).resolve().parent.parent / "src/open_maestro/ui/demo/script.yaml"
        turns = yaml.safe_load(script.read_text(encoding="utf-8"))["turns"]
        (payload,) = [
            e["payload"]
            for t in turns
            for e in t.get("events", [])
            if e["type"] == "chain.critic_gate"
        ]
        gate = CriticGate.from_event(1, payload)
        assert gate is not None
        dumped = gate.model_dump(mode="json", exclude_unset=True)
        assert dumped == {**payload, "n": 1}
        assert gate.verdict == "WARN" and len(gate.findings) == 2


# -- e3 S4 (MAE-295, DN-e3.6): per-step cost_basis and follow-up attribution ---


def _finalize_single(
    tmp_path: Path, *, runtime: str, cost: float | None, **meta: Any
) -> dict[str, Any]:
    """Finalize a single-call (no steps) record on ``runtime``; return the YAML."""
    from open_maestro.turns.records import RunRecorder

    store = RunRecordStore(tmp_path)
    result = AgentResult(text="ok", cost_usd=cost, input_tokens=5, output_tokens=2, metadata=meta)
    with RunRecorder(store, EventBus(), RunRecord(id="ONE1")) as recorder:
        recorder.outcome = TurnOutcome(
            run_id="ONE1", result=result, runtime=runtime, model="m", executed=True
        )
    return yaml.safe_load(store.path("ONE1").read_text(encoding="utf-8"))


class TestCostBasis:
    """MAE-295/AC2-AC3: every new step says how its cost was obtained."""

    @pytest.mark.parametrize(
        ("runtime", "meta", "expected"),
        [
            ("claude-cli", {"cost_basis": "notional"}, "notional"),
            ("claude-cli", {"cost_basis": "reported"}, "reported"),
            ("openai-sdk", {}, "estimated"),
            ("scripted", {}, "scripted"),
            # A runtime that does not say, and has no fixed basis.
            ("kimi-cli", {}, "unknown"),
            # A value outside the vocabulary is not trusted.
            ("claude-cli", {"cost_basis": "free"}, "unknown"),
        ],
    )
    def test_single_call_record_basis(
        self, tmp_path: Path, runtime: str, meta: dict[str, Any], expected: str
    ) -> None:
        data = _finalize_single(tmp_path, runtime=runtime, cost=0.02, **meta)
        assert data["cost_basis"] == expected
        assert data["steps"] == []

    def test_no_cost_is_unknown(self, tmp_path: Path) -> None:
        data = _finalize_single(tmp_path, runtime="scripted", cost=None)
        assert data["cost_basis"] == "unknown"

    def test_chain_on_two_runtimes_is_mixed_per_step(self, tmp_path: Path) -> None:
        """A claude-cli planner (login) and openai-sdk steps: each step keeps its basis."""
        data = _finalize_chain(
            tmp_path,
            [
                _step(1, "planner", "claude-cli", "claude-haiku", cost_basis="notional"),
                _step(2, "research", "openai-sdk", "deepseek-flash"),
                _step(3, "qa", "openai-sdk", "deepseek-flash", cost=None),
            ],
            runtime=None,
            model=None,
        )
        assert [s["cost_basis"] for s in data["steps"]] == ["notional", "estimated", None]
        assert data["cost_basis"] == "mixed"
        assert data["mixed_runtimes"] is True

    def test_uniform_chain_takes_the_single_basis(self, tmp_path: Path) -> None:
        data = _finalize_chain(
            tmp_path,
            [_step(1, "research", "scripted", "m"), _step(2, "qa", "scripted", "m")],
            runtime=None,
            model=None,
        )
        assert [s["cost_basis"] for s in data["steps"]] == ["scripted", "scripted"]
        assert data["cost_basis"] == "scripted"

    def test_chain_step_copies_the_runtime_basis(self) -> None:
        """The chain's step row carries the call's ``metadata["cost_basis"]``."""
        from open_maestro.orchestrator.chain import call_usage

        result = AgentResult(text="", cost_usd=0.1, metadata={"cost_basis": "notional"})
        assert call_usage("m", result)["cost_basis"] == "notional"

    def test_record_written_before_s4_reads_unknown(self, tmp_path: Path) -> None:
        """MAE-295/AC3: old records load unchanged, basis unknown, milestone kept."""
        store = RunRecordStore(tmp_path)
        store.runs_dir.mkdir(parents=True)
        legacy = {
            "id": "OLD3",
            "status": "completed",
            "started": "2026-11-30T09:41:00Z",
            "epic_id": "default",
            "milestone_id": "design-blueprint",
            "runtime": "claude-cli",
            "cost": 0.3,
            "steps": [{"index": 1, "agent": "qa", "runtime": "claude-cli", "cost": 0.3}],
        }
        store.path("OLD3").write_text(yaml.safe_dump(legacy), encoding="utf-8")
        loaded = store.get("OLD3")
        assert loaded is not None
        assert loaded.cost_basis == "unknown" and loaded.attributed_from is None
        assert loaded.steps[0].cost_basis is None
        assert (loaded.epic_id, loaded.milestone_id) == ("default", "design-blueprint")

    def test_record_cost_basis_rules(self) -> None:
        from open_maestro.turns.records import cost_basis_of, record_cost_basis

        assert record_cost_basis(["notional", "notional"]) == "notional"
        assert record_cost_basis(["notional", "estimated"]) == "mixed"
        assert record_cost_basis(["scripted", None]) == "mixed"
        assert record_cost_basis([None]) == record_cost_basis([]) == "unknown"
        assert cost_basis_of("openai-sdk", None, None) is None


class TestAttribution:
    """MAE-295/AC1: a follow-up's record carries its source's epic/milestone."""

    def test_attribution_wins_over_state_and_names_the_source(self) -> None:
        from open_maestro.turns.models import Attribution
        from open_maestro.turns.records import RunRecorder

        state = ConversationState(current_epic_id="other", current_milestone_id="elsewhere")
        req = TurnRequest(
            text="fix it",
            attribution=Attribution("SRC1", "default", "design-blueprint"),
        )
        rec = RunRecorder.for_turn(Path("/nonexistent"), EventBus(), "R1", req, state).record
        assert (rec.epic_id, rec.milestone_id, rec.attributed_from) == (
            "default",
            "design-blueprint",
            "SRC1",
        )
        assert rec.prompt_id is None

    def test_free_form_without_attribution_stays_unattributed(self) -> None:
        from open_maestro.turns.records import RunRecorder

        state = ConversationState(current_epic_id="default", current_milestone_id="m")
        rec = RunRecorder.for_turn(
            Path("/nonexistent"), EventBus(), "R2", TurnRequest(text="x"), state
        ).record
        assert (rec.epic_id, rec.milestone_id, rec.attributed_from) == (None, None, None)


class TestCostBasisCoverage:
    """Review follow-ups: every path that writes priced steps says their basis."""

    def test_critic_on_another_basis_is_unknown(self) -> None:
        """A chain step's cost includes its critic pass; mixed passes are not relabelled."""
        from open_maestro.orchestrator.chain import step_basis

        def result(own: float | None, critic: dict[str, Any] | None, **meta: Any) -> AgentResult:
            if critic:
                meta["critic_usage"] = critic
            return AgentResult(text="", cost_usd=own, metadata=meta)

        notional_critic = {"runtime": "claude-cli", "cost": 0.2, "cost_basis": "notional"}
        assert step_basis("openai-sdk", result(0.1, notional_critic)) is None
        assert step_basis("claude-cli", result(0.1, notional_critic, cost_basis="notional")) == (
            "notional"
        )
        assert step_basis("openai-sdk", result(0.1, None)) == "estimated"
        assert step_basis("openai-sdk", result(None, notional_critic)) == "notional"
        scripted_critic = {"runtime": "scripted", "cost": 0.0}
        assert step_basis("scripted", result(0.1, scripted_critic)) == "scripted"

    def test_an_explicit_unknown_step_basis_is_not_relabelled(self, tmp_path: Path) -> None:
        data = _finalize_chain(
            tmp_path,
            [
                _step(1, "research", "openai-sdk", "m", cost_basis=None),
                _step(2, "qa", "openai-sdk", "m"),
            ],
            runtime=None,
            model=None,
        )
        assert [s["cost_basis"] for s in data["steps"]] == [None, "estimated"]
        assert data["cost_basis"] == "mixed"

    def test_a_bogus_step_basis_keeps_the_row(self, tmp_path: Path) -> None:
        data = _finalize_chain(
            tmp_path,
            [_step(1, "research", "scripted", "m", cost_basis="free")],
            runtime=None,
            model=None,
        )
        assert len(data["steps"]) == 1 and data["steps"][0]["cost_basis"] is None

    @pytest.mark.parametrize("basis", ["subscription", "", 3, None])
    def test_a_bogus_record_basis_keeps_the_run(self, tmp_path: Path, basis: Any) -> None:
        """Critique M3: an unknown record-level basis reads as unknown, like a
        step's; the run stays in Runs, the rollup and prune."""
        store = RunRecordStore(tmp_path)
        store.runs_dir.mkdir(parents=True)
        doc = {"id": "R1", "status": "completed", "cost": 0.1, "cost_basis": basis}
        (store.runs_dir / "R1.yaml").write_text(yaml.safe_dump(doc), encoding="utf-8")
        record = store.get("R1")
        assert record is not None and record.cost_basis == "unknown"
        assert [r.id for r in store.list_recent()] == ["R1"]

    def test_review_record_steps_and_total_carry_the_basis(self) -> None:
        """``maestro --review`` records are built by ``complete_record``, not the recorder."""
        from open_maestro.review import run_record
        from open_maestro.review.blueprint import DeepReviewResult, _add_persona_usage

        class _Runtime:
            runtime_name = "claude-cli"

        review = DeepReviewResult(doc=Path("docs/x.md"))
        out = AgentResult(text="", cost_usd=0.3, metadata={"cost_basis": "notional"})
        _add_persona_usage(review, "blind-reader", _Runtime(), "claude-haiku", out)  # type: ignore[arg-type]
        assert review.persona_usage["blind-reader"]["cost_basis"] == "notional"
        review.persona_usage["fidelity"] = {"runtime": "scripted", "cost": 0.1, "is_error": False}
        rec = RunRecord(id="REV1", surface="cli-review")
        run_record.complete_record(rec, review, gate_passed=True)
        assert [s.cost_basis for s in rec.steps] == ["notional", "scripted"]
        assert rec.cost_basis == "mixed"
