"""Chains on the scripted runtime (e2 B1.4a).

The chain planner, every chain step and every per-step critic pass build or
call a runtime of their own; the scripted runtime must replay a distinct turn
for each (``for`` selectors + the shared cursor), and a console whose script
declares ``supports_chain`` may run chains again (#53 stays for every other
scripted console). Fixtures: ``tests/fixtures/scripted/critic-block.yaml`` and
``critic-warn.yaml``.
"""

from __future__ import annotations

import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from open_maestro.agents.definition import AgentDefinition
from open_maestro.agents.registry import AgentRegistry
from open_maestro.events.bus import EventBus
from open_maestro.orchestrator.chain import ChainExecutor, ChainPlanner, RuntimePin
from open_maestro.runtime.scripted import (
    FAST_ENV,
    SCRIPT_ENV,
    ScriptedRuntime,
    reset_cursors,
)

FIXTURES = Path(__file__).parent / "fixtures" / "scripted"
CRITIC_BLOCK = FIXTURES / "critic-block.yaml"
CRITIC_WARN = FIXTURES / "critic-warn.yaml"
#: Not a direct action (``is_direct_action``), so the planner is called.
PROMPT = "Build the claims intake validator and summarise it for the intake team"
#: The tracked files step 1 of the fixtures rewrites (the critic reviews git diff).
TRACKED = {
    "src/claims/validator.py": '"""Claims intake validation."""\n',
    "src/claims/rules.py": '"""Claims intake rules."""\n',
}

ENGINEER = (
    "---\nid: engineer\nname: Engineer\nrole: engineer\nmodel: smart\n"
    "description: Implements features.\ntools:\n- Read\n- Edit\n- Write\n- Bash\n---\n\n"
    "You implement features.\n"
)
CODE_CRITIC = (
    "---\nid: code-critic\nname: Code Critic\nrole: critic\nmodel: smart\n"
    "description: Adversarial code review.\ntools:\n- Read\n- Grep\n---\n\n"
    "You review code.\n"
)


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


def git_project(root: Path) -> Path:
    """Why/What: a git repo with the fixtures' tracked files committed, so the
    per-step critic sees step 1's rewrite in ``git diff``. Test: fixture."""
    for rel, text in TRACKED.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    _git(root, "init", "-q")
    _git(root, "add", "-A")
    _git(root, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "init")
    return root


@pytest.fixture(autouse=True)
def fresh_cursors() -> Iterator[None]:
    """Why/What: each test replays its script from the start. Test: fixture."""
    reset_cursors()
    yield
    reset_cursors()


@pytest.fixture
def bus_events() -> Iterator[list[tuple[str, dict[str, Any]]]]:
    """Why/What: every event on the singleton bus during the test. Test: fixture."""
    seen: list[tuple[str, dict[str, Any]]] = []

    def collect(event_type: str, payload: dict[str, Any]) -> None:
        seen.append((event_type, payload))

    bus = EventBus()
    bus.on("*", collect)
    yield seen
    bus.off("*", collect)


