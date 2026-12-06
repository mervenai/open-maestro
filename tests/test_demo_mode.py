"""Demo mode: ``maestro --ui --demo`` (MAE-130, design §9, build plan Slice C2).

Covers the packaged fixture (DN-10), the scripted demo turns picked by id
(DN-11), ``prepare_demo_project`` (temp copy, sandbox HOME, forced flags,
cleanup), ``GET /api/project`` → ``demo: true``, and the no-network guarantee.
Turns go through the real console path: ``build_console_context`` with the
bundled agents, ``RunManager`` and ``TurnService``.
"""

from __future__ import annotations

import argparse
import hashlib
import ipaddress
import json
import os
import socket
import subprocess
import sys
import time
from collections.abc import AsyncIterator, Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml

from open_maestro import cli
from open_maestro.milestones.store import MilestoneStore
from open_maestro.review.blueprint import (
    GATE_PROFILE,
    find_blueprint_artifacts,
    milestone_review_problems,
)
from open_maestro.review.gate import GateLedger, default_store, sha
from open_maestro.runtime.scripted import FAST_ENV, SCRIPT_ENV, load_script
from open_maestro.turns.records import RunRecordStore
from open_maestro.ui import demo
from open_maestro.ui.app import close_console, create_app
from open_maestro.ui.bootstrap import build_console_context
from open_maestro.ui.registry import ProjectRegistry, register_cwd_if_initialized

TOKEN = "demo-token"
PORT = 8798

#: The preview's ten past runs (docs/prototypes/operator-console-preview.html, PAST),
#: plus (e3 S4, MAE-295) the UI follow-up of design-003 attributed to its
#: milestone, oldest first.
FOLLOW_UP_ID = "01JDYP8K2M4QX7RT5W9ZB3NC6D"
PAST_IDS = [
    "01JD6Q8T2V4K9XRM3C7HNB5WZA",
    "01JD6RZ1M8E3QW5TJ0P4XGK2VB",
    "01JD9BC5N7H2RT8YK4D1QW6MFC",
    "01JD9E4X3J6PV0ZS9A2LTB7NDD",
    "01JDE7K2W5Q8MC1NV3R6HZ4TPE",
    "01JDEF0G9B3XL6YT2W8KJ5RCSF",
    "01JDQ2H6T1R4NZ8VC5M0XKB3WG",
    "01JDSX7P4C9WE2KG6Y1TN8QH5H",
    "01JDYN3V8F5ZA1QJ7T4WC2MR6J",
    FOLLOW_UP_ID,
    "01JE1A9R6K2TX5HB8N3VD0QZ7K",
]
BLUEPRINT = "docs/blueprint-claims-intake.md"


