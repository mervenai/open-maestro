"""Console runs: launch, single flight, cancel, dry run, records, catalogue
(MAE-123, MAE-124, MAE-126, MAE-129; design §7.8, §7.9, §7.11)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("sse_starlette")

from fastapi.responses import JSONResponse  # noqa: E402
from ui_console_support import (  # noqa: E402
    ASK_TURN,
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

from open_maestro.events.bus import EventBus  # noqa: E402
from open_maestro.turns.lock import RunLock  # noqa: E402


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """Why/What: the initialised fixture project (cwd). Test: fixture."""
    init_project(tmp_path)
    return tmp_path


@pytest.fixture
def fast_script(project: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Why/What: the 3-turn script (design-001, rulings, ask) with delays zeroed."""
    path = write_script(project, [design_turn(), RULINGS_TURN, ASK_TURN])
    monkeypatch.setenv("OPEN_MAESTRO_SCRIPT", str(path))
    monkeypatch.setenv("OPEN_MAESTRO_SCRIPT_FAST", "1")
    return path


@pytest.fixture
def slow_script(project: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Why/What: a script whose turns sleep 30 s (FAST off) so a run stays active."""
    path = write_script(project, [slow_turn("ask"), slow_turn("design-001")])
    monkeypatch.setenv("OPEN_MAESTRO_SCRIPT", str(path))
    monkeypatch.delenv("OPEN_MAESTRO_SCRIPT_FAST", raising=False)
    return path


def _captured(events: list[tuple[str, dict[str, Any]]]):
    def handler(event: str, payload: dict[str, Any]) -> None:
        events.append((event, payload))

    return handler


async def test_launch_prompt_returns_202_and_records_ui_run(
    project: Path, fast_script: Path
) -> None:
    """Why: POST /api/runs answers at once and the turn runs through TurnService.
    What: 202 with a 26-char ULID; run.started then run.completed on the bus;
    the record is surface "ui", prompt design-001, with the input answers applied.
    Test: this test."""
    seen: list[tuple[str, dict[str, Any]]] = []
    handler = _captured(seen)
    EventBus().on("*", handler)
    try:
        async with console_client(project) as (client, app):
            resp = await client.post(
                "/api/runs",
                json={
                    "prompt_id": "design-001",
                    "input_answers": {"focus": "claims"},
                    "chain": False,
                },
            )
            assert resp.status_code == 202, resp.text
            run_id = resp.json()["run_id"]
            assert len(run_id) == 26
            record = await wait_run_done(client, app, run_id)
    finally:
        EventBus().off("*", handler)

    assert record["surface"] == "ui"
    assert record["prompt_id"] == "design-001"
    assert record["status"] == "awaiting_input" and record["awaiting"] == 2
    assert record["runtime"] == "scripted" and record["cost"] == 0.0116
    assert record["result_text"].startswith("Contract drafted; 2 questions for the lead.")
    assert "focusing on claims (REST)" in record["prompt"]  # answer + template default
    names = [event for event, payload in seen if payload.get("run_id") == run_id]
    assert names[0] == "run.started" and names[-1] == "run.completed"
    assert names.index("tool.call") < names.index("run.completed")
    completed = [p for e, p in seen if e == "run.completed"][-1]
    assert completed["status"] == "awaiting_input" and completed["awaiting"] == 2
    assert completed["tokens"] == {"input": 1200, "output": 340}
    # MAE-200: run.completed says what ran. MAE-225: design-001 is a read-only
    # (research) handoff, so it records two calls; the repeat spends nothing.
    assert (completed["runtime"], completed["runtime_mismatch"]) == ("scripted", False)
    assert completed["step_count"] == 2
    assert [s["handoff"] for s in record["steps"]] == [True, False]
    assert record["steps"][0]["agent"] == "analyst"
    assert [s["cost"] for s in record["steps"]] == [0.0116, 0.0]
    assert record["runtime_mismatch"] is False
    # Answers are remembered for the next launch (R-2 merge).
    stored = (project / ".open-maestro" / "prompt_inputs.yaml").read_text()
    assert "claims" in stored


async def test_run_sidecar_has_lifecycle_events_and_is_redacted(
    project: Path, fast_script: Path
) -> None:
    """Why: run.started/run.completed must reach the .ndjson sidecar too, and
    secrets in tool payloads never do (MAE-167 redactor, design §7.7).
    What: GET /api/runs/{id}/events lists run.started first and run.completed
    last; the raw secret appears nowhere under .open-maestro/runs/.
    Test: this test."""
    async with console_client(project) as (client, app):
        body = {"prompt_id": "design-001", "input_answers": {"focus": "claims"}, "chain": False}
        run_id = (await client.post("/api/runs", json=body)).json()["run_id"]
        await wait_run_done(client, app, run_id)
        events = (await client.get(f"/api/runs/{run_id}/events")).json()["events"]
    names = [e["event"] for e in events]
    assert names[0] == "run.started" and names[-1] == "run.completed"
    assert "tool.call" in names
    assert [e["seq"] for e in events] == list(range(1, len(events) + 1))
    from ui_console_support import SECRET

    for path in (project / ".open-maestro" / "runs").iterdir():
        assert SECRET not in path.read_text(encoding="utf-8"), path.name


@pytest.mark.parametrize("extra", [{}, {"chain": True, "swarm": True}])
async def test_scripted_console_never_plans_a_chain(
    project: Path, fast_script: Path, extra: dict[str, Any]
) -> None:
    """Why: the SPA's Launch body omits ``chain`` (unset: the console default, on) and
    Ask sends ``chain: true``. On a ``--runtime scripted`` console the chain
    planner then consumed the scripted turn and ran each chain step on a
    cost-selected real runtime (claude-cli), escaping the pin: real tokens on a
    demo console, and a failed run instead of the scripted outcome.
    What: a launch exactly as the SPA sends it runs the scripted turn itself:
    no ``chain.*``/``swarm.*`` events, and the turn's tool calls are recorded.
    Test: this test (both the omitted and the explicit ``chain: true`` body)."""
    async with console_client(project) as (client, app):
        body = {"prompt_id": "design-001", "input_answers": {"focus": "claims"}, **extra}
        run_id = (await client.post("/api/runs", json=body)).json()["run_id"]
        await wait_run_done(client, app, run_id)
        events = (await client.get(f"/api/runs/{run_id}/events")).json()["events"]
        record = (await client.get(f"/api/runs/{run_id}")).json()
    names = [e["event"] for e in events]
    assert not [n for n in names if n.startswith(("chain.step", "swarm."))], names
    assert "tool.call" in names
    assert record["runtime"] == "scripted"


async def test_live_frames_carry_the_persisted_per_run_seq(
    project: Path, fast_script: Path
) -> None:
    """Why: Run detail merges the persisted log (``GET /api/runs/{id}/events``,
    ``seq`` = 1..N per run) with live SSE frames (``seq`` = the console-wide
    feed counter). With no shared key the two copies never de-duplicated: on a
    second run every line showed twice, and overlapping numbers on a first run
    could collide and hide lines (Slice B integration QA).
    What: every live frame tagged with a run id carries ``run_seq``, equal to
    the ``seq`` the same event has in that run's persisted log, for two runs
    in a row (where the feed seq and the per-run seq diverge).
    Test: this test."""
    async with console_client(project) as (client, app):
        for _ in range(2):
            body = {"text": "hello", "chain": False}
            run_id = (await client.post("/api/runs", json=body)).json()["run_id"]
            await wait_run_done(client, app, run_id)
            persisted = (await client.get(f"/api/runs/{run_id}/events")).json()["events"]
            live = [f for f in app.state.feed.replay(0) if f.get("run_id") == run_id]
            assert [(f["run_seq"], f["event"]) for f in live] == [
                (e["seq"], e["event"]) for e in persisted
            ]
        assert live[0]["seq"] != live[0]["run_seq"]  # the second run: namespaces differ


async def test_second_launch_while_running_is_409_with_holder(
    project: Path, slow_script: Path
) -> None:
    """Why: one run per project (design §7.8).
    What: a second POST while the first runs -> 409 run_in_progress with the
    run id and holder {pid, surface "ui", started}; cancel ends the first.
    Test: this test."""
    async with console_client(project) as (client, app):
        first = (await client.post("/api/runs", json={"text": "slow", "chain": False})).json()[
            "run_id"
        ]
        await wait_for(lambda: RunLock(project).path.exists())
        resp = await client.post("/api/runs", json={"text": "again", "chain": False})
        assert resp.status_code == 409
        body = resp.json()
        assert body["error"] == "run_in_progress" and body["run_id"] == first
        assert body["holder"]["pid"] == os.getpid() and body["holder"]["surface"] == "ui"
        assert_holder_started_iso(body)
        assert (await client.post(f"/api/runs/{first}/cancel")).status_code == 202
        await app.state.runs.wait_idle(timeout=10)


async def test_cancel_marks_cancelled_and_releases_lock(project: Path, slow_script: Path) -> None:
    """Why: Cancel is Esc Esc (MAE-126): the record ends cancelled, the lock goes.
    What: cancel mid-run -> 202; record status cancelled; run.lock removed;
    a second cancel -> 409 not_running; a new launch is accepted again.
    Test: this test."""
    async with console_client(project) as (client, app):
        run_id = (await client.post("/api/runs", json={"text": "slow", "chain": False})).json()[
            "run_id"
        ]
        await wait_for(lambda: RunLock(project).path.exists())
        resp = await client.post(f"/api/runs/{run_id}/cancel")
        assert resp.status_code == 202 and resp.json()["status"] == "cancelling"
        record = await wait_run_done(client, app, run_id)
        assert record["status"] == "cancelled"
        assert not RunLock(project).path.exists()
        assert (await client.post(f"/api/runs/{run_id}/cancel")).status_code == 409
        again = await client.post("/api/runs", json={"text": "slow", "chain": False})
        assert again.status_code == 202
        await client.post(f"/api/runs/{again.json()['run_id']}/cancel")
        await app.state.runs.wait_idle(timeout=10)


async def test_foreign_live_lock_is_409_and_writes_nothing(
    project: Path, fast_script: Path
) -> None:
    """Why: the REPL in another terminal holds the slot (MAE-116 lock).
    What: a live run.lock (this pid, surface repl) -> 409 with that holder and
    no run record is written. Test: this test."""
    with RunLock(project).acquire("repl", "01REPLRUN0000000000000000A"):
        async with console_client(project) as (client, _app):
            resp = await client.post("/api/runs", json={"text": "hi"})
            assert resp.status_code == 409
            assert resp.json()["holder"]["surface"] == "repl"
            assert resp.json()["run_id"] == "01REPLRUN0000000000000000A"
            assert (await client.get("/api/runs")).json() == {"runs": []}


async def test_dry_run_is_recorded_as_dry_run(project: Path, fast_script: Path) -> None:
    """Why: DN-12: dry runs keep a record with no session or model call (MAE-124).
    What: dry_run true -> record dry_run true, no session id, no prompt history.
    Test: this test."""
    async with console_client(project) as (client, app):
        run_id = (
            await client.post(
                "/api/runs", json={"text": "plan it", "dry_run": True, "chain": False}
            )
        ).json()["run_id"]
        record = await wait_run_done(client, app, run_id)
    assert record["dry_run"] is True
    assert record["session_id"] is None
    assert not (project / ".open-maestro" / "prompt_history.yaml").exists()


async def test_ask_pins_reach_the_turn(project: Path, fast_script: Path) -> None:
    """Why: the Ask screen's agent/model/runtime pins and toggles (MAE-124).
    What: agent_id and runtime appear on the record; read_only and swarm are
    accepted; free text replays the script's ``ask`` turn. Test: this test."""
    async with console_client(project) as (client, app):
        run_id = (
            await client.post(
                "/api/runs",
                json={
                    "text": "What is in x?",
                    "agent_id": "analyst",
                    "runtime": "scripted",
                    "read_only": True,
                    "swarm": False,
                    "chain": False,
                },
            )
        ).json()["run_id"]
        record = await wait_run_done(client, app, run_id)
    assert record["agent"] == "analyst"
    assert record["runtime"] == "scripted"
    assert record["result_text"].startswith("Answered.")


@pytest.mark.parametrize(
    ("body", "status"),
    [
        ({}, 422),
        ({"text": "   "}, 422),
        ({"text": "x", "permission_mode": "yolo"}, 422),
        ({"text": "x", "chain": "maybe"}, 422),
        ({"prompt_id": "nope"}, 404),
    ],
)
async def test_bad_launch_bodies(project: Path, fast_script: Path, body: dict, status: int) -> None:
    """Why/What: 422 for a body without a task or with invalid fields (D-6:
    permission_mode only "auto"); 404 unknown_prompt. Test: this test."""
    async with console_client(project) as (client, _app):
        resp = await client.post("/api/runs", json=body)
        assert resp.status_code == status, resp.text
        if status == 404:
            assert resp.json()["error"] == "unknown_prompt"


async def test_uninitialised_project_cannot_launch(tmp_path: Path) -> None:
    """Why/What: no plan -> 404 not_initialized, and nothing is created.
    Test: this test."""
    async with console_client(tmp_path) as (client, _app):
        resp = await client.post("/api/runs", json={"text": "hi"})
        assert resp.status_code == 404 and resp.json()["error"] == "not_initialized"
    assert not (tmp_path / ".open-maestro").exists()


async def test_runs_list_and_detail_errors(project: Path, fast_script: Path) -> None:
    """Why: the Runs screen lists every surface's runs, newest first (MAE-129).
    What: two runs -> listed newest first; unknown or invalid ids -> 404 unknown_run.
    Test: this test."""
    async with console_client(project) as (client, app):
        ids = []
        for text in ("first", "second"):
            run_id = (await client.post("/api/runs", json={"text": text, "chain": False})).json()[
                "run_id"
            ]
            await wait_run_done(client, app, run_id)
            ids.append(run_id)
        runs = (await client.get("/api/runs?limit=10")).json()["runs"]
        assert [r["id"] for r in runs] == list(reversed(ids))
        assert (await client.get("/api/runs?limit=0")).status_code == 422
        for bad in ("01NOPE", "..", "%2E%2E%2Fsecrets"):
            resp = await client.get(f"/api/runs/{bad}")
            assert resp.status_code == 404, bad
        assert (await client.get("/api/runs/01NOPE/events")).status_code == 404


async def test_models_and_agents_catalogues(project: Path) -> None:
    """Why: the Ask pickers (MAE-124).
    What: models non-empty with id/name/runtime/tier/cost_level/available;
    agents list the console registry. Test: this test."""
    async with console_client(project) as (client, _app):
        models = (await client.get("/api/models")).json()["models"]
        agents = (await client.get("/api/agents")).json()["agents"]
    assert models and set(models[0]) == {"id", "name", "runtime", "tier", "cost_level", "available"}
    assert {"id": "analyst", "name": "Analyst", "role": "research"} in agents


async def test_models_reports_the_console_default(project: Path) -> None:
    """Why: a console started with ``--runtime scripted`` (or ``--model``) must
    not be overridden by the first catalogue entry the browser happens to pick;
    the pickers need the console's pin to offer it as the default.
    What: GET /api/models carries ``default: {runtime, model}`` from the
    ConsoleContext (``scripted`` / None in the test console).
    Test: this test."""
    async with console_client(project) as (client, _app):
        body = (await client.get("/api/models")).json()
    # A scripted console never chains (#53), so the toggles default off (MAE-201).
    default = body["default"]
    assert {k: default[k] for k in ("runtime", "model", "chain")} == {
        "runtime": "scripted",
        "model": None,
        "chain": False,
    }


@pytest.mark.parametrize(
    ("console_chain", "expected"), [(None, True), (True, True), (False, False)]
)
async def test_models_chain_default_follows_the_console_flag(
    project: Path, console_chain: bool | None, expected: bool
) -> None:
    """Why/What: MAE-201: Ask/Launch take the chain default from ``--chain/--no-chain``
    (on when not given, as in the REPL), not a hard-coded ``true``.
    Test: this test."""
    ctx = console_context(project)
    ctx.default_runtime, ctx.default_model, ctx.default_chain = (
        "claude-cli",
        "claude-haiku",
        console_chain,
    )
    async with console_client(project, ctx) as (client, _app):
        body = (await client.get("/api/models")).json()
    assert body["default"] == {
        "runtime": "claude-cli",
        "model": "claude-haiku",
        "chain": expected,
        # e2.1 S1 (MAE-198, MAE-214): capabilities and the default's cost tier.
        "chain_supported": True,
        "swarm_supported": True,
        "chain_forced_reason": None,
        "cost_tier": {"tier": "fast", "cost_level": "low"},
    }


@pytest.mark.parametrize(
    ("body", "console_chain", "expected"),
    [
        ({"prompt_id": "design-001"}, None, True),  # default on
        ({"prompt_id": "design-001"}, False, False),  # --no-chain console
        ({"prompt_id": "design-002"}, None, False),  # read-only prompt: off
        ({"prompt_id": "design-002", "chain": True}, None, True),  # explicit wins
        ({"prompt_id": "design-001", "chain": False}, None, False),
        ({"text": "hi"}, None, True),
        ({"text": "hi", "read_only": True}, None, False),
    ],
)
def test_chain_is_set_at_the_request_edge(
    project: Path, body: dict[str, Any], console_chain: bool | None, expected: bool
) -> None:
    """Why: MAE-201: an unset ``chain`` takes the console default (off for
    read-only prompts, qa-003 D-9) at the request-building edge; TurnRequest's
    dataclass default is unchanged. Test: this test."""
    from types import SimpleNamespace

    from open_maestro.agents.registry import AgentRegistry
    from open_maestro.ui.routes.runs import RunBody, _request_for

    ctx = SimpleNamespace(
        registry=AgentRegistry({}),
        default_agent=None,
        default_model="claude-haiku",
        default_runtime="claude-cli",
        default_chain=console_chain,
    )
    built = _request_for(RunBody(**body), SimpleNamespace(ctx=ctx), project)
    assert not isinstance(built, JSONResponse)
    req, _epic, _milestone = built
    assert req.chain is expected
    assert (req.runtime, req.model) == ("claude-cli", "claude-haiku")


def test_scripted_pin_still_forces_chain_off(project: Path) -> None:
    """Why/What: #53 stays intact: an explicit chain on a scripted pin is off. Test: this."""
    from types import SimpleNamespace

    from open_maestro.agents.registry import AgentRegistry
    from open_maestro.ui.routes.runs import RunBody, _request_for

    ctx = SimpleNamespace(
        registry=AgentRegistry({}),
        default_agent=None,
        default_model=None,
        default_runtime="scripted",
        default_chain=True,
    )
    built = _request_for(RunBody(text="hi", chain=True), SimpleNamespace(ctx=ctx), project)
    assert not isinstance(built, JSONResponse)
    assert built[0].chain is False and built[0].swarm is False


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        # qa-003 D-16: kimi-cli was recorded with the console's claude-haiku.
        ({"text": "pin probe: reply OK", "runtime": "kimi-cli"}, ("kimi-cli", "kimi")),
        # Same runtime as the console: its default model still applies.
        ({"text": "hi", "runtime": "claude-cli"}, ("claude-cli", "claude-haiku")),
        # An explicit model always wins.
        ({"text": "hi", "runtime": "kimi-cli", "model": "kimi-k3"}, ("kimi-cli", "kimi-k3")),
        ({"text": "hi"}, ("claude-cli", "claude-haiku")),
    ],
)
def test_runtime_only_pin_never_borrows_another_runtimes_model(
    project: Path, body: dict[str, Any], expected: tuple[str, str]
) -> None:
    """Why: MAE-220 (qa-003 D-16): ``{"runtime": "kimi-cli"}`` on a
    claude-cli/claude-haiku console ran (and recorded) kimi-cli with
    claude-haiku. What: a runtime-only pin on another runtime takes that
    runtime's best model for the prompt (``ModelResolver.select_for_task``).
    Test: this test."""
    from types import SimpleNamespace

    from open_maestro.agents.registry import AgentRegistry
    from open_maestro.ui.routes.runs import RunBody, _request_for

    ctx = SimpleNamespace(
        registry=AgentRegistry({}),
        default_agent=None,
        default_model="claude-haiku",
        default_runtime="claude-cli",
        default_chain=False,
    )
    built = _request_for(RunBody(**body), SimpleNamespace(ctx=ctx), project)
    assert not isinstance(built, JSONResponse)
    req = built[0]
    assert req.runtime == expected[0]
    assert req.model is not None and expected[1] in req.model
    assert "claude" not in req.model or expected[0] == "claude-cli"


