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


async def test_free_text_without_an_agent_is_expected(project: Path) -> None:
    """M-8: an Ask turn has no pinned agent; the console's router (here off,
    ``--no-llm-route``) or the registry picks it. With a router on the preview
    is only what the rules expect."""
    body = {"text": "What does the claims service do?", "chain": False}
    async with console_client(project) as (client, _app):
        routed = (await client.post("/api/runs/preview", json=body)).json()
    assert routed["mode"] == "single"
    assert routed["expected"] is False  # --no-llm-route: the registry pick is what runs
    ctx = console_context(project)
    ctx.settings.no_llm_route = False
    async with console_client(project, ctx) as (client, _app):
        expected = (await client.post("/api/runs/preview", json=body)).json()
    assert expected["expected"] is True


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
    assert preview["steps"] == [
        {"agent": "engineer", "role": "planned", "runtime": "scripted", "model": None}
    ]
    assert preview["planner_estimate"] == pytest.approx(0.0123)


async def test_preview_refuses_like_the_launch_and_writes_nothing(project: Path) -> None:
    async with console_client(project) as (client, _app):
        unknown = await client.post("/api/runs/preview", json={"prompt_id": "nope"})
        bad_pin = await client.post("/api/runs/preview", json={"text": "x", "runtime": "nope"})
        empty = await client.post("/api/runs/preview", json={})
        ok = await client.post("/api/runs/preview", json=DESIGN_LAUNCH)
    assert (unknown.status_code, unknown.json()["error"]) == (404, "unknown_prompt")
    assert (bad_pin.status_code, bad_pin.json()["error"]) == (422, "unknown_pin")
    assert empty.status_code == 422
    assert ok.status_code == 200
    state = project / ".open-maestro"
    assert not (state / "prompt_inputs.yaml").exists()
    assert not list(state.glob("runs/*.yaml"))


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
