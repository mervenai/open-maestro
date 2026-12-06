"""The blocking critic gate in the console (e2 B1.4, MAE-132 AC2/AC4).

Spec ``docs/spec-critic-blocking.md`` §3 (``critic_mode``), §4.2 steps 4-8
(the ``critic.gate`` confirm, approve/reject, timeout), §5 (``critic.decision``
and the record's ``decisions``), §6 (D-A: the existing interaction card), §8
(console proofs). Build plan ``docs/build-plan-e2-gates-review.md`` X-3.

Two console proofs: ``RunManager`` + ``WebIO`` with ``create_runtime`` patched
to ``tests/test_chain.py``'s ``GateRuntime`` (spec §8), and the scripted one
(``tests/fixtures/scripted/critic-block.yaml``, B1.4a) in a git project.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("sse_starlette")

import httpx  # noqa: E402
from console_session import sign_in  # noqa: E402
from test_chain import GateRuntime  # noqa: E402
from test_scripted_chain import (  # noqa: E402
    CODE_CRITIC,
    CRITIC_BLOCK,
    ENGINEER,
    PROMPT,
    git_project,
)
from ui_console_support import (  # noqa: E402
    PORT,
    TOKEN,
    console_client,
    wait_for,
    wait_run_done,
)

from open_maestro.agents.definition import AgentDefinition  # noqa: E402
from open_maestro.agents.loader import AgentLoader  # noqa: E402
from open_maestro.agents.registry import AgentRegistry  # noqa: E402
from open_maestro.events.bus import EventBus  # noqa: E402
from open_maestro.orchestrator.chain import HandoffPlan, HandoffStep  # noqa: E402
from open_maestro.runtime.scripted import FAST_ENV, SCRIPT_ENV, reset_cursors  # noqa: E402
from open_maestro.session.store import SessionStore  # noqa: E402
from open_maestro.turns.critic_gates import (  # noqa: E402
    CRITIC_BLOCKING_ENV,
    CRITIC_GATE_ENV,
)
from open_maestro.turns.models import TurnSettings  # noqa: E402
from open_maestro.turns.records import RunRecordStore, RunStatus  # noqa: E402
from open_maestro.ui.app import create_app  # noqa: E402
from open_maestro.ui.bootstrap import ConsoleContext  # noqa: E402
from open_maestro.ui.contract import CriticDecisionEvent, ProjectInfo  # noqa: E402
from open_maestro.ui.init import initialize_project  # noqa: E402

DETECT = "open_maestro.orchestrator.chain.critic_mod.detect_source_changes"


@pytest.fixture(autouse=True)
def _critic_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Why/What: the critic gate on, no artifact/deep-review passes, no
    inherited ``--critic-blocking``; scripted cursors replay from the start."""
    for name in (CRITIC_GATE_ENV, CRITIC_BLOCKING_ENV):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("MAESTRO_ARTIFACT_CRITIC", "off")
    monkeypatch.setenv("MAESTRO_DEEP_REVIEW", "off")
    monkeypatch.setenv("MAESTRO_MEMORY_BACKEND", "none")
    reset_cursors()
    yield
    reset_cursors()


def _context(root: Path, registry: AgentRegistry, **ctx: Any) -> ConsoleContext:
    """Why/What: an initialised project's console with ``--critic-blocking``."""
    initialize_project(root)
    return ConsoleContext(
        project_root=root,
        settings=TurnSettings(no_llm_route=True, no_memory=True, critic_blocking=True),
        registry=registry,
        session_store=SessionStore(base_dirs=[root / ".open-maestro" / "sessions"]),
        bus=EventBus(),
        **ctx,
    )


# -- critic_mode on GET /api/project (spec §3) -----------------------------------


@pytest.mark.parametrize(
    ("blocking", "gate_env", "expected"),
    [
        (False, None, "advisory"),
        (True, None, "blocking"),
        (True, "off", "off"),
        (False, "off", "off"),
    ],
)
async def test_project_reports_critic_mode(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    blocking: bool,
    gate_env: str | None,
    expected: str,
) -> None:
    if gate_env is not None:
        monkeypatch.setenv(CRITIC_GATE_ENV, gate_env)
    ctx = _context(tmp_path, AgentRegistry({}))
    ctx.settings.critic_blocking = blocking
    async with console_client(tmp_path, ctx) as (client, _app):
        body = (await client.get("/api/project")).json()
    ProjectInfo.model_validate(body)
    assert body["critic_mode"] == expected