def test_runtime_only_pin_without_a_console_model_stays_runtime_only(project: Path) -> None:
    """Why/What: MAE-220: with no console model there is nothing to borrow, so
    a runtime-only pin keeps model None (each step picks its model on that
    runtime, MAE-191) instead of becoming a runtime+model pin. Test: this."""
    from types import SimpleNamespace

    from open_maestro.agents.registry import AgentRegistry
    from open_maestro.ui.routes.runs import RunBody, _request_for

    ctx = SimpleNamespace(
        registry=AgentRegistry({}),
        default_agent=None,
        default_model=None,
        default_runtime="claude-cli",
        default_chain=False,
    )
    built = _request_for(RunBody(text="hi", runtime="kimi-cli"), SimpleNamespace(ctx=ctx), project)
    assert not isinstance(built, JSONResponse)
    assert (built[0].runtime, built[0].model) == ("kimi-cli", None)


async def test_shutdown_cancels_active_run(project: Path, slow_script: Path) -> None:
    """Why: Ctrl+C must not leave a running record or a held lock (§7.8).
    What: close the console mid-run -> record cancelled, lock released.
    Test: this test."""
    from open_maestro.turns.records import RunRecordStore

    async with console_client(project) as (client, _app):
        run_id = (await client.post("/api/runs", json={"text": "slow", "chain": False})).json()[
            "run_id"
        ]
        await wait_for(lambda: RunLock(project).path.exists())
    record = RunRecordStore(project).get(run_id)
    assert record is not None and record.status == "cancelled"
    assert not RunLock(project).path.exists()


