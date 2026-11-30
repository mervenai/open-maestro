"""``GET /api/prompts`` (MAE-123): read-only prompt cards with inputs and history."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

pytest.importorskip("fastapi")
pytest.importorskip("sse_starlette")

from ui_console_support import (  # noqa: E402
    RULINGS_TURN,
    console_client,
    design_turn,
    init_project,
    wait_run_done,
    write_script,
)

from open_maestro.milestones.commands import (  # noqa: E402
    get_current_or_next_milestone_prompts,
    next_milestone_target,
)
from open_maestro.milestones.store import MilestoneStore  # noqa: E402


async def test_uninitialised_project_is_404_and_creates_nothing(tmp_path: Path) -> None:
    """Why: a GET must never create the plan (unlike /next's store.load()).
    What: 404 not_initialized; no .open-maestro directory afterwards.
    Test: this test."""
    async with console_client(tmp_path) as (client, _app):
        resp = await client.get("/api/prompts")
        assert resp.status_code == 404 and resp.json()["error"] == "not_initialized"
        assert (await client.get("/api/prompts?milestone=design-blueprint")).status_code == 404
    assert not (tmp_path / ".open-maestro").exists()


async def test_default_milestone_is_the_next_target(tmp_path: Path) -> None:
    """What: without ?milestone the /next target is used (read-only helper,
    same answer as /next's). Test: this test."""
    init_project(tmp_path)
    plan = MilestoneStore(tmp_path).load(create_if_missing=False)
    epic_id, milestone = next_milestone_target(plan)  # type: ignore[misc]
    _, next_epic, next_ms = get_current_or_next_milestone_prompts(tmp_path, tmp_path)
    assert (epic_id, milestone.id) == (next_epic, next_ms)
    async with console_client(tmp_path) as (client, _app):
        body = (await client.get("/api/prompts")).json()
    assert body["milestone"]["id"] == milestone.id and body["milestone"]["epic_id"] == epic_id


async def test_prompt_cards_inputs_gating_and_history(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Why: the Launch cards show inputs (with remembered answers), what is
    gated, and when each prompt last ran with what status and cost.
    What: before any run design-002 is gated (after_satisfied false) and no
    history; after a design-001 run with input_answers, design-001 has
    history {last_run_at, status awaiting_input, cost} and remembered "claims",
    and design-002 is unlocked. Test: this test."""
    init_project(tmp_path)
    monkeypatch.setenv(
        "OPEN_MAESTRO_SCRIPT", str(write_script(tmp_path, [design_turn(), RULINGS_TURN]))
    )
    monkeypatch.setenv("OPEN_MAESTRO_SCRIPT_FAST", "1")
    async with console_client(tmp_path) as (client, app):
        body = (await client.get("/api/prompts?milestone=design-blueprint")).json()
        assert body["milestone"]["id"] == "design-blueprint"
        first, second = body["prompts"]
        assert first["id"] == "design-001" and first["agent_hint"] == "analyst"
        assert first["inputs"] == [
            {
                "key": "focus",
                "label": "Which area should the contract cover?",
                "default": "",
                "remembered": None,
            },
            {"key": "style", "label": "API style?", "default": "REST", "remembered": None},
        ]
        assert first["history"] is None and first["after_satisfied"] is True
        assert first["artifact_target"] == "docs/contract.md" and first["tags"] == ["specify"]
        assert second["after"] == "design-001" and second["after_satisfied"] is False
        assert second["read_only"] is True

        run_id = (
            await client.post(
                "/api/runs",
                json={
                    "prompt_id": "design-001",
                    "input_answers": {"focus": "claims"},
                    "chain": False,
                },
            )
        ).json()["run_id"]
        await wait_run_done(client, app, run_id)
        after = (await client.get("/api/prompts?milestone=default/design-blueprint")).json()
    first, second = after["prompts"]
    assert first["history"]["status"] == "awaiting_input"
    assert first["history"]["cost"] == 0.0116 and first["history"]["last_run_at"]
    assert first["inputs"][0]["remembered"] == "claims"
    assert second["after_satisfied"] is True


async def test_unknown_milestone_is_404(tmp_path: Path) -> None:
    """What: ?milestone=nope -> 404 unknown_milestone. Test: this test."""
    init_project(tmp_path)
    async with console_client(tmp_path) as (client, _app):
        resp = await client.get("/api/prompts?milestone=nope")
    assert resp.status_code == 404 and resp.json()["error"] == "unknown_milestone"


async def test_prompts_get_writes_nothing(tmp_path: Path) -> None:
    """Why: GETs are read-only (design §7.11).
    What: the plan file and state directory listing are unchanged by a GET.
    Test: this test."""
    init_project(tmp_path)
    plan_file = MilestoneStore(tmp_path).file_path
    before = (plan_file.read_bytes(), sorted(p.name for p in plan_file.parent.iterdir()))
    async with console_client(tmp_path) as (client, _app):
        assert (await client.get("/api/prompts")).status_code == 200
    assert (plan_file.read_bytes(), sorted(p.name for p in plan_file.parent.iterdir())) == before
    assert yaml.safe_load(plan_file.read_text())
