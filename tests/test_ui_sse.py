"""SSE event feed (MAE-125, design §7.7): framing, replay, redaction, heartbeat,
and one real-socket end-to-end run over ``GET /api/events``."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("sse_starlette")

import httpx  # noqa: E402
from ui_console_support import (  # noqa: E402
    CRITIC_GATE,
    DESIGN_LAUNCH,
    RULINGS_TURN,
    SECRET,
    TOKEN,
    console_context,
    design_turn,
    frame_data,
    free_port_socket,
    init_project,
    parse_sse,
    wait_for,
    write_script,
)

from open_maestro.events.bus import EventBus  # noqa: E402
from open_maestro.events.context import run_id as run_id_var  # noqa: E402
from open_maestro.ui import sse  # noqa: E402
from open_maestro.ui.app import close_console, create_app  # noqa: E402
from open_maestro.ui.auth import cookie_name  # noqa: E402
from open_maestro.ui.sse import EventFeed, build_frame, parse_since  # noqa: E402

#: Keys every SSE frame carries next to the payload (``run_seq`` on run frames).
FRAME_KEYS = {"seq", "run_id", "ts", "event", "run_seq"}


@pytest.fixture
def feed() -> AsyncIterator[EventFeed]:
    """Why/What: a feed on the singleton bus, closed after the test."""
    f = EventFeed(EventBus(), buffer_size=5)
    yield f
    f.close()


async def _take(gen: AsyncIterator[dict[str, Any]], n: int) -> list[dict[str, Any]]:
    out = []
    for _ in range(n):
        out.append(await asyncio.wait_for(anext(gen), 2))
    return out


async def test_frames_are_ordered_tagged_and_flat(feed: EventFeed) -> None:
    """What: seq 1..n, run_id from the turn context, payload keys flattened
    next to seq/run_id/ts/event. Test: this test."""
    bus = EventBus()
    token = run_id_var.set("01RUN")
    try:
        await bus.emit("tool.call", {"tool_name": "Read", "tool_input": {"file_path": "a.py"}})
    finally:
        run_id_var.reset(token)
    await bus.emit("notice", {"level": "info", "message": "hi"})
    first, second = feed.replay(0)
    assert first["seq"] == 1 and first["run_id"] == "01RUN" and first["event"] == "tool.call"
    assert first["input_summary"] == "file_path=a.py" and "tool_input" not in first
    assert second["seq"] == 2 and second["run_id"] is None and second["message"] == "hi"
    assert set(first) >= {"seq", "run_id", "ts", "event"}


async def test_critic_gate_frame_keeps_the_payload(feed: EventFeed) -> None:
    """Why: the live log and the Gates screen read findings straight off the
    frame (e2 B1.2, DN-e2-5). What: an orchestrator-built gate payload is
    flattened unchanged next to the frame keys and fits the contract model."""
    from open_maestro.orchestrator.critic import gate_event
    from open_maestro.ui.contract import CriticGateEvent

    payload = gate_event(
        verdict="APPROVE",
        scope="chain",
        step=1,
        total=3,
        step_agent="engineer",
        files=["src/app.py"],
        review_text="## Findings\n| Severity | File | Line | Issue |\n|---|---|---|---|\n"
        "| HIGH | src/app.py | 9 | unchecked input |",
    )
    token = run_id_var.set("01GATE")
    try:
        await EventBus().emit("chain.critic_gate", payload)
    finally:
        run_id_var.reset(token)
    (frame,) = feed.replay(0)
    body = {k: v for k, v in frame.items() if k not in FRAME_KEYS}
    assert body == payload
    assert body["verdict"] == "PASS"
    assert body["findings"] == [{"loc": "src/app.py:9", "text": "HIGH — unchecked input"}]
    CriticGateEvent.model_validate(body)


def test_secrets_redacted_and_summary_capped() -> None:
    """Why: R-3: no credential reaches the browser; summaries <= 100 chars.
    What: secret-named keys, sk- tokens and env assignments are redacted.
    Test: this test."""
    frame = build_frame(
        7,
        "tool.call",
        {
            "tool_name": "Bash",
            "tool_input": {"command": f"OPENAI_API_KEY={SECRET} " + "x" * 300},
            "api_key": "plain",
            "note": f"Bearer {SECRET}",
        },
    )
    text = str(frame)
    assert SECRET not in text and "plain" not in text
    assert len(frame["input_summary"]) <= 100
    assert frame["api_key"] == "[REDACTED]"


async def test_subscribe_replays_then_goes_live_without_gap(feed: EventFeed) -> None:
    """What: since=2 after 3 emits yields seq 3 (replay) then 4 (live); no dupes.
    Test: this test."""
    bus = EventBus()
    for n in range(3):
        await bus.emit("e", {"n": n})
    gen = feed.subscribe(since=2)
    first = await asyncio.wait_for(anext(gen), 2)
    await bus.emit("e", {"n": 3})
    second = await asyncio.wait_for(anext(gen), 2)
    assert [first["seq"], second["seq"]] == [3, 4]
    await gen.aclose()


async def test_since_older_than_buffer_sends_reset(feed: EventFeed) -> None:
    """What: a 5-frame buffer after 8 emits; since=1 -> reset{oldest: 4} then
    4..8. The reset's own seq (its SSE id) is oldest - 1, so a reconnect right
    after it does not skip frame 4. Test: this test."""
    bus = EventBus()
    for n in range(8):
        await bus.emit("e", {"n": n})
    frames = feed.replay(1)
    assert frames[0]["event"] == "reset" and frames[0]["oldest"] == 4
    assert frames[0]["seq"] == 3
    assert [f["seq"] for f in frames[1:]] == [4, 5, 6, 7, 8]
    assert feed.replay(8) == []


def test_last_event_id_wins_over_since() -> None:
    """What: header beats query; junk ignored. Test: this test."""
    assert parse_since("3", "7") == 7
    assert parse_since("3", None) == 3
    assert parse_since("x", "y") is None


async def test_close_ends_streams_and_unsubscribes() -> None:
    """Why: shutdown and teardown must leave the singleton bus clean.
    What: after close() the generator ends and emits are not buffered.
    Test: this test."""
    feed = EventFeed(EventBus())
    gen = feed.subscribe()
    pending = asyncio.ensure_future(anext(gen))
    await asyncio.sleep(0)
    feed.close()
    with pytest.raises(StopAsyncIteration):
        await asyncio.wait_for(pending, 2)
    await EventBus().emit("late", {})
    assert feed.last_seq == 0


@contextlib.asynccontextmanager
async def _serve(project: Path) -> AsyncIterator[tuple[str, Any]]:
    """Why: httpx's ASGITransport buffers whole responses, so SSE needs a socket.
    What: the console app under uvicorn on a free loopback port (no signal
    handlers), yielding (base url, app). Test: used below."""
    import uvicorn
    from sse_starlette.sse import AppStatus

    AppStatus.should_exit = False  # a previous server's shutdown flips this global
    sock = free_port_socket()
    port = sock.getsockname()[1]
    app = create_app(project, token=TOKEN, port=port, console=console_context(project))

    class _Server(uvicorn.Server):
        @contextlib.contextmanager
        def capture_signals(self):  # type: ignore[override]
            yield

    server = _Server(uvicorn.Config(app, log_level="warning", lifespan="on"))
    task = asyncio.create_task(server.serve(sockets=[sock]))
    await wait_for(lambda: server.started)
    try:
        yield f"http://127.0.0.1:{port}", app
    finally:
        server.should_exit = True
        await asyncio.wait_for(task, 10)
        await close_console(app)
        sock.close()
        AppStatus.should_exit = False


async def test_end_to_end_run_over_sse(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Why: the console's main promise: launch, then watch the run live (X-2).
    What: real socket; cookie auth; run.started, tool.call and run.completed
    arrive in order with the run id, ids are seqs, secrets are redacted, and a
    reconnect with Last-Event-ID replays only what followed.
    Test: this test."""
    init_project(tmp_path)
    monkeypatch.setenv(
        "OPEN_MAESTRO_SCRIPT",
        str(write_script(tmp_path, [design_turn(critic_gate=True), RULINGS_TURN])),
    )
    monkeypatch.setenv("OPEN_MAESTRO_SCRIPT_FAST", "1")
    async with _serve(tmp_path) as (base, app), httpx.AsyncClient(base_url=base) as client:
        assert (await client.get("/api/events")).status_code == 401  # cookie required
        assert (await client.post("/api/auth", json={"token": TOKEN})).status_code == 204
        assert client.cookies.get(cookie_name(int(base.rsplit(":", 1)[1])))
        raw = ""
        run_id = None
        async with client.stream("GET", "/api/events", params={"since": 0}) as stream:
            assert stream.headers["content-type"].startswith("text/event-stream")
            run_id = (await client.post("/api/runs", json=DESIGN_LAUNCH)).json()["run_id"]
            async for chunk in stream.aiter_text():
                raw += chunk
                if "event: run.completed" in raw:
                    break
        frames = parse_sse(raw)
        mine = [f for f in frames if frame_data(f).get("run_id") == run_id]
        names = [f["event"] for f in mine]
        assert names[0] == "run.started" and names[-1] == "run.completed"
        assert names.index("tool.call") < names.index("run.completed")
        assert all(f["id"] == str(frame_data(f)["seq"]) for f in mine)
        assert SECRET not in raw
        # e2 B1.2: the gate frame carries the DN-e2-5 payload, findings intact.
        gate = frame_data(next(f for f in mine if f["event"] == "chain.critic_gate"))
        assert {k: v for k, v in gate.items() if k not in FRAME_KEYS} == CRITIC_GATE
        assert names.index("chain.critic_gate") < names.index("run.completed")
        assert frame_data(mine[-1])["critic_gate_count"] == 1
        last_tool = next(f for f in mine if f["event"] == "tool.call")

        await app.state.runs.wait_idle(timeout=10)
        replay = ""
        headers = {"Last-Event-ID": last_tool["id"]}
        async with client.stream("GET", "/api/events", headers=headers) as stream:
            async for chunk in stream.aiter_text():
                replay += chunk
                if "event: run.completed" in replay:
                    break
        seqs = [int(f["id"]) for f in parse_sse(replay)]
        assert seqs and min(seqs) == int(last_tool["id"]) + 1