async def test_project_without_a_console_reads_the_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(CRITIC_BLOCKING_ENV, "1")
    app = create_app(tmp_path, token=TOKEN, port=PORT)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url=f"http://127.0.0.1:{PORT}"
    ) as client:
        await sign_in(client, TOKEN)
        assert (await client.get("/api/project")).json()["critic_mode"] == "blocking"


# -- the console proof with GateRuntime (spec §8) ------------------------------


def _gate_registry() -> AgentRegistry:
    return AgentRegistry(
        {
            "engineer": AgentDefinition(
                id="engineer",
                name="Engineer",
                role="engineer",
                instructions="Writes code and tests.",
                tools=["Write", "Edit", "Bash"],
            ),
            "researcher": AgentDefinition(
                id="researcher", name="Researcher", role="research", instructions="Reads."
            ),
            "code-critic": AgentDefinition(
                id="code-critic",
                name="Code Critic",
                role="critic",
                instructions="Adversarial code review.",
                tools=["Read", "Grep"],
            ),
        }
    )


class _Patched:
    """``create_runtime``/``select_runtime_for_task`` -> ``GateRuntime``, a fixed
    2-step plan (no planner call) and a step-1 diff of src/app.py."""

    def __init__(self) -> None:
        self.runtime = GateRuntime()
        self._detect_calls = 0
        plan = HandoffPlan(
            steps=[
                HandoffStep(agent_id="engineer", purpose="implement the parser"),
                HandoffStep(agent_id="researcher", purpose="summarise"),
            ],
            original_prompt="build a parser",
        )

        async def fake_plan(*_a: Any, **_k: Any) -> HandoffPlan:
            return plan

        def detect(*_a: Any, **_k: Any) -> list[tuple[str, int]]:
            self._detect_calls += 1
            return [] if self._detect_calls == 1 else [("src/app.py", 80)]

        self.patches = [
            patch("open_maestro.runtime.factory.create_runtime", return_value=self.runtime),
            patch(
                "open_maestro.runtime.factory.select_runtime_for_task",
                return_value=("echo", "model-x"),
            ),
            patch(
                "open_maestro.turns.service.select_runtime_for_task",
                return_value=("echo", "model-x"),
            ),
            patch("open_maestro.orchestrator.chain.critic_mod.snapshot_head", return_value="x"),
            patch(DETECT, side_effect=detect),
            patch("open_maestro.orchestrator.pm.ChainPlanner.plan", side_effect=fake_plan),
        ]

    def __enter__(self) -> GateRuntime:
        for p in self.patches:
            p.start()
        return self.runtime

    def __exit__(self, *exc: object) -> None:
        for p in reversed(self.patches):
            p.stop()


async def _launch(client: httpx.AsyncClient, text: str) -> str:
    resp = await client.post("/api/runs", json={"text": text, "chain": True})
    assert resp.status_code == 202, resp.text
    run_id: str = resp.json()["run_id"]
    return run_id