def _registry() -> AgentRegistry:
    return AgentRegistry(
        {
            "engineer": AgentDefinition(
                id="engineer",
                name="Engineer",
                role="engineer",
                instructions="Writes code.",
                tools=["Read", "Edit", "Write", "Bash"],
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


@pytest.mark.parametrize(("script", "verdict"), [(CRITIC_BLOCK, "BLOCK"), (CRITIC_WARN, "WARN")])
async def test_scripted_chain_plays_a_distinct_turn_per_call(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    bus_events: list[tuple[str, dict[str, Any]]],
    script: Path,
    verdict: str,
) -> None:
    """Why: B1.4a; before it every fresh per-step ScriptedRuntime replayed
    turn 0, so a scripted chain could not reach a critic BLOCK.
    What: the real ChainPlanner + ChainExecutor pinned to ``scripted`` play
    the plan, step 1, the critic pass after step 1 and step 2 as four distinct
    turns; one ``chain.critic_gate`` carries the verdict and two findings for
    step 1 of 2. Test: this test (BLOCK and WARN fixtures)."""
    monkeypatch.chdir(git_project(tmp_path))
    monkeypatch.setenv(SCRIPT_ENV, str(script))
    monkeypatch.setenv(FAST_ENV, "1")
    registry = _registry()
    bus = EventBus()

    planner = ChainPlanner(ScriptedRuntime(), registry, event_bus=bus, project_root=tmp_path)
    plan = await planner.plan(PROMPT)
    assert [s.agent_id for s in plan.steps] == ["engineer", "engineer"]
    assert planner.last_result is not None
    assert planner.last_result.metadata["scripted_turn"] == 0

    executor = ChainExecutor(
        registry, event_bus=bus, pin=RuntimePin("scripted"), project_root=tmp_path
    )
    result = await executor.execute(plan, original_prompt=PROMPT)

    assert not result.is_error, result.text
    steps = result.metadata["steps"]
    assert [(s["runtime"], s.get("verdict")) for s in steps] == [
        ("scripted", verdict),
        ("scripted", None),
    ]
    assert result.metadata["critic_verdict"] == verdict
    completed = [p for e, p in bus_events if e == "runtime.completed"]
    assert [p["agent_id"] for p in completed] == ["engineer", "code-critic", "engineer"]
    assert "Summary: validate()" in result.text
    gates = [p for e, p in bus_events if e == "chain.critic_gate"]
    assert len(gates) == 1
    gate = gates[0]
    assert (gate["verdict"], gate["step"], gate["total"]) == (verdict, 1, 2)
    assert gate["step_agent"] == "engineer"
    assert len(gate["findings"]) == 2
    assert sorted(gate["files"]) == ["src/claims/rules.py", "src/claims/validator.py"]


async def _run_chain(root: Path, script: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """Why/What: plan + execute PROMPT on ``script`` with cwd ``root`` (git or
    not); returns the chain result. Test: used by the gate-absence tests."""
    monkeypatch.chdir(root)
    monkeypatch.setenv(SCRIPT_ENV, str(script))
    monkeypatch.setenv(FAST_ENV, "1")
    registry = _registry()
    bus = EventBus()
    plan = await ChainPlanner(ScriptedRuntime(), registry, event_bus=bus, project_root=root).plan(
        PROMPT
    )
    executor = ChainExecutor(registry, event_bus=bus, pin=RuntimePin("scripted"), project_root=root)
    return await executor.execute(plan, original_prompt=PROMPT)


async def test_no_git_repo_falls_back_to_the_mtime_snapshot_and_still_gates(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    bus_events: list[tuple[str, dict[str, Any]]],
) -> None:
    """Why: the review asked to pin the no-git outcome so the fixture's git
    dependency is explicit. Measured: outside a git repo ``detect_source_changes``
    falls back to an mtime snapshot (MSTRO-127), so the gate still fires.
    What: critic-block.yaml in a non-git directory still yields one BLOCK gate
    over the two files step 1 wrote. Test: this test."""
    result = await _run_chain(tmp_path, CRITIC_BLOCK, monkeypatch)

    assert not result.is_error, result.text
    gates = [p for e, p in bus_events if e == "chain.critic_gate"]
    assert [g["verdict"] for g in gates] == ["BLOCK"]
    assert sorted(gates[0]["files"]) == ["src/claims/rules.py", "src/claims/validator.py"]


async def test_missing_critic_turn_is_a_visible_notice_not_a_gate(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    bus_events: list[tuple[str, dict[str, Any]]],
) -> None:
    """Why: the chain swallows a failed critic pass, so a script with no critic
    turn used to show no gate and no explanation.
    What: critic-block.yaml minus its critic turn yields no gate and one
    ``notice`` naming the step and the ``for: {critic: true, ...}`` turn to add.
    Test: this test."""
    import yaml

    data = yaml.safe_load(CRITIC_BLOCK.read_text(encoding="utf-8"))
    data["turns"] = [t for t in data["turns"] if not (t.get("for") or {}).get("critic")]
    script = tmp_path / "no-critic.yaml"
    script.write_text(yaml.safe_dump(data), encoding="utf-8")
    project = tmp_path / "repo"
    project.mkdir()

    result = await _run_chain(git_project(project), script, monkeypatch)

    assert not result.is_error, result.text
    assert [p for e, p in bus_events if e == "chain.critic_gate"] == []
    notices = [p["message"] for e, p in bus_events if e == "notice"]
    assert len(notices) == 1
    assert "no turn for critic pass on step 1" in notices[0]
    assert "for: {critic: true, step: 1}" in notices[0]


async def test_swarm_passes_carry_their_role_not_step_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Why: the swarm's aggregate critic, leader digest and consistency pass
    call ``_run_agent(idx=0)``; labelled ``step 0`` they could never match a
    selector (``step`` is 1-based) and the critic looked like a step (B1.4a
    review). What: on the scripted runtime the aggregate critic is answered by
    a ``for: {critic: true}`` turn, and an ``idx=0`` agent call (no step) by
    ``for: {agent: <id>}``. Test: this test."""
    from open_maestro.config.capabilities import TaskProfile
    from open_maestro.orchestrator.swarm import SwarmExecutor

    script = tmp_path / "swarm.yaml"
    script.write_text(
        "turns:\n"
        "  - {for: {critic: true}, result: {text: '## Verdict: WARN'}}\n"
        "  - {for: {agent: engineer}, result: {text: leader digest}}\n",
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(SCRIPT_ENV, str(script))
    monkeypatch.setenv(FAST_ENV, "1")
    executor = SwarmExecutor(registry=_registry(), pin=RuntimePin("scripted"))
    passes: list[Any] = []
    await executor._aggregate_critic(
        original_prompt=PROMPT,
        changes=[("src/claims/validator.py", 60)],
        base_profile=None,
        blocked_tools=None,
        allowed_tools=None,
        permission_mode=None,
        deny_dangerous=False,
        max_turns=None,
        mcp_servers=None,
        passes=passes,
    )
    assert [p.result.text for p in passes] == ["## Verdict: WARN"]
    engineer = _registry().get("engineer")
    _runtime, config, result = await executor._run_agent(
        engineer, "digest", idx=0, profile=TaskProfile()
    )
    assert (config.call_site.role, config.call_site.step) == ("step", None)
    assert result.text == "leader digest"


# -- console: #53 lifted only for a script that declares supports_chain -------


def _console_project(root: Path, monkeypatch: pytest.MonkeyPatch, script: Path) -> Path:
    """Why/What: an initialised console project (cwd) that is also a git repo
    with the fixture's tracked files, the fixture agents plus ``code-critic``,
    and ``script`` as OPEN_MAESTRO_SCRIPT (delays zeroed). Test: fixture."""
    from ui_console_support import init_project

    root.mkdir()
    init_project(root)
    (root.parent / f"{root.name}-agents" / "code-critic.md").write_text(
        CODE_CRITIC, encoding="utf-8"
    )
    for rel, text in TRACKED.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    _git(root, "init", "-q")
    _git(root, "add", "src")
    _git(root, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "init")
    monkeypatch.chdir(root)
    monkeypatch.setenv(SCRIPT_ENV, str(script))
    monkeypatch.setenv(FAST_ENV, "1")
    return root


async def test_console_chain_runs_on_a_supports_chain_script(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Why: B1.4's console proof of the blocking pause needs a scripted chain
    on the console; #53 forced chain off for every scripted pin.
    What: on a ``--runtime scripted`` console whose script declares
    ``supports_chain``, ``POST /api/runs`` with ``chain: true`` runs the
    2-step chain: two ``chain.step_completed``, one BLOCK ``chain.critic_gate``
    for step 1 with two findings, every step on ``scripted``, and the
    record's gate. Test: this test."""
    pytest.importorskip("fastapi")
    pytest.importorskip("sse_starlette")
    from ui_console_support import console_client, wait_run_done

    project = _console_project(tmp_path / "proj", monkeypatch, CRITIC_BLOCK)
    async with console_client(project) as (client, app):
        resp = await client.post("/api/runs", json={"text": PROMPT, "chain": True})
        assert resp.status_code == 202, resp.text
        run_id = resp.json()["run_id"]
        record = await wait_run_done(client, app, run_id)
        events = (await client.get(f"/api/runs/{run_id}/events")).json()["events"]
    names = [e["event"] for e in events]
    assert names.count("chain.step_completed") == 2, names
    # Persisted events carry their payload keys at the top level.
    gates = [e for e in events if e["event"] == "chain.critic_gate"]
    assert [(g["verdict"], g["step"], g["total"]) for g in gates] == [("BLOCK", 1, 2)]
    assert len(gates[0]["findings"]) == 2
    started = [e for e in events if e["event"] == "chain.step_started"]
    assert {s["runtime"] for s in started} == {"scripted"}
    assert record["runtime"] == "scripted"
    assert [g["verdict"] for g in record["critic_gates"]] == ["BLOCK"]


async def test_each_console_run_replays_a_chain_script_from_the_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Why: the shared cursor lives for the process; without a reset a second
    console launch of a chain-aware script found its plain turns used up and
    failed with ``scripted_no_turn`` (B1.4a review).
    What: two launches on a ``supports_chain`` script with one plain turn both
    complete with that turn's text. Test: this test."""
    pytest.importorskip("fastapi")
    pytest.importorskip("sse_starlette")
    from ui_console_support import console_client, wait_run_done

    script = tmp_path / "plain.yaml"
    script.write_text(
        "supports_chain: true\nturns:\n  - {result: {text: once}}\n", encoding="utf-8"
    )
    project = _console_project(tmp_path / "proj", monkeypatch, script)
    statuses = []
    async with console_client(project) as (client, app):
        for _ in range(2):
            body = {"text": "hello", "chain": False}
            run_id = (await client.post("/api/runs", json=body)).json()["run_id"]
            statuses.append((await wait_run_done(client, app, run_id))["status"])
    assert statuses == ["completed", "completed"]


@pytest.mark.parametrize(("script", "chain"), [(CRITIC_BLOCK, True), (None, False)])
async def test_models_default_chain_follows_supports_chain(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, script: Path | None, chain: bool
) -> None:
    """Why/What: ``GET /api/models`` ``default.chain`` follows the same rule as
    the launch: True on a scripted console whose script declares
    ``supports_chain``; False (#53) for a legacy script (minimal.yaml).
    Test: this test."""
    pytest.importorskip("fastapi")
    pytest.importorskip("sse_starlette")
    from ui_console_support import console_client

    legacy = FIXTURES / "minimal.yaml"
    project = _console_project(tmp_path / "proj", monkeypatch, script or legacy)
    async with console_client(project) as (client, _app):
        body = (await client.get("/api/models")).json()
    default = body["default"]
    assert {k: default[k] for k in ("runtime", "model", "chain")} == {
        "runtime": "scripted",
        "model": None,
        "chain": chain,
    }
    # MAE-198 (e2.1 S1): the capability the Ask toggles follow; swarm never.
    assert default["chain_supported"] is chain
    assert default["swarm_supported"] is False
    assert (default["chain_forced_reason"] is None) is chain