def test_heartbeat_is_a_15s_comment() -> None:
    """What: the response pings every 15 s with a ``: hb`` comment. Test: this test."""
    feed = EventFeed(EventBus())
    try:
        response = sse.event_stream_response(feed, None)
        assert response.ping_interval == sse.HEARTBEAT_SECONDS == 15
        assert response.ping_message_factory().encode().startswith(b": hb")
    finally:
        feed.close()


async def test_slow_client_is_dropped_without_a_gap(monkeypatch: pytest.MonkeyPatch) -> None:
    """Why: a dropped client resumes from the last seq it received, so it must
    never have skipped one (code review finding 1).
    What: a 3-frame client queue overflows; what the client received is a
    contiguous prefix, and the stream then ends.
    Test: this test."""
    monkeypatch.setattr(sse, "CLIENT_QUEUE_SIZE", 3)
    bus = EventBus()
    f = EventFeed(bus)
    try:
        gen = f.subscribe()
        first = asyncio.create_task(anext(gen))
        await asyncio.sleep(0)
        for n in range(1, 7):
            await bus.emit("tick", {"n": n})
        received: list[int] = []
        with contextlib.suppress(StopAsyncIteration):
            received.append((await first)["seq"])
            while True:
                received.append((await asyncio.wait_for(anext(gen), 2))["seq"])
        assert received == list(range(1, len(received) + 1))
        assert received[-1:] != [6]  # the overflowing client was dropped
    finally:
        f.close()