def _tree_digest(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        digest.update(str(path.relative_to(root)).encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()


def _demo_args(*extra: str) -> argparse.Namespace:
    return cli._build_parser().parse_args(["--ui", "--demo", "--no-browser", *extra])


@pytest.fixture
def fast(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(FAST_ENV, "1")


@pytest.fixture
async def demo_console(fast: None) -> AsyncIterator[tuple[httpx.AsyncClient, Any, Path]]:
    """Why/What: the console exactly as ``--ui --demo`` builds it, in process:
    prepare_demo_project, build_console_context (bundled agents), create_app."""
    args = _demo_args()
    with demo.prepare_demo_project(args) as project:
        ctx = await build_console_context(args, project.root)
        app = create_app(project.root, token=TOKEN, port=PORT, console=ctx)
        transport = httpx.ASGITransport(app=app)
        try:
            async with httpx.AsyncClient(
                transport=transport, base_url=f"http://127.0.0.1:{PORT}"
            ) as client:
                assert (await client.post("/api/auth", json={"token": TOKEN})).status_code == 204
                yield client, app, project.root
        finally:
            await close_console(app)


async def _run(client: httpx.AsyncClient, app: Any, body: dict[str, Any]) -> dict[str, Any]:
    resp = await client.post("/api/runs", json=body)
    assert resp.status_code == 202, resp.text
    run_id = resp.json()["run_id"]
    await app.state.runs.wait_idle(timeout=15)
    record = (await client.get(f"/api/runs/{run_id}")).json()
    assert record["id"] == run_id
    return dict(record)


# -- fixture (DN-10) -------------------------------------------------------------


def test_copy_fixture_renames_state_dir_and_leaves_package_untouched(tmp_path: Path) -> None:
    before = _tree_digest(demo.FIXTURE_DIR)
    root = demo.copy_fixture(tmp_path)
    assert (root / ".open-maestro" / "milestones.yaml").is_file()
    assert not (root / demo.FIXTURE_STATE_DIR).exists()
    assert (root / ".open-maestro" / ".gitignore").read_text().strip() == "*"
    assert _tree_digest(demo.FIXTURE_DIR) == before
    assert not (demo.FIXTURE_DIR / ".open-maestro").exists()


def test_copy_fixture_carries_the_admin_config_files(tmp_path: Path) -> None:
    """Why: MAE-288 AC5: the Admin tabs need a project capability override
    and an MCP config with planted dummy secrets on the demo.
    What: both files land in the copy's ``.open-maestro``; the override parses
    and loads over the packaged catalogue; the MCP file names a stdio and an
    http server. Test: this test."""
    from open_maestro.config.capabilities import CapabilityRegistry

    state = demo.copy_fixture(tmp_path) / ".open-maestro"
    caps = state / "capabilities.yaml"
    assert "#" in caps.read_text(encoding="utf-8")  # one commented override
    override = yaml.safe_load(caps.read_text(encoding="utf-8"))["models"]
    assert list(override) == ["claude-haiku"]
    registry = CapabilityRegistry.load(user_paths=[caps])
    assert registry.models["claude-haiku"].capabilities.relative_cost == 2.0
    servers = json.loads((state / "mcp.json").read_text(encoding="utf-8"))["mcpServers"]
    assert servers["demo-tracker"]["env"] == {"TRACKER_TOKEN": "demo-secret-not-real"}
    assert servers["demo-http"]["type"] == "http"


def test_fixture_plan_matches_the_preview(tmp_path: Path) -> None:
    plan = MilestoneStore(demo.copy_fixture(tmp_path)).load(create_if_missing=False)
    assert plan.project_name == demo.DEMO_PROJECT_NAME
    [epic] = plan.epics
    assert epic.name == "Claims intake modernisation"
    status = {m.id: (m.status.value, m.progress) for m in epic.milestones}
    assert len(status) == 8
    assert status["intake-discovery"] == ("completed", 100)
    assert status["execution-planning"] == ("completed", 100)
    assert status["design-blueprint"] == ("in_progress", 40)
    # 10 + 10 + 15 * 40% of 100 total weight.
    assert plan.summary.overall_completion == 26
    assert plan.summary.current_milestone_ids == [f"{epic.id}/design-blueprint"]
    [blocker] = plan.summary.active_blockers
    assert (blocker.id, blocker.milestone_id) == ("RR-2", "build-planning")
    assert "staging DB access" in blocker.description


def test_fixture_runs_are_the_past_runs_newest_first(tmp_path: Path) -> None:
    records = RunRecordStore(demo.copy_fixture(tmp_path)).list_recent(limit=50)
    assert [r.id for r in records] == PAST_IDS[::-1]
    newest = records[0]
    assert (newest.prompt_id, newest.status.value) == ("design-004", "completed")
    assert [r.status.value for r in records].count("cancelled") == 1
    # e3 S4: every seeded record is fixture spend; the follow-up names its source.
    assert {r.cost_basis for r in records} == {"scripted"}
    follow = next(r for r in records if r.id == FOLLOW_UP_ID)
    assert follow.attributed_from == PAST_IDS[8]
    assert (follow.epic_id, follow.milestone_id) == ("default", "design-blueprint")
    assert [s.cost_basis for s in follow.steps] == ["scripted", "scripted"]


def test_copy_fixture_rebases_history_to_now(tmp_path: Path) -> None:
    now = datetime(2027, 3, 4, 15, 0, tzinfo=UTC)
    root = demo.copy_fixture(tmp_path, now=now)
    records = RunRecordStore(root).list_recent(limit=50)
    newest = records[0]
    assert newest.ended is not None
    assert now - timedelta(hours=1) < newest.ended < now
    # Spacing is kept: the preview's runs span Nov 18 10:02 to "Today" 09:41.
    assert newest.started - records[-1].started == timedelta(days=11, hours=23, minutes=39)
    plan = MilestoneStore(root).load(create_if_missing=False)
    [blocker] = plan.summary.active_blockers
    assert blocker.created_at is not None and blocker.created_at.date() < now.date()
    history = yaml.safe_load((root / ".open-maestro" / "prompt_history.yaml").read_text())
    assert max(r["last_run_at"] for r in history["runs"]).startswith("2027-03-04")


def test_fixture_design_003_run_has_an_acknowledged_warn_gate(tmp_path: Path) -> None:
    """e2 B1.3 (MAE-132/AC3): the demo shows a recorded decision before any
    turn runs; the decision's ``at`` moves with the rest of the history."""
    now = datetime(2027, 3, 4, 15, 0, tzinfo=UTC)
    record = RunRecordStore(demo.copy_fixture(tmp_path, now=now)).get(PAST_IDS[8])
    assert record is not None and record.prompt_id == "design-003"
    assert record.critic_verdict == "WARN"
    (gate,) = record.critic_gates
    assert (gate.verdict, gate.critic, gate.files) == (
        "WARN",
        "artifact-critic",
        ["docs/template-spec.md"],
    )
    (decision,) = gate.decisions
    assert (decision.decision, decision.decided_by, decision.surface) == (
        "acknowledged",
        "operator",
        "ui",
    )
    assert decision.note and record.ended is not None
    assert decision.at - record.ended == timedelta(minutes=15, seconds=58)
    assert decision.at < now


def test_fixture_review_ledgers_move_with_the_runs(tmp_path: Path) -> None:
    """e2 B1.3: the ledgers' ``at`` is rebased with the run records, so the
    design-003 run's gate (Nov 28) stays older than the template-spec review
    (Nov 30) and the gates view reads it as not ``current``."""
    from open_maestro.review.listing import gate_status

    now = datetime(2027, 3, 4, 15, 0, tzinfo=UTC)
    root = demo.copy_fixture(tmp_path, now=now)
    status = gate_status(root, "docs/template-spec.md")
    persona_at = [datetime.fromisoformat(r["at"]) for r in status["rows"] if r["kind"] == "persona"]
    assert persona_at and all(at.year == 2027 for at in persona_at)
    (critic,) = [r for r in status["rows"] if r["kind"] == "critic"]
    assert (critic["run_id"], critic["result"], critic["decision"]) == (
        PAST_IDS[8],
        "WARN",
        "acknowledged",
    )
    assert critic["current"] is False
    assert status["gate_passed"] is True


def test_fixture_persona_reports_match_their_ledgers(tmp_path: Path) -> None:
    """DN-e2-11 (1), e2 B2 demo step 8: every seeded persona report sits under
    ``reviews/<doc-stem>-<sha>/`` for a ledger the fixture ships, and its
    ``RESULT`` line parses to that ledger row's counts; the console serves it."""
    from open_maestro.review.gate import parse_result
    from open_maestro.review.listing import read_report

    root = demo.copy_fixture(tmp_path)
    state = root / ".open-maestro"
    reports = sorted((state / "reviews").glob("*/*.md"))
    assert {p.parent.name for p in reports} == {
        "blueprint-claims-intake-b66aac51b92a6895",
        "intake-api-contract-v0-8655c7e4fac0c8da",
    }
    for report in reports:
        digest = report.parent.name.rsplit("-", 1)[1]
        rows = {r["gate"]: r for r in json.loads((state / "gates" / f"{digest}.json").read_text())}
        assert parse_result(report.read_text()) == rows[report.stem]["counts"], report
    served = read_report(root, "docs/intake-api-contract-v0.md", "fidelity")
    assert served["sha"] == "8655c7e4fac0c8da"
    assert served["text"].rstrip().endswith("RESULT blockers=0 contradictions=0 weakened=0")


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="needs time.tzset")
def test_shift_moves_naive_values_as_local_time(pin_tz: Callable[[str], None]) -> None:
    """MAE-253/AC2-4 (DN-e2.1-3): a naive value is moved as local time (UTC in
    a run record) and keeps its form; ``Z`` and offset values are unchanged in
    behaviour. NZDT ends 2027-04-04 03:00 -> 02:00, so one day after a local
    noon is 11:00 on the wall; read as UTC it would be 12:00."""
    pin_tz("Pacific/Auckland")
    day = timedelta(days=1)
    assert demo._shift("2027-04-03T12:00:00", day, "local") == "2027-04-04T11:00:00"
    assert demo._shift("2027-04-03T12:00:00", day, "utc") == "2027-04-04T12:00:00"
    assert demo._shift("2027-04-03T12:00:00Z", day, "local") == "2027-04-04T12:00:00Z"
    assert demo._shift("2027-04-03T12:00:00+13:00", day, "local") == "2027-04-04T12:00:00+13:00"
    assert demo._shift(datetime(2027, 4, 3, 12), day, "local") == datetime(2027, 4, 4, 11)
    assert demo._shift("2027-04-03", day, "local") == "2027-04-04"
    assert demo._shift("soon", day, "local") == "soon"
    # A date moves by whole days even across a DST change, and in any zone.
    pin_tz("America/Los_Angeles")  # PDT ends 2026-11-01 02:00 -> 01:00
    assert demo._shift("2026-11-01", day, "local") == "2026-11-02"
    assert demo._shift(date(2026, 11, 1), day + timedelta(hours=23), "local") == date(2026, 11, 2)
    assert demo._shift("2026-11-01", -timedelta(hours=1), "local") == "2026-10-31"
    assert demo._shift("2026-11-01T00:30:00", day, "local") == "2026-11-01T23:30:00"


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="needs time.tzset")
@pytest.mark.parametrize("zone", ["Pacific/Auckland", "America/Los_Angeles"])
def test_seeded_times_match_their_runs_in_any_zone(
    tmp_path: Path, pin_tz: Callable[[str], None], zone: str
) -> None:
    """MAE-253, MAE-273 (2026-12-03: the Launch card's "Last run" and the
    persona review rows were hours off): after the rebase, design-004's prompt
    history and the template-spec review name the instants of the run they
    belong to (started 09:41, reviewed 09:44 in the fixture), whatever the zone."""
    from open_maestro.milestones.prompt_history import PromptHistoryStore
    from open_maestro.review.listing import gate_status

    pin_tz(zone)
    root = demo.copy_fixture(tmp_path, now=datetime(2027, 3, 4, 15, 0, tzinfo=UTC))
    run = RunRecordStore(root).get(PAST_IDS[-1])
    assert run is not None and run.prompt_id == "design-004"
    [ran] = [
        r for r in PromptHistoryStore(root).load().runs.values() if r.prompt_id == "design-004"
    ]
    assert ran.last_run_at == run.started
    rows = gate_status(root, "docs/template-spec.md")["rows"]
    persona_at = {datetime.fromisoformat(r["at"]) for r in rows if r["kind"] == "persona"}
    assert persona_at == {run.started + timedelta(minutes=3)}


def test_fixture_is_small() -> None:
    size = sum(p.stat().st_size for p in demo.FIXTURE_DIR.rglob("*") if p.is_file())
    assert size < 150 * 1024


def test_script_turns_are_selected_by_id() -> None:
    script = load_script(demo.SCRIPT_PATH)
    # The catch-all is turn 0: a fresh runtime with no matching id replays it.
    assert [t.id for t in script.turns] == ["default", "design-001", "rulings", "ask"]
    design = script.turns[1]
    assert design.result is not None
    assert (design.result.tokens_in, design.result.tokens_out) == (41210, 6893)
    assert design.result.cost == pytest.approx(0.30)
    assert [q.id for q in design.awaiting_input.questions] == ["OQ-3", "OQ-4"]  # type: ignore[union-attr]


# -- prepare_demo_project --------------------------------------------------------


def test_prepare_demo_project_sandboxes_and_cleans_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_home = Path(os.environ["HOME"])
    monkeypatch.setenv(SCRIPT_ENV, "/elsewhere.yaml")
    monkeypatch.delenv("MAESTRO_CRITIC_GATE", raising=False)
    monkeypatch.setenv("OPEN_MAESTRO_MCP_CONFIG", "/operator/mcp.json")
    monkeypatch.setenv("OPEN_MAESTRO_CAPABILITIES", "/operator/capabilities.yaml")
    cwd = Path.cwd()
    args = _demo_args("--runtime", "claude-cli", "--mcp-config", "/operator/flag-mcp.json")
    with demo.prepare_demo_project(args) as project:
        assert Path.cwd() == project.root
        assert project.root.name == "acme-claims-portal"
        assert os.environ[SCRIPT_ENV] == str(demo.SCRIPT_PATH)
        assert os.environ["MAESTRO_CRITIC_GATE"] == "off"
        # The operator's MCP config never reaches the demo (e3 Admin > MCP).
        mcp = project.root / ".open-maestro" / "mcp.json"
        assert os.environ["OPEN_MAESTRO_MCP_CONFIG"] == str(mcp) and mcp.is_file()
        assert args.mcp_config is None  # --mcp-config is the first MCP candidate
        assert "OPEN_MAESTRO_CAPABILITIES" not in os.environ
        assert Path.home() == project.home and project.home.is_relative_to(project.base)
        assert args.runtime == "scripted"
        assert (args.skip_sync, args.no_memory, args.no_llm_route) == (True, True, True)
        base = project.base
    assert not base.exists()
    assert Path.cwd() == cwd
    assert os.environ[SCRIPT_ENV] == "/elsewhere.yaml"
    assert "MAESTRO_CRITIC_GATE" not in os.environ
    assert os.environ["OPEN_MAESTRO_MCP_CONFIG"] == "/operator/mcp.json"
    assert os.environ["OPEN_MAESTRO_CAPABILITIES"] == "/operator/capabilities.yaml"
    assert Path.home() == real_home


def test_demo_registers_in_the_sandbox_registry_only() -> None:
    real_home = Path.home()
    with demo.prepare_demo_project(_demo_args()) as project:
        register_cwd_if_initialized(project.root)
        [entry] = ProjectRegistry().list()
        assert entry.name == demo.DEMO_PROJECT_NAME
        assert entry.summary is not None and entry.summary.overall_completion == 26
    assert not (real_home / ".open-maestro").exists()


def test_demo_requires_ui(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["maestro", "--demo"])
    with pytest.raises(SystemExit) as exc:
        import asyncio

        asyncio.run(cli.main_async())
    assert exc.value.code == 2
    assert "--demo requires --ui" in capsys.readouterr().err


# -- the console in demo mode ----------------------------------------------------


async def test_project_reports_demo(demo_console: tuple[httpx.AsyncClient, Any, Path]) -> None:
    client, _app, root = demo_console
    body = (await client.get("/api/project")).json()
    assert body["demo"] is True
    assert body["name"] == demo.DEMO_PROJECT_NAME
    # e2 B1.4 (DN-e2-3): the demo turns the critic gate off, so it never pauses.
    assert body["critic_mode"] == "off"
    assert body["initialized"] is True
    runs = (await client.get("/api/runs")).json()["runs"]
    assert [r["id"] for r in runs] == PAST_IDS[::-1]
    assert root.is_dir()


async def test_project_is_not_demo_without_the_flag(tmp_path: Path) -> None:
    app = create_app(tmp_path, token=TOKEN, port=PORT)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url=f"http://127.0.0.1:{PORT}"
    ) as client:
        await client.post("/api/auth", json={"token": TOKEN})
        assert (await client.get("/api/project")).json()["demo"] is False


