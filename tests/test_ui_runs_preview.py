"""``POST /api/runs/preview`` and the ``GET /api/models`` capability flags (e2.1 S1).

Why: MAE-201 / MAE-199 (DN-e2.1-4): the Launch confirm sheet shows, before
approval and for free, what the launch will run: the mode (single, research ->
writer hand-off, chain), each agent with its runtime and model, and why chain
is forced off. MAE-198 / MAE-214: ``GET /api/models`` says whether this console
can chain or swarm and rates the console default's cost.

What: the preview of a hand-off prompt equals the steps the launch records; a
chain request on a scripted console is forced off with the reason; free text
with no agent is ``expected``; a chain preview quotes the last planner cost;
the refusals match ``POST /api/runs``; nothing is written.

Test: ``pytest tests/test_ui_runs_preview.py``.
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("sse_starlette")

from ui_console_support import (  # noqa: E402
    ASK_TURN,
    DESIGN_LAUNCH,
    console_client,
    console_context,
    design_turn,
    init_project,
    wait_run_done,
    write_script,
)

from open_maestro.orchestrator.preview import SCRIPTED_CHAIN_REASON  # noqa: E402
from open_maestro.turns.records import RunRecord, RunRecordStore, RunStep  # noqa: E402
from open_maestro.ui.routes import runs as runs_route  # noqa: E402


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    init_project(tmp_path)
    script = write_script(tmp_path, [design_turn(), ASK_TURN])
    monkeypatch.setenv("OPEN_MAESTRO_SCRIPT", str(script))
    monkeypatch.setenv("OPEN_MAESTRO_SCRIPT_FAST", "1")
    return tmp_path


async def test_handoff_preview_equals_the_launched_steps(project: Path) -> None:
    """MAE-199 AC1 / X-2: design-001's read-only hint (analyst) asked to write
    a file previews as a hand-off; the launch records the same agents."""
    async with console_client(project) as (client, app):
        resp = await client.post("/api/runs/preview", json=DESIGN_LAUNCH)
        assert resp.status_code == 200, resp.text
        preview = resp.json()
        run_id = (await client.post("/api/runs", json=DESIGN_LAUNCH)).json()["run_id"]
        record = await wait_run_done(client, app, run_id)
    assert preview["mode"] == "handoff"
    assert [(s["agent"], s["role"]) for s in preview["steps"]] == [
        ("analyst", "research"),
        ("engineer", "writer"),
    ]
    assert {s["runtime"] for s in preview["steps"]} == {"scripted"}
    assert preview["chain"] is False and preview["expected"] is False
    assert preview["planner_estimate"] is None
    assert [s["agent"] for s in record["steps"]] == [s["agent"] for s in preview["steps"]]


async def test_chain_request_on_a_scripted_console_is_forced_off(project: Path) -> None:
    """MAE-201 AC1: why chain is off is on the sheet; the launch agrees (AC2:
    one step on the confirmed runtime)."""
    body = {**DESIGN_LAUNCH, "chain": True}
    async with console_client(project) as (client, _app):
        preview = (await client.post("/api/runs/preview", json=body)).json()
    assert preview["chain"] is False
    assert preview["chain_forced_off"] is True
    assert preview["chain_forced_reason"] == SCRIPTED_CHAIN_REASON
    assert preview["mode"] == "handoff"


async def test_chain_not_requested_is_not_forced_off(project: Path) -> None:
    async with console_client(project) as (client, _app):
        preview = (await client.post("/api/runs/preview", json=DESIGN_LAUNCH)).json()
    assert (preview["chain"], preview["chain_forced_off"]) == (False, False)
    assert preview["chain_forced_reason"] is None


async def test_console_dry_run_previews_no_handoff(project: Path) -> None:
    """A ``--dry-run`` (or ``--show-plan``) console never hands off, whatever
    the body says (``TurnService._dry_run``)."""
    for flag in ("dry_run", "show_plan"):
        async with console_client(project, console_context(project, **{flag: True})) as (
            client,
            _app,
        ):
            preview = (await client.post("/api/runs/preview", json=DESIGN_LAUNCH)).json()
        assert preview["mode"] == "single", flag
        assert [s["agent"] for s in preview["steps"]] == ["analyst"]


async def test_unpinned_runtime_with_an_open_session_is_expected(project: Path) -> None:
    """With no runtime pin, whether the run resumes the open session (and so
    drops the transcript the writer is ranked on) is the router's call."""
    ctx = console_context(project)
    ctx.default_runtime = None
    async with console_client(project, ctx) as (client, app):
        fresh = (await client.post("/api/runs/preview", json=DESIGN_LAUNCH)).json()
        app.state.runs.state.session_id = "sess-1"
        resumable = (await client.post("/api/runs/preview", json=DESIGN_LAUNCH)).json()
    assert fresh["expected"] is False
    assert resumable["expected"] is True
    assert fresh["steps"][0]["runtime"] is None