@pytest.mark.parametrize("answer", [True, False])
async def test_gate_runtime_chain_pauses_on_a_critic_gate_card(
    tmp_path: Path, answer: bool
) -> None:
    """X-3 console proof: a ``critic.gate`` confirm in ``GET /api/interactions``
    and as ``interaction.requested``; the run stays ``running`` until the POST;
    approve -> step 2 runs, completed; reject -> ``failed`` / ``critic_rejected``;
    the decision lands in ``critic_gates`` and on SSE as ``critic.decision``."""
    ctx = _context(tmp_path, _gate_registry())
    with _Patched() as runtime:
        async with console_client(tmp_path, ctx) as (client, app):
            app.state.runs.runtime_factory = lambda name, config=None: runtime
            before = app.state.feed.last_seq
            run_id = await _launch(client, "build a parser")
            await wait_for(lambda: app.state.webio.pending())

            (item,) = (await client.get("/api/interactions")).json()["pending"]
            assert (item["key"], item["kind"], item["run_id"]) == ("critic.gate", "confirm", run_id)
            assert item["default"] is False
            assert item["message"] == (
                "Critic BLOCK (gate 1) after step 1/2 (engineer): 1 finding in src/app.py. "
                "Approve (Yes) to continue with step 2; reject (No) stops the chain. "
                "No answer in 30 minutes = reject."
            )
            requested = [
                f for f in app.state.feed.replay(before) if f["event"] == "interaction.requested"
            ]
            assert [f["key"] for f in requested] == ["critic.gate"]
            # Paused: running, step 2 not started.
            assert (await client.get(f"/api/runs/{run_id}")).json()["status"] == "running"
            assert runtime.step_calls == 1

            resp = await client.post(f"/api/interactions/{item['id']}", json={"value": answer})
            assert resp.status_code == 204
            record = await wait_run_done(client, app, run_id)
            frames = [f for f in app.state.feed.replay(before) if f["event"] == "critic.decision"]

    word = "approved" if answer else "rejected"
    if answer:
        assert record["status"] == "completed"
        assert runtime.step_calls == 2
    else:
        assert (record["status"], record["error"]) == ("failed", "critic_rejected")
        assert runtime.step_calls == 1
        assert [s["agent"] for s in record["steps"]] == ["engineer"]
    (gate,) = record["critic_gates"]
    assert (gate["n"], gate["verdict"], gate["mode"]) == (1, "BLOCK", "blocking")
    (decision,) = gate["decisions"]
    assert {k: decision[k] for k in ("decision", "decided_by", "note", "surface")} == {
        "decision": word,
        "decided_by": "operator",
        "note": None,
        "surface": "ui",
    }
    (frame,) = frames
    body = {k: v for k, v in frame.items() if k not in {"seq", "ts", "event", "run_seq"}}
    assert body == {
        "run_id": run_id,
        "n": 1,
        "decision": word,
        "note": None,
        "decided_by": "operator",
    }
    CriticDecisionEvent.model_validate(body)


@pytest.mark.parametrize("how", ["timeout", "null"])
async def test_no_answer_rejects_auto(tmp_path: Path, how: str) -> None:
    """§4.2 steps 5-6: a timeout or a ``null`` answer is a reject, ``auto``."""
    ctx = _context(tmp_path, _gate_registry())
    with _Patched() as runtime:
        async with console_client(tmp_path, ctx) as (client, app):
            app.state.runs.runtime_factory = lambda name, config=None: runtime
            if how == "timeout":
                app.state.webio.timeout = 0.05
            run_id = await _launch(client, "build a parser")
            if how == "null":
                (item,) = await wait_for(lambda: app.state.webio.pending())
                resp = await client.post(f"/api/interactions/{item.id}", json={"value": None})
                assert resp.status_code == 204
            record = await wait_run_done(client, app, run_id)
    assert (record["status"], record["error"]) == ("failed", "critic_rejected")
    assert runtime.step_calls == 1
    (decision,) = record["critic_gates"][0]["decisions"]
    assert (decision["decision"], decision["decided_by"]) == ("rejected", "auto")


async def test_cancelling_a_paused_run_is_cancelled_not_rejected(tmp_path: Path) -> None:
    """§4.2 step 11: a run cancellation while the card is pending ends
    ``cancelled``, with no decision recorded."""
    ctx = _context(tmp_path, _gate_registry())
    with _Patched() as runtime:
        async with console_client(tmp_path, ctx) as (client, app):
            app.state.runs.runtime_factory = lambda name, config=None: runtime
            run_id = await _launch(client, "build a parser")
            await wait_for(lambda: app.state.webio.pending())
            assert (await client.post(f"/api/runs/{run_id}/cancel")).status_code == 202
            record = await wait_run_done(client, app, run_id)
            assert app.state.webio.pending() == []
    assert record["status"] == "cancelled"
    assert record["critic_gates"][0]["decisions"] == []


# -- the console proof on the scripted runtime (B1.4a fixture) -----------------


def _scripted_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Any]:
    """Why/What: critic-block.yaml's preconditions: a git project with the
    tracked claims files, agents engineer + code-critic, the gate on."""
    root = git_project(tmp_path / "project")
    agents = tmp_path / "agents"
    agents.mkdir()
    (agents / "engineer.md").write_text(ENGINEER, encoding="utf-8")
    (agents / "code-critic.md").write_text(CODE_CRITIC, encoding="utf-8")
    (tmp_path / "no-bundled").mkdir()
    registry = AgentLoader.load_tiered_dirs(agents, None, tmp_path / "no-bundled")
    monkeypatch.chdir(root)
    monkeypatch.setenv(SCRIPT_ENV, str(CRITIC_BLOCK))
    monkeypatch.setenv(FAST_ENV, "1")
    return root, _context(root, registry, default_runtime="scripted")