async def test_design_001_then_rulings(demo_console: tuple[httpx.AsyncClient, Any, Path]) -> None:
    client, app, root = demo_console
    before = (await client.get("/api/milestones")).json()
    blueprint = next(m for m in before["epics"][0]["milestones"] if m["id"] == "design-blueprint")
    assert blueprint["artifact_check"]["required_missing"] == ["docs/blueprint*.md"]

    record = await _run(client, app, {"prompt_id": "design-001"})
    assert record["status"] == "awaiting_input"
    assert record["runtime"] == "scripted"
    assert record["critic_verdict"] == "WARN"
    assert record["tokens"] == {"input": 41210, "output": 6893}
    assert record["cost"] == pytest.approx(0.30)
    assert (root / BLUEPRINT).read_text().startswith("# Claims Intake Blueprint")
    events = (await client.get(f"/api/runs/{record['id']}/events")).json()["events"]
    names = [e.get("event", e.get("type")) for e in events]
    # One replay, although the PM hands off from research (read-only) to a writer.
    assert names.count("chain.critic_gate") == 1, names
    assert names.count("tool.call") == 5, names

    batch = (await client.get("/api/awaiting-input")).json()["batch"]
    questions = batch["questions"]
    assert [q["register_id"] for q in questions] == ["OQ-3", "OQ-4"]

    resp = await client.post(
        "/api/awaiting-input",
        json={"batch_id": batch["id"], "answers": {"1": "REST + OpenAPI 3.1", "2": "DEFER"}},
    )
    assert resp.status_code in (200, 202), resp.text
    await app.state.runs.wait_idle(timeout=15)
    follow = (await client.get(f"/api/runs/{resp.json()['run_id']}")).json()
    runs = (await client.get("/api/runs?limit=2")).json()["runs"]
    assert [r["id"] for r in runs] == [follow["id"], record["id"]]  # newest first
    assert follow["status"] == "completed"
    assert follow["runtime"] == "scripted"
    assert "D-7" in (root / "docs" / "design-decisions.md").read_text()
    assert (await client.get("/api/awaiting-input")).json() == {"batch": None}

    after = (await client.get("/api/milestones")).json()
    blueprint = next(m for m in after["epics"][0]["milestones"] if m["id"] == "design-blueprint")
    assert blueprint["artifact_check"]["required_missing"] == []


