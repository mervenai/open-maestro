"""``POST /api/session/reset`` (MAE-203, design §7.11).

The console keeps one ``ConversationState`` per process. Resetting it lets the
operator recover from a poisoned backend session from the browser, instead of
restarting the console from a terminal (UAT qa-003, D-3).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("sse_starlette")

from ui_console_support import (  # noqa: E402
    console_client,
    init_project,
    slow_turn,
    wait_for,
    write_script,
)

from open_maestro.events.bus import EventBus  # noqa: E402
from open_maestro.turns.lock import RunLock  # noqa: E402

DEAD = "401e2bea-1c0f-4920-921e-d8c3d0265376"


@pytest.fixture
def project(tmp_path: Path) -> Path:
    init_project(tmp_path)
    return tmp_path


async def test_reset_clears_the_conversation_and_notifies(project: Path) -> None:
    """What: 200 {reset: true, session_id: <old>}; the state is fresh; a
    ``notice`` says the next turn starts a new session. Test: this test."""
    events: list[tuple[str, dict[str, Any]]] = []

    def handler(event: str, payload: dict[str, Any]) -> None:
        events.append((event, payload))

    bus = EventBus()
    bus.on("notice", handler)
    try:
        await _reset_scenario(project, events)
    finally:
        bus.off("notice", handler)


async def _reset_scenario(project: Path, events: list[tuple[str, dict[str, Any]]]) -> None:
    async with console_client(project) as (client, app):
        state = app.state.runs.state
        state.session_id, state.session_runtime = DEAD, "claude-cli"
        state.history.append({"role": "user", "content": "earlier"})
        state.prior_turn_output = "earlier answer"
        state.current_epic_id, state.current_milestone_id = "default", "intake-discovery"

        resp = await client.post("/api/session/reset")

        assert resp.status_code == 200, resp.text
        assert resp.json() == {"reset": True, "session_id": DEAD}
        fresh = app.state.runs.state
        assert fresh.session_id is None and fresh.session_runtime is None
        assert fresh.history == [] and fresh.prior_turn_output is None
        assert (fresh.current_epic_id, fresh.current_milestone_id) == (
            "default",
            "intake-discovery",
        )
        notices = [p for e, p in events if e == "notice"]
        assert notices and "new session" in notices[-1]["message"]

        again = await client.post("/api/session/reset")
        assert again.json() == {"reset": True, "session_id": None}


async def test_reset_while_a_run_is_active_is_409(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Why/What: the running turn owns the state; resetting under it would be
    overwritten when it ends. 409 run_in_progress. Test: this test."""
    path = write_script(project, [slow_turn("ask")])
    monkeypatch.setenv("OPEN_MAESTRO_SCRIPT", str(path))
    monkeypatch.delenv("OPEN_MAESTRO_SCRIPT_FAST", raising=False)
    async with console_client(project) as (client, app):
        run_id = (await client.post("/api/runs", json={"text": "slow", "chain": False})).json()[
            "run_id"
        ]
        await wait_for(lambda: RunLock(project).path.exists())
        resp = await client.post("/api/session/reset")
        assert resp.status_code == 409
        assert resp.json()["error"] == "run_in_progress"
        await client.post(f"/api/runs/{run_id}/cancel")
        await app.state.runs.wait_idle(timeout=10)


async def test_reset_without_turn_support_is_503(tmp_path: Path) -> None:
    import httpx

    from open_maestro.ui.app import create_app

    init_project(tmp_path)
    app = create_app(tmp_path, token="t", port=8799)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8799") as c:
        assert (await c.post("/api/auth", json={"token": "t"})).status_code == 204
        assert (await c.post("/api/session/reset")).status_code == 503