async def test_free_text_without_an_agent_is_expected(project: Path) -> None:
    """M-8: X-2 is claimed for playbook prompts only; an Ask turn's preview is
    "expected", with or without an agent picked."""
    body = {"text": "What does the claims service do?", "chain": False}
    async with console_client(project) as (client, _app):
        routed = (await client.post("/api/runs/preview", json=body)).json()
        pinned = (
            await client.post("/api/runs/preview", json={**body, "agent_id": "analyst"})
        ).json()
        playbook = (await client.post("/api/runs/preview", json=DESIGN_LAUNCH)).json()
    assert routed["mode"] == "single" and routed["expected"] is True
    assert pinned["steps"][0]["agent"] == "analyst" and pinned["expected"] is True
    assert playbook["expected"] is False


async def test_chain_preview_quotes_the_last_planner_cost(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """DN-e2.1-4: with Chain on the sheet quotes the planner's last cost."""
    monkeypatch.setattr("open_maestro.orchestrator.preview.script_supports_chain", lambda: True)
    store = RunRecordStore(project)
    store.finalize(
        RunRecord(
            id="01JPLANNERRUN0000000000000",
            status="completed",
            surface="ui",
            steps=[
                RunStep(index=1, agent="planner", cost=0.0123),
                RunStep(index=2, agent="engineer", cost=0.2),
            ],
        )
    )
    body = {"text": "Build the claims intake validator", "agent_id": "engineer", "chain": True}
    async with console_client(project) as (client, _app):
        preview = (await client.post("/api/runs/preview", json=body)).json()
    assert preview["mode"] == "chain" and preview["chain"] is True
    # DN-e2.1-4: the planner picks every step at run time; none is named here.
    assert preview["steps"] == []
    assert preview["planner_estimate"] == pytest.approx(0.0123)


async def test_planner_cost_is_rescanned_only_after_a_write(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Debounced previews do not re-read every record: the last chained run's
    planner cost is cached until the runs directory changes."""
    monkeypatch.setattr("open_maestro.orchestrator.preview.script_supports_chain", lambda: True)
    scans: list[Path] = []
    real = runs_route.last_planner_cost

    def counting(root: Path, **kw: int) -> float | None:
        scans.append(root)
        return real(root, **kw)

    monkeypatch.setattr(runs_route, "last_planner_cost", counting)
    store = RunRecordStore(project)
    store.finalize(RunRecord(id="01JPLANNERRUN0000000000001", status="completed", surface="ui"))
    body = {"text": "Build the claims intake validator", "agent_id": "engineer", "chain": True}
    async with console_client(project) as (client, _app):
        first = (await client.post("/api/runs/preview", json=body)).json()
        again = (await client.post("/api/runs/preview", json=body)).json()
        store.finalize(
            RunRecord(
                id="01JPLANNERRUN0000000000002",
                status="completed",
                surface="ui",
                steps=[RunStep(index=1, agent="planner", cost=0.02)],
            )
        )
        after = (await client.post("/api/runs/preview", json=body)).json()
    assert (first["planner_estimate"], again["planner_estimate"]) == (None, None)
    assert after["planner_estimate"] == pytest.approx(0.02)
    assert len(scans) == 2


async def test_preview_refuses_like_the_launch_and_writes_nothing(project: Path) -> None:
    async with console_client(project) as (client, _app):
        unknown = await client.post("/api/runs/preview", json={"prompt_id": "nope"})
        bad_pin = await client.post("/api/runs/preview", json={"text": "x", "runtime": "nope"})
        bad_agent = await client.post("/api/runs/preview", json={"text": "x", "agent_id": "nope"})
        launch_bad_agent = await client.post("/api/runs", json={"text": "x", "agent_id": "nope"})
        empty = await client.post("/api/runs/preview", json={})
        ok = await client.post("/api/runs/preview", json=DESIGN_LAUNCH)
    assert (unknown.status_code, unknown.json()["error"]) == (404, "unknown_prompt")
    assert (bad_pin.status_code, bad_pin.json()["error"]) == (422, "unknown_pin")
    # The launch would fail on a KeyError; both refuse it up front.
    for refused in (bad_agent, launch_bad_agent):
        assert (refused.status_code, refused.json()["error"]) == (422, "unknown_agent")
    assert empty.status_code == 422
    assert ok.status_code == 200
    state = project / ".open-maestro"
    assert not (state / "prompt_inputs.yaml").exists()
    assert not list(state.glob("runs/*.yaml"))


async def test_long_pins_are_refused_and_an_unknown_agent_is_echoed_once_cut(
    project: Path,
) -> None:
    """Why: MAE-282/MAE-270 (V3-03): a 60 KB agent_id was echoed twice by
    422 ``unknown_agent`` (a 120 KB response).
    What: agent_id/model/runtime over 128 chars -> 422 invalid_request, the
    value not echoed; an unknown 128-char agent -> unknown_agent naming at
    most 100 of its chars, once. Test: this test."""
    async with console_client(project) as (client, _app):
        for field in ("agent_id", "model", "runtime"):
            for url in ("/api/runs/preview", "/api/runs"):
                resp = await client.post(url, json={"text": "x", field: "a" * 129})
                assert (resp.status_code, resp.json()["error"]) == (422, "invalid_request")
                assert "a" * 129 not in resp.text
        resp = await client.post("/api/runs/preview", json={"text": "x", "agent_id": "z" * 128})
    assert (resp.status_code, resp.json()["error"]) == (422, "unknown_agent")
    assert resp.text.count("z" * 100) == 1 and "z" * 101 not in resp.text


async def test_models_report_capabilities_and_cost_tier(project: Path) -> None:
    """MAE-198: a scripted console cannot chain (legacy script) or swarm, and
    says why; MAE-214 AC1: the console default has a cost tier."""
    async with console_client(project) as (client, _app):
        default = (await client.get("/api/models")).json()["default"]
    assert default["chain"] is False
    assert default["chain_supported"] is False
    assert default["swarm_supported"] is False
    assert default["chain_forced_reason"] == SCRIPTED_CHAIN_REASON
    assert default["cost_tier"] == {"tier": "scripted", "cost_level": "none"}


async def test_models_cost_tier_for_a_pinned_model(project: Path) -> None:
    ctx = console_context(project)
    ctx.default_runtime, ctx.default_model = "claude-cli", "claude-haiku"
    async with console_client(project, ctx) as (client, _app):
        default = (await client.get("/api/models")).json()["default"]
    assert default["chain_supported"] is True and default["swarm_supported"] is True
    assert default["chain_forced_reason"] is None
    assert default["cost_tier"] == {"tier": "fast", "cost_level": "low"}
