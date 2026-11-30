"""Mid-turn interactions through WebIO (MAE-128, design §7.5)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("sse_starlette")

from ui_console_support import (  # noqa: E402
    ASK_TURN,
    console_client,
    console_context,
    init_project,
    wait_for,
    wait_run_done,
    write_script,
)

from open_maestro.events.bus import EventBus  # noqa: E402
from open_maestro.turns import service as service_mod  # noqa: E402
from open_maestro.turns.io import ESCALATION_CONFIRM, Choice  # noqa: E402
from open_maestro.ui.webio import (  # noqa: E402
    InteractionAlreadyResolved,
    InteractionNotFound,
    InvalidInteractionValue,
    WebIO,
)


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Why/What: a project where prefer-local finds no local model, so the turn
    asks ``escalation.confirm`` before running the scripted ``ask`` turn."""
    init_project(tmp_path)
    monkeypatch.setenv("OPEN_MAESTRO_SCRIPT", str(write_script(tmp_path, [ASK_TURN])))
    monkeypatch.setenv("OPEN_MAESTRO_SCRIPT_FAST", "1")

    def selector(profile: Any, **kwargs: Any) -> tuple[str, str | None]:
        if kwargs.get("prefer_local"):
            raise RuntimeError("no local model")
        return "scripted", "frontier-model"

    monkeypatch.setattr(service_mod, "select_runtime_for_task", selector)
    return tmp_path


def _unpinned(root: Path):
    ctx = console_context(root)
    ctx.default_runtime = None  # let the (patched) router choose
    return ctx


def _events(names: list[str]):
    def handler(event: str, payload: dict[str, Any]) -> None:
        if event.startswith("interaction.") or event == "notice":
            names.append(event)

    return handler


async def test_escalation_confirm_round_trip(project: Path) -> None:
    """Why: the escalation confirm is the v1 mid-turn interaction.
    What: launch with prefer_local -> interaction.requested; GET lists one
    confirm (key escalation.confirm, run id, message, default true); POST true
    -> 204, the turn escalates and completes; a second POST -> 409.
    Test: this test."""
    seen: list[str] = []
    handler = _events(seen)
    EventBus().on("*", handler)
    try:
        async with console_client(project, _unpinned(project)) as (client, app):
            run_id = (
                await client.post(
                    "/api/runs", json={"text": "Do it", "prefer_local": True, "chain": False}
                )
            ).json()["run_id"]
            await wait_for(lambda: app.state.webio.pending())
            pending = (await client.get("/api/interactions")).json()["pending"]
            assert len(pending) == 1
            item = pending[0]
            assert item["key"] == ESCALATION_CONFIRM and item["kind"] == "confirm"
            assert item["run_id"] == run_id and item["default"] is True
            assert "Escalate to scripted/frontier-model" in item["message"]

            assert (
                await client.post(f"/api/interactions/{item['id']}", json={"value": True})
            ).status_code == 204
            again = await client.post(f"/api/interactions/{item['id']}", json={"value": True})
            assert again.status_code == 409 and again.json()["error"] == "already_resolved"
            record = await wait_run_done(client, app, run_id)
            assert (await client.get("/api/interactions")).json() == {"pending": []}
    finally:
        EventBus().off("*", handler)
    assert record["status"] == "completed" and record["result_text"].startswith("Answered.")
    assert seen.index("interaction.requested") < seen.index("interaction.resolved")
    assert "notice" in seen  # "Escalating to scripted/frontier-model."


async def test_interaction_timeout_cancels_the_turn(project: Path) -> None:
    """Why: an unanswered question must not hold the run slot forever (30 min;
    shortened here). What: timeout -> None (Esc) -> record cancelled, lock free.
    Test: this test."""
    async with console_client(project, _unpinned(project)) as (client, app):
        app.state.webio.timeout = 0.05
        run_id = (
            await client.post(
                "/api/runs", json={"text": "Do it", "prefer_local": True, "chain": False}
            )
        ).json()["run_id"]
        record = await wait_run_done(client, app, run_id)
        assert record["status"] == "cancelled"
        assert (await client.get("/api/interactions")).json() == {"pending": []}