async def test_cancel_while_finishing_is_409_and_run_completed_is_logged(
    project: Path, fast_script: Path
) -> None:
    """Why: a cancel racing the end of a run must not cut off run.completed
    (code review finding 5).
    What: cancel() from a run.completed handler returns False; the sidecar
    still ends with run.completed. Test: this test."""
    answers: list[bool] = []
    async with console_client(project) as (client, app):
        manager = app.state.runs

        def on_completed(event: str, payload: dict[str, Any]) -> None:
            answers.append(manager.cancel(payload["run_id"]))

        EventBus().on("run.completed", on_completed)
        try:
            resp = await client.post("/api/runs", json={"text": "hello", "chain": False})
            run_id = resp.json()["run_id"]
            record = await wait_run_done(client, app, run_id)
        finally:
            EventBus().off("run.completed", on_completed)
        events = (await client.get(f"/api/runs/{run_id}/events")).json()["events"]
    assert answers == [False]
    assert record["status"] == "completed"
    assert events[-1]["event"] == "run.completed"


@pytest.mark.parametrize(
    ("pin", "field"),
    [({"runtime": "no-such-runtime"}, "runtime"), ({"model": "no-such-model"}, "model")],
)
async def test_unknown_runtime_or_model_pin_is_422(
    project: Path, fast_script: Path, pin: dict[str, str], field: str
) -> None:
    """Why: MAE-191 review (LOW): a pin binds every step; a typo must not start a run.
    What: POST /api/runs with an unknown runtime/model -> 422 ``unknown_pin``, no record.
    Test: this test."""
    async with console_client(project) as (client, _app):
        resp = await client.post("/api/runs", json={"text": "hi", "chain": False, **pin})
    assert resp.status_code == 422, resp.text
    body = resp.json()
    assert body["error"] == "unknown_pin" and body[field] == pin[field]
    assert not list((project / ".open-maestro" / "runs").glob("*.yaml"))


async def test_known_runtime_pin_is_accepted(project: Path, fast_script: Path) -> None:
    async with console_client(project) as (client, app):
        resp = await client.post(
            "/api/runs", json={"text": "hi", "chain": False, "runtime": "scripted"}
        )
        assert resp.status_code == 202, resp.text
        await wait_run_done(client, app, resp.json()["run_id"])


def test_bare_model_alias_pin_is_known() -> None:
    """Why: MAE-191 review round 2: API pins accept the aliases the REPL/CLI accept.
    What: ``haiku``/``sonnet`` are not unknown pins; a typo still is.
    Test: this test."""
    from open_maestro.ui.routes.runs import unknown_pin

    assert unknown_pin(None, "haiku") is None
    assert unknown_pin(None, "sonnet") is None
    assert unknown_pin(None, "no-such-model") is not None