async def test_design_001_critic_gate_is_recorded(
    demo_console: tuple[httpx.AsyncClient, Any, Path],
) -> None:
    """e2 B1.2 (DN-e2-11 (2)): the scripted WARN is a ``critic_gates`` row with
    its 2 findings and file, so demo step 8 needs no extra fixture; the
    ``rulings`` turn keeps its metadata-only PASS (no gate event)."""
    client, app, _root = demo_console
    record = await _run(client, app, {"prompt_id": "design-001"})
    (gate,) = record["critic_gates"]
    assert (gate["n"], gate["verdict"], gate["critic"], gate["mode"]) == (
        1,
        "WARN",
        "artifact-critic",
        "advisory",
    )
    assert gate["files"] == [BLUEPRINT]
    assert [f["loc"] for f in gate["findings"]] == [f"{BLUEPRINT}:12", f"{BLUEPRINT}:20"]
    batch = (await client.get("/api/awaiting-input")).json()["batch"]
    resp = await client.post(
        "/api/awaiting-input",
        json={"batch_id": batch["id"], "answers": {"1": "REST + OpenAPI 3.1", "2": "DEFER"}},
    )
    await app.state.runs.wait_idle(timeout=15)
    follow = (await client.get(f"/api/runs/{resp.json()['run_id']}")).json()
    assert follow["critic_gates"] == [] and follow["critic_verdict"] == "PASS"