async def test_client_from_a_previous_process_gets_reset_then_everything() -> None:
    """Why: seq restarts with each console; a reconnect carrying an old, higher
    Last-Event-ID must not silently see nothing (code review finding 2).
    What: since > last seq -> a reset frame, then every buffered and live frame.
    Test: this test."""
    bus = EventBus()
    f = EventFeed(bus)
    try:
        for n in range(3):
            await bus.emit("tick", {"n": n})
        gen = f.subscribe(since=500)
        frames = await _take(gen, 4)
        assert [fr["event"] for fr in frames] == ["reset", "tick", "tick", "tick"]
        assert frames[0]["oldest"] == 1 and frames[0]["seq"] == 0
        assert [fr["seq"] for fr in frames[1:]] == [1, 2, 3]
        await bus.emit("tick", {"n": 3})
        assert (await _take(gen, 1))[0]["seq"] == 4
    finally:
        f.close()


def test_summary_is_redacted_before_it_is_cut() -> None:
    """Why: cutting first can leave a secret prefix too short for the redactor
    to recognise (code review finding 3).
    What: a key straddling character 100 of the summary leaves no ``sk-`` part.
    Test: this test."""
    command = "x" * 80 + " OPENAI=" + SECRET + " more"
    frame = build_frame(1, "tool.call", {"tool_name": "Bash", "tool_input": {"command": command}})
    assert "sk-" not in frame["input_summary"]
    assert len(frame["input_summary"]) <= 100
    given = build_frame(2, "tool.call", {"input_summary": "y" * 90 + " " + SECRET})
    assert "sk-" not in given["input_summary"]


def test_since_rejects_non_ascii_digits() -> None:
    """Why/What: ``?since=²`` is ignored, not a 500 (code review finding 4).
    Test: this test."""
    assert parse_since("²", None) is None
    assert parse_since(None, "٣") is None