async def test_answer_errors(project: Path) -> None:
    """What: unknown id -> 404; missing value -> 422; wrong type -> 422 and the
    question stays open; null -> 204 and the turn is cancelled. Test: this test."""
    async with console_client(project, _unpinned(project)) as (client, app):
        assert (await client.post("/api/interactions/nope", json={"value": 1})).status_code == 404
        run_id = (
            await client.post(
                "/api/runs", json={"text": "Do it", "prefer_local": True, "chain": False}
            )
        ).json()["run_id"]
        item = (await wait_for(lambda: app.state.webio.pending()))[0]
        assert (await client.post(f"/api/interactions/{item.id}", json={})).status_code == 422
        bad = await client.post(f"/api/interactions/{item.id}", json={"value": "yes"})
        assert bad.status_code == 422 and bad.json()["error"] == "invalid_value"
        assert (
            await client.post(f"/api/interactions/{item.id}", json={"value": None})
        ).status_code == 204
        record = await wait_run_done(client, app, run_id)
        assert record["status"] == "cancelled"


async def test_webio_select_filters_clone_choices_and_validates() -> None:
    """Why: gh cloning is disabled in the web flow (design §7.5).
    What: repo.clarify drops clone/org choices; a select answer outside the
    choices is refused; rulings() postpones; resolve on unknown ids raises.
    Test: this test."""
    import asyncio

    io = WebIO(EventBus())
    choices = [
        Choice("Here", "/p"),
        Choice("Clone", "__clone__:https://x/y.git"),
        Choice("Clone...", "__clone_prompt__"),
        Choice("Org", "__org__"),
        Choice("Other", "__other__"),
    ]
    task = asyncio.create_task(io.select("repo.clarify", "Which repo?", choices))
    await wait_for(lambda: io.pending())
    item = io.pending()[0]
    assert [c.value for c in item.choices or []] == ["/p", "__other__"]
    # Wire shape the console SPA (PR #51) reads: {value, label}.
    assert item.to_json()["choices"] == [
        {"value": "/p", "label": "Here"},
        {"value": "__other__", "label": "Other"},
    ]
    with pytest.raises(InvalidInteractionValue):
        io.resolve(item.id, "__org__")
    io.resolve(item.id, "/p")
    assert await task == "/p"
    with pytest.raises(InteractionAlreadyResolved):
        io.resolve(item.id, "/p")
    with pytest.raises(InteractionNotFound):
        io.resolve("missing", "/p")
    assert await io.rulings(None) is None  # type: ignore[arg-type]


async def test_cancelled_turn_withdraws_its_question(project: Path) -> None:
    """What: cancelling the run while it waits removes the pending interaction.
    Test: this test."""
    async with console_client(project, _unpinned(project)) as (client, app):
        run_id = (
            await client.post(
                "/api/runs", json={"text": "Do it", "prefer_local": True, "chain": False}
            )
        ).json()["run_id"]
        await wait_for(lambda: app.state.webio.pending())
        assert (await client.post(f"/api/runs/{run_id}/cancel")).status_code == 202
        record = await wait_run_done(client, app, run_id)
        assert record["status"] == "cancelled"
        assert app.state.webio.pending() == []


async def test_cancel_while_announcing_the_answer_still_cancels() -> None:
    """Why: a cancel that lands while ``interaction.resolved`` is being emitted
    must not be swallowed (code review finding 5).
    What: the answered confirm's task raises CancelledError instead of returning.
    Test: this test."""
    import asyncio

    from open_maestro.ui.webio import RESOLVED

    bus = EventBus()
    announcing = asyncio.Event()

    async def slow(event: str, payload: dict[str, Any]) -> None:
        announcing.set()
        await asyncio.sleep(0.2)

    bus.on(RESOLVED, slow)
    try:
        io = WebIO(bus)
        task = asyncio.create_task(io.confirm("k", "Proceed?"))
        await wait_for(lambda: io.pending())
        io.resolve(io.pending()[0].id, True)
        await asyncio.wait_for(announcing.wait(), 2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    finally:
        bus.off(RESOLVED, slow)