async def test_demo_forces_scripted_even_when_pinned(
    demo_console: tuple[httpx.AsyncClient, Any, Path],
) -> None:
    client, app, _root = demo_console
    record = await _run(
        client,
        app,
        {"text": "Which risks touch attachments?", "runtime": "claude-cli", "swarm": True},
    )
    assert record["runtime"] == "scripted"
    assert record["status"] == "completed"
    assert "demo replay" in (await client.get(f"/api/runs/{record['id']}")).json()["result_text"]


async def test_demo_makes_no_non_loopback_connection(
    demo_console: tuple[httpx.AsyncClient, Any, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    attempts: list[Any] = []

    def _loopback(address: Any) -> bool:
        host = address[0] if isinstance(address, tuple) else address
        try:
            return ipaddress.ip_address(host).is_loopback
        except ValueError:
            return host == "localhost" or isinstance(address, str)  # AF_UNIX paths

    real_connect = socket.socket.connect
    real_create = socket.create_connection

    def guarded_connect(self: socket.socket, address: Any) -> Any:
        if not _loopback(address):
            attempts.append(address)
            raise OSError(f"demo mode must not connect to {address!r}")
        return real_connect(self, address)

    def guarded_create(address: Any, *args: Any, **kwargs: Any) -> socket.socket:
        if not _loopback(address):
            attempts.append(address)
            raise OSError(f"demo mode must not connect to {address!r}")
        return real_create(address, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(socket, "create_connection", guarded_create)

    client, app, _root = demo_console
    design = await _run(client, app, {"prompt_id": "design-001"})
    batch = (await client.get("/api/awaiting-input")).json()["batch"]
    await client.post(
        "/api/awaiting-input",
        json={"batch_id": batch["id"], "answers": {"1": "REST", "2": "DEFER"}},
    )
    await app.state.runs.wait_idle(timeout=15)
    ask = await _run(client, app, {"text": "Summarise the open questions", "chain": True})
    other = await _run(client, app, {"prompt_id": "design-002"})
    assert design["status"] == "awaiting_input"
    assert ask["status"] == other["status"] == "completed"
    assert attempts == []


def _write_scripted_blueprint(root: Path, turn_id: str) -> Path:
    """Why/What: writes the blueprint exactly as the script's *turn_id* turn
    does (the script output is fixed), so ledger hashes can be recomputed."""
    [turn] = [t for t in load_script(demo.SCRIPT_PATH).turns if t.id == turn_id]
    [content] = [f.content for f in turn.write_files if f.path == BLUEPRINT]
    doc = root / BLUEPRINT
    doc.write_text(content, encoding="utf-8")
    return doc


def test_fixture_ships_passing_gate_ledgers_for_final_gated_docs(tmp_path: Path) -> None:
    """Step 10: the gated docs' final bytes (fixture + the rulings blueprint)
    each have a shipped deep-review ledger that passes ``check``."""
    root = demo.copy_fixture(tmp_path)
    _write_scripted_blueprint(root, "rulings")
    ledger = GateLedger().for_project(root)
    gated = [str(p.relative_to(root)) for p in find_blueprint_artifacts(root)]
    assert gated == [
        BLUEPRINT,
        "docs/intake-api-contract-v0.md",
        "docs/template-spec.md",
    ]
    for rel in gated:
        doc = root / rel
        assert (default_store(root) / f"{sha(doc)}.json").is_file(), rel
        assert ledger.check(doc, profile=GATE_PROFILE) == [], rel
    plan = MilestoneStore(root).load(create_if_missing=False)
    milestone = next(m for m in plan.epics[0].milestones if m.id == "design-blueprint")
    assert milestone_review_problems(root, milestone) == []
    # The design-001 draft was never reviewed: only the ruled version passes.
    draft = _write_scripted_blueprint(root, "design-001")
    assert ledger.check(draft, profile=GATE_PROFILE) != []


async def test_launch_form_shows_remembered_inputs(
    demo_console: tuple[httpx.AsyncClient, Any, Path],
) -> None:
    client, _app, _root = demo_console
    body = (await client.get("/api/prompts?milestone=design-blueprint")).json()
    design = next(p for p in body["prompts"] if p["id"] == "design-001")
    assert [(i["key"], i["label"], i["remembered"]) for i in design["inputs"]] == [
        ("epic_name", "Epic name", "Claims intake modernisation"),
        ("target_repo", "Target repository", "acme-claims-api"),
    ]


def test_fixture_playbook_keeps_the_bundled_prompt_ids() -> None:
    from open_maestro.milestones import playbook

    bundled = Path(playbook.__file__).parent / "playbooks" / "software-consulting.yaml"
    fixture = demo.FIXTURE_DIR / demo.FIXTURE_STATE_DIR / "playbook.yaml"

    def ids(path: Path) -> dict[str, list[str]]:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        return {m: [p["id"] for p in ps] for m, ps in raw["milestone_prompts"].items()}

    assert ids(fixture) == ids(bundled)


async def test_step_10_mark_complete_without_force(
    demo_console: tuple[httpx.AsyncClient, Any, Path],
) -> None:
    client, app, root = demo_console
    await _run(client, app, {"prompt_id": "design-001"})
    batch = (await client.get("/api/awaiting-input")).json()["batch"]
    await client.post(
        "/api/awaiting-input",
        json={"batch_id": batch["id"], "answers": {"1": "REST + OpenAPI 3.1", "2": "DEFER"}},
    )
    await app.state.runs.wait_idle(timeout=15)
    resp = await client.patch(
        "/api/milestones/default/design-blueprint", json={"status": "completed"}
    )
    assert resp.status_code == 200, resp.text
    plan = MilestoneStore(root).load(create_if_missing=False)
    milestone = next(m for m in plan.epics[0].milestones if m.id == "design-blueprint")
    assert milestone.status.value == "completed"


def test_fixture_yaml_parses() -> None:
    for path in demo.FIXTURE_DIR.rglob("*.yaml"):
        assert yaml.safe_load(path.read_text(encoding="utf-8")) is not None, path


async def test_demo_seeds_todos_and_memory_is_off(
    demo_console: tuple[httpx.AsyncClient, Any, Path],
) -> None:
    """DN-e2-11 (5): the Todos screen has a few seeded todos; DN-e2-8: memory is
    off in demo mode, so the notes panel shows its notice and nothing 500s."""
    client, _app, root = demo_console
    todos = (await client.get("/api/todos")).json()["todos"]
    assert [t["status"] for t in todos] == ["pending", "in_progress", "blocked"]
    assert (root / ".open-maestro" / "todos.json").is_file()
    status = (await client.get("/api/memory/status")).json()
    assert status["available"] is False and "Demo mode" in status["reason"]
    assert (await client.get("/api/memory/search?q=x")).status_code == 503


# -- git baseline (DN-e2-11 (3), e2 B4.1) ------------------------------------------


def _git(root: Path, *args: str) -> str:
    out = subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, check=True
    )
    return out.stdout.strip()


def test_copy_fixture_commits_a_git_baseline(tmp_path: Path) -> None:
    """Step 9 has a real diff: one baseline commit by the demo identity; the
    design-blueprint runs' seeded outputs stay uncommitted; ``.open-maestro/``
    is ignored (its own ``.gitignore``, as maestro writes it)."""
    root = demo.copy_fixture(tmp_path)
    assert _git(root, "rev-list", "--count", "HEAD") == "1"
    assert _git(root, "log", "-1", "--format=%an <%ae>|%s") == (
        f"{demo.GIT_NAME} <{demo.GIT_EMAIL}>|{demo.BASELINE_MESSAGE}"
    )
    tracked = set(_git(root, "ls-files").splitlines())
    assert "docs/execution-plan-claims-intake.md" in tracked
    assert not any(p.startswith(".open-maestro") for p in tracked)
    assert _git(root, "check-ignore", ".open-maestro/milestones.yaml")
    dirty = sorted(line[3:] for line in _git(root, "status", "--porcelain").splitlines())
    assert dirty == sorted(demo.GENERATED_ARTIFACTS)


def test_seeded_completed_runs_carry_the_baseline_head(tmp_path: Path) -> None:
    root = demo.copy_fixture(tmp_path)
    head = _git(root, "rev-parse", "HEAD")
    records = RunRecordStore(root).list_recent(limit=50)
    assert {r.git_head for r in records if r.status.value == "completed"} == {head}
    assert {r.git_head for r in records if r.status.value != "completed"} == {None}


async def test_step_09_artifact_diff_shows_the_blueprint(
    demo_console: tuple[httpx.AsyncClient, Any, Path],
) -> None:
    """X-2 / MAE-134 AC1 in demo mode: after design-001 the design-blueprint
    diff, based on the earliest seeded run, lists the blueprint as new."""
    client, app, root = demo_console
    head = _git(root, "rev-parse", "HEAD")
    design = await _run(client, app, {"prompt_id": "design-001"})
    assert design["git_head"] == head
    body = (await client.get("/api/artifacts?milestone=default/design-blueprint")).json()
    assert body["git"] is True and body["notice"] is None
    assert body["base"]["kind"] == "run" and body["base"]["ref"] == head
    assert body["base"]["run_id"] == PAST_IDS[8]  # the earliest completed design run
    files = {f["path"]: f for f in body["files"]}
    blueprint = files[BLUEPRINT]
    assert (blueprint["status"], blueprint["removed"]) == ("untracked", 0)
    assert blueprint["added"] == len((root / BLUEPRINT).read_text().splitlines())
    for path in demo.GENERATED_ARTIFACTS:
        assert files[path]["status"] == "untracked"
    assert files["docs/intake-api-contract-v0.md"]["status"] == "unchanged"
    query = f"milestone=default/design-blueprint&path={BLUEPRINT}"
    [entry] = (await client.get(f"/api/artifacts/diff?{query}")).json()["files"]
    assert "+# Claims Intake Blueprint" in entry["diff"]


def test_git_baseline_ignores_the_users_git_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The user's global config, template dir and hooks never apply, an
    inherited ``GIT_DIR`` does not steer it, and nothing is written to HOME."""
    home, hooks, template = tmp_path / "home", tmp_path / "hooks", tmp_path / "template"
    marker = tmp_path / "hook-ran"
    for directory in (hooks, template / "hooks"):
        directory.mkdir(parents=True)
        hook = directory / "pre-commit"
        hook.write_text(f"#!/bin/sh\ntouch {marker}\n")
        hook.chmod(0o755)
    (template / "template-marker").write_text("x")
    home.mkdir()
    (home / ".gitconfig").write_text(
        "[user]\n\tname = Someone Else\n\temail = someone@example.com\n"
        f"[core]\n\thooksPath = {hooks}\n[init]\n\ttemplateDir = {template}\n"
        "[commit]\n\tgpgsign = true\n"
    )
    before = _tree_digest(home)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "elsewhere"))
    out = tmp_path / "out"
    out.mkdir()
    root = demo.copy_fixture(out)
    monkeypatch.delenv("GIT_DIR")
    assert _git(root, "log", "-1", "--format=%an") == demo.GIT_NAME
    assert not marker.exists()
    assert not (root / ".git" / "template-marker").exists()
    assert not (tmp_path / "elsewhere").exists()
    assert _tree_digest(home) == before


def test_git_baseline_ignores_xdg_ignore_and_attributes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``$XDG_CONFIG_HOME/git/{ignore,attributes}`` are not config files, so
    ``GIT_CONFIG_GLOBAL`` does not stop them: a hostile one must change neither
    the tracked set nor the baseline tree."""

    def baseline(name: str) -> tuple[list[str], str]:
        out = tmp_path / name
        out.mkdir()
        root = demo.copy_fixture(out)
        return _git(root, "ls-files").splitlines(), _git(root, "rev-parse", "HEAD^{tree}")

    pristine = tmp_path / "pristine"
    (pristine / ".config").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(pristine))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(pristine / ".config"))
    expected_files, expected_tree = baseline("a")
    hostile = tmp_path / "hostile"
    (hostile / ".config" / "git").mkdir(parents=True)
    (hostile / ".config" / "git" / "ignore").write_text("docs/*.md\n*.yaml\n")
    (hostile / ".config" / "git" / "attributes").write_text("*.md filter=x\n")
    monkeypatch.setenv("HOME", str(hostile))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(hostile / ".config"))
    files, tree = baseline("b")
    assert len(expected_files) > 5
    assert files == expected_files
    assert tree == expected_tree


