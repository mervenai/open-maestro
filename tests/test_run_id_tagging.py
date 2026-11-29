"""run_id tagging of bus events (MAE-114, design §7.4/§7.7).

``EventBus.emit`` adds the ``run_id`` context variable to every payload emitted
inside a turn. These tests set the variable directly (as ``TurnService.run``
does) so they pin the bus contract without a runtime; the end-to-end path
through ``TurnService`` is covered by ``tests/test_run_records.py``.
"""

from __future__ import annotations

import asyncio
import io
import json
from collections.abc import Iterator
from typing import Any

import pytest

from open_maestro.events.bus import CLI_STREAM_SOURCE, EventBus
from open_maestro.events.stream import StreamingHandler, ndjson_line
from open_maestro.runtime.stream_parse import ParsedEvent
from open_maestro.runtime.stream_printer import bus_event_forwarder
from open_maestro.turns import run_id

Seen = list[tuple[str, dict[str, Any]]]


@pytest.fixture
def bus() -> Iterator[EventBus]:
    """A fresh singleton bus for the test, discarded afterwards."""
    EventBus._instance = None
    yield EventBus()
    EventBus._instance = None


def _recorder(bus: EventBus) -> Seen:
    seen: Seen = []
    bus.on("*", lambda name, payload: seen.append((name, payload)))
    return seen


async def test_event_inside_turn_is_tagged_without_mutating_payload(bus: EventBus) -> None:
    seen = _recorder(bus)
    payload = {"agent_id": "engineer"}
    token = run_id.set("RUN-A")
    try:
        await bus.emit("agent.selected", payload)
    finally:
        run_id.reset(token)
    assert seen == [("agent.selected", {"agent_id": "engineer", "run_id": "RUN-A"})]
    assert payload == {"agent_id": "engineer"}  # emitter's dict untouched


async def test_event_outside_turn_has_no_run_id(bus: EventBus) -> None:
    seen = _recorder(bus)
    await bus.emit("session.saved", {"session_id": "s1"})
    assert seen == [("session.saved", {"session_id": "s1"})]


async def test_explicit_run_id_in_payload_wins(bus: EventBus) -> None:
    seen = _recorder(bus)
    token = run_id.set("RUN-A")
    try:
        await bus.emit("x", {"run_id": "OTHER"})
    finally:
        run_id.reset(token)
    assert seen == [("x", {"run_id": "OTHER"})]


async def test_chain_and_swarm_child_tasks_inherit_run_id(bus: EventBus) -> None:
    """Chain steps and swarm workers run in tasks created inside the turn;
    asyncio copies the context at task creation, so their events carry the id."""
    seen = _recorder(bus)

    async def chain_step(n: int) -> None:
        await asyncio.sleep(0)
        await bus.emit("chain.step_started", {"step": n})

    async def swarm_worker(n: int) -> None:
        await bus.emit("swarm.worker_completed", {"worker": n})

    async def turn() -> None:
        run_id.set("RUN-CHILD")
        await asyncio.create_task(chain_step(1))
        await asyncio.gather(swarm_worker(1), swarm_worker(2))

    await asyncio.create_task(turn())  # its own context, like one turn
    await bus.emit("after.turn", {})

    tagged = {(name, p.get("run_id")) for name, p in seen}
    assert tagged == {
        ("chain.step_started", "RUN-CHILD"),
        ("swarm.worker_completed", "RUN-CHILD"),
        ("after.turn", None),
    }
    assert "run_id" not in seen[-1][1]


async def test_ndjson_stream_includes_run_id_inside_and_null_outside(bus: EventBus) -> None:
    out = io.StringIO()
    bus.on("*", StreamingHandler(stream=out, format="json", include_timestamp=False))
    token = run_id.set("RUN-S")
    try:
        await bus.emit("chain.step_started", {"step": 1})
    finally:
        run_id.reset(token)
    await bus.emit("session.saved", {"session_id": "s1"})

    lines = [json.loads(line) for line in out.getvalue().splitlines()]
    assert lines == [
        {"event": "chain.step_started", "run_id": "RUN-S", "step": 1},
        {"event": "session.saved", "run_id": None, "session_id": "s1"},
    ]


async def test_bridged_cli_event_carries_run_id(bus: EventBus) -> None:
    """MAE-112's claude-cli bridge publishes through the same emit path."""
    out = io.StringIO()
    bus.on("*", StreamingHandler(stream=out, format="json", include_timestamp=False))
    forward = bus_event_forwarder(bus)
    token = run_id.set("RUN-CLI")
    try:
        await forward(ParsedEvent("tool.call", {"tool_name": "Read", "input_summary": "x"}))
    finally:
        run_id.reset(token)
    (record,) = [json.loads(line) for line in out.getvalue().splitlines()]
    assert record == {
        "event": "tool.call",
        "run_id": "RUN-CLI",
        "tool_name": "Read",
        "input_summary": "x",
        "source": CLI_STREAM_SOURCE,
    }


def test_ndjson_line_format() -> None:
    assert ndjson_line("x", {"a": 1}, include_timestamp=False) == (
        '{"event": "x", "run_id": null, "a": 1}\n'
    )
    assert "ts" in json.loads(ndjson_line("x", {}))