@pytest.mark.parametrize("answer", [True, False])
async def test_scripted_console_chain_pauses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, answer: bool
) -> None:
    """Build plan B1.4a row: the scripted critic-block chain pauses with a
    pending ``critic.gate``; approve -> step 2 runs (the run completes with
    step 2's summary); reject -> ``failed`` / ``critic_rejected``."""
    root, ctx = _scripted_project(tmp_path, monkeypatch)
    async with console_client(root, ctx) as (client, app):
        run_id = await _launch(client, PROMPT)
        await wait_for(lambda: app.state.webio.pending(), timeout=15)
        (item,) = (await client.get("/api/interactions")).json()["pending"]
        assert (item["key"], item["run_id"]) == ("critic.gate", run_id)
        assert "Critic BLOCK (gate 1) after step 1/2 (engineer): 2 findings" in item["message"]
        assert (await client.get(f"/api/runs/{run_id}")).json()["status"] == "running"

        resp = await client.post(f"/api/interactions/{item['id']}", json={"value": answer})
        assert resp.status_code == 204
        record = await wait_run_done(client, app, run_id)

    # The planner's usage row is not a chain step.
    steps = [s["agent"] for s in record["steps"] if s["agent"] != "planner"]
    if answer:
        assert record["status"] == "completed", record.get("error")
        assert "Summary: validate()" in record["result_text"]
        assert steps == ["engineer", "engineer"]
    else:
        assert (record["status"], record["error"]) == ("failed", "critic_rejected")
        assert "Summary: validate()" not in (record["result_text"] or "")
        assert steps == ["engineer"]
    (gate,) = record["critic_gates"]
    assert (gate["verdict"], gate["mode"], gate["step"], gate["total"]) == (
        "BLOCK",
        "blocking",
        1,
        2,
    )
    assert [d["decision"] for d in gate["decisions"]] == ["approved" if answer else "rejected"]


async def test_override_waits_for_the_live_gate_then_follows_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Spec §5.3: a post-hoc decision never races a live one. While the
    ``critic.gate`` card is pending the record on disk already carries the
    gate (status ``running``, so a crash mid-pause leaves it coherent) and an
    ``overridden`` POST is 409 ``run_in_progress``; after the live reject it
    is 200 and lands after the reject, with a second ``critic.decision``."""
    root, ctx = _scripted_project(tmp_path, monkeypatch)
    async with console_client(root, ctx) as (client, app):
        run_id = await _launch(client, PROMPT)
        (item,) = await wait_for(lambda: app.state.webio.pending(), timeout=15)
        decide = f"/api/runs/{run_id}/critic-gates/1/decision"

        on_disk = RunRecordStore(root).get(run_id)
        assert on_disk is not None and on_disk.status == RunStatus.RUNNING
        assert [(g.n, g.verdict, g.decisions) for g in on_disk.critic_gates] == [(1, "BLOCK", [])]

        early = await client.post(decide, json={"decision": "overridden"})
        assert early.status_code == 409, early.text
        assert early.json()["error"] == "run_in_progress"

        resp = await client.post(f"/api/interactions/{item.id}", json={"value": False})
        assert resp.status_code == 204
        record = await wait_run_done(client, app, run_id)
        assert (record["status"], record["error"]) == ("failed", "critic_rejected")

        late = await client.post(decide, json={"decision": "overridden"})
        assert late.status_code == 200, late.text
        record = (await client.get(f"/api/runs/{run_id}")).json()

    decisions = record["critic_gates"][0]["decisions"]
    assert [(d["decision"], d["decided_by"], d["surface"]) for d in decisions] == [
        ("rejected", "operator", "ui"),
        ("overridden", "operator", "ui"),
    ]
    assert late.json()["gate"]["decisions"] == decisions
    log = RunRecordStore(root).path(run_id, ".ndjson").read_text(encoding="utf-8")
    events = [json.loads(line) for line in log.splitlines()]
    assert [e["decision"] for e in events if e["event"] == "critic.decision"] == [
        "rejected",
        "overridden",
    ]