def test_no_git_demo_still_works(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """``git`` missing: no repo, no crash, and no run claims a ``git_head``."""
    empty = tmp_path / "bin"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    root = demo.copy_fixture(tmp_path)
    assert not (root / ".git").exists()
    assert {r.git_head for r in RunRecordStore(root).list_recent(limit=50)} == {None}


async def test_no_git_artifacts_show_the_notice(
    fast: None, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """MAE-134/AC2 in demo mode: step 9 degrades to the non-git notice."""
    empty = tmp_path / "bin"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    with demo.prepare_demo_project(_demo_args()) as project:
        app = create_app(project.root, token=TOKEN, port=PORT)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url=f"http://127.0.0.1:{PORT}"
        ) as client:
            await client.post("/api/auth", json={"token": TOKEN})
            body = (await client.get("/api/artifacts?milestone=default/design-blueprint")).json()
    assert body["git"] is False and "not a git repository" in body["notice"]


def test_demo_turns_deep_review_off(monkeypatch: pytest.MonkeyPatch) -> None:
    """DN-e2-11 (4): with a git repo the auto deep review would see a new blueprint."""
    monkeypatch.delenv("MAESTRO_DEEP_REVIEW", raising=False)
    with demo.prepare_demo_project(_demo_args()):
        assert os.environ["MAESTRO_DEEP_REVIEW"] == "off"
    assert "MAESTRO_DEEP_REVIEW" not in os.environ
