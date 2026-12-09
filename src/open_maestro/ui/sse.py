"""Live event feed for the console: ``GET /api/events`` (MAE-125, design §7.7).

One :class:`EventFeed` per console process subscribes to every bus event
(``bus.on("*")``; ``run_id`` tagging is already done by ``events.context``),
turns each into a redacted frame and keeps the newest 2,000 in a ring buffer.

A frame is ``{seq, run_id, ts, event, ...payload}``: ``seq`` is a per-process
counter starting at 1, ``run_id`` is null outside a turn (a run-tagged frame
also carries ``run_seq``, the event's 1-based position in that run, equal to
its ``seq`` in ``GET /api/runs/{id}/events``), and the payload goes
through ``events.redact.redact_payload`` (the redactor the run-record sidecar
uses). Tool inputs never travel raw: a payload carrying ``tool_input`` gets an
``input_summary`` (``stream_parse.summarize_tool_input``) instead, and every
``input_summary`` is cut to 100 characters.

SSE framing (``sse-starlette``, DN-6): ``id:`` = ``seq``, ``event:`` = the event
name, ``data:`` = the frame as JSON, and a ``: hb`` comment every 15 seconds.
A client that sends ``since`` (or the ``Last-Event-ID`` header, which wins) gets
the buffered frames after that seq first, then live frames, with no gap and no
duplicate. When ``since`` is older than the buffer (or newer than any seq this
process issued: a console restart), a ``reset`` event (``{"oldest": <oldest
buffered seq>}``) comes first so the client knows it missed some.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections import deque
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

from open_maestro.events.bus import EventBus
from open_maestro.events.context import RUN_ID_KEY
from open_maestro.events.redact import redact_payload, redact_text
from open_maestro.runtime.stream_parse import summarize_tool_input

logger = logging.getLogger(__name__)

BUFFER_SIZE = 2000
HEARTBEAT_SECONDS = 15
INPUT_SUMMARY_CHARS = 100
#: Characters of a tool input summarised before redaction and the final cut.
_SUMMARY_SOURCE_CHARS = 4096
#: Frames a slow client may fall behind by before it is disconnected (it
#: reconnects with ``Last-Event-ID`` and replays from the buffer).
CLIENT_QUEUE_SIZE = 1000
RESET_EVENT = "reset"
_FRAME_KEYS = frozenset({"seq", "run_id", "run_seq", "ts", "event"})

Frame = dict[str, Any]


def _summarise_tools(payload: dict[str, Any]) -> dict[str, Any]:
    """Why: tool inputs can be whole files or carry credentials; the live log
    only needs a hint (design §7.7, build plan §4.3 #3).
    What: replaces ``tool_input`` with ``input_summary`` (unless one exists),
    redacts the summary, then cuts it to 100 characters (cutting first could
    leave a secret prefix too short to recognise).
    Test: {"tool_input": {"file_path": "a.py"}} -> {"input_summary": "file_path=a.py"}.
    """
    if "tool_input" not in payload and "input_summary" not in payload:
        return payload
    out = dict(payload)
    raw = out.pop("tool_input", None)
    summary = out.get("input_summary")
    if summary is None and raw is not None:
        summary = summarize_tool_input(raw, limit=_SUMMARY_SOURCE_CHARS)
    if summary is not None:
        out["input_summary"] = redact_text(str(summary))[:INPUT_SUMMARY_CHARS]
    return out


def build_frame(seq: int, event: str, payload: dict[str, Any]) -> Frame:
    """Why: the SSE feed, its replay and the tests must agree on one frame shape.
    What: ``{seq, run_id, ts, event, ...payload}``, payload redacted and
    tool-summarised; payload keys never override the four frame keys.
    Test: build_frame(1, "x", {"api_key": "k"})["api_key"] == "[REDACTED]".
    """
    body = redact_payload(_summarise_tools(payload))
    frame: Frame = {
        "seq": seq,
        "run_id": body.get(RUN_ID_KEY) if isinstance(body, dict) else None,
        "ts": datetime.now(UTC).isoformat(),
        "event": event,
    }
    if isinstance(body, dict):
        frame.update({k: v for k, v in body.items() if k not in _FRAME_KEYS})
    return frame


class EventFeed:
    """Why: every browser tab needs the same ordered, replayable view of the bus.
    What: a sync ``*`` subscriber that frames events (run-tagged frames also get
    ``run_seq``, the event's seq in that run's persisted log) into a 2,000-frame ring
    buffer and fans them out to per-client queues; ``subscribe(since)`` yields
    the replay then live frames; ``close()`` unsubscribes and ends every stream.
    Test: tests/test_ui_sse.py (ordering, replay, reset, redaction, heartbeat).
    """

    def __init__(self, bus: EventBus, *, buffer_size: int = BUFFER_SIZE) -> None:
        self.bus = bus
        self._buffer: deque[Frame] = deque(maxlen=buffer_size)
        self._clients: set[asyncio.Queue[Frame | None]] = set()
        self._seq = 0
        # Per-run frame counters: ``run_seq`` matches the 1..N ``seq`` of the
        # run's persisted log (``GET /api/runs/{id}/events``), which records
        # the same run-tagged events in the same bus order. One int per run.
        self._run_seqs: dict[str, int] = {}
        self._closed = False
        bus.on("*", self._on_event)

    @property
    def last_seq(self) -> int:
        """What: the seq of the newest frame (0 before any event). Test: 0 at start."""
        return self._seq

    def _on_event(self, event: str, payload: dict[str, Any]) -> None:
        """Why: called synchronously by ``EventBus.emit``, so framing and fan-out
        cannot interleave with a replay snapshot. What: frames, buffers, enqueues;
        a client whose queue is full is dropped (it will reconnect and replay).
        Test: two emits -> seq 1 and 2 in the buffer."""
        if self._closed:
            return
        try:
            frame = build_frame(self._seq + 1, event, payload)
        except Exception as exc:  # never break an emitter
            logger.warning("Could not frame event %s for SSE: %s", event, exc)
            return
        self._seq = frame["seq"]
        run_id = frame.get("run_id")
        if isinstance(run_id, str) and run_id:
            frame["run_seq"] = self._run_seqs[run_id] = self._run_seqs.get(run_id, 0) + 1
        self._buffer.append(frame)
        for queue in list(self._clients):
            try:
                queue.put_nowait(frame)
            except asyncio.QueueFull:
                logger.warning("SSE client fell %d frames behind; disconnecting", queue.maxsize)
                self._clients.discard(queue)
                self._drop(queue)

    @staticmethod
    def _drop(queue: asyncio.Queue[Frame | None]) -> None:
        """Why: a dropped client resumes from the last seq it received, so it
        must not have skipped any (the frames stay in the ring buffer).
        What: discards everything still queued, then ends the stream.
        Test: test_slow_client_is_dropped_without_a_gap."""
        while not queue.empty():
            queue.get_nowait()
        queue.put_nowait(None)

    def replay(self, since: int) -> list[Frame]:
        """Why/What: buffered frames with ``seq > since``, preceded by a ``reset``
        frame when ``since`` is older than the buffer can cover, or newer than
        any seq this process issued (a client of a previous console process:
        it then gets the whole buffer).
        Test: buffer seq 3..5, replay(1) -> [reset{oldest:3}, 3, 4, 5]."""
        oldest = self._buffer[0]["seq"] if self._buffer else self._seq + 1
        if since > self._seq:
            since = 0
        elif since >= oldest - 1:
            return [f for f in self._buffer if f["seq"] > since]
        # The reset's own seq (its SSE id) is oldest - 1, so a client that
        # reconnects right after it still gets frame ``oldest``.
        reset: Frame = {"seq": oldest - 1, "run_id": None, "event": RESET_EVENT}
        reset.update(ts=datetime.now(UTC).isoformat(), oldest=oldest)
        return [reset, *(f for f in self._buffer if f["seq"] > since)]

    async def subscribe(self, since: int | None = None) -> AsyncIterator[Frame]:
        """Why: one generator per SSE connection, replay first, then live.
        What: registers a queue before taking the replay snapshot (no await in
        between, so nothing is missed), yields replay frames, then live frames
        whose seq is newer than the last one sent; ends on ``close()``.
        Test: subscribe(since=2) after 4 emits yields seq 3, 4, then live 5.
        """
        queue: asyncio.Queue[Frame | None] = asyncio.Queue(maxsize=CLIENT_QUEUE_SIZE)
        if self._closed:
            return
        self._clients.add(queue)
        last = self._seq if since is None else min(since, self._seq)
        backlog = [] if since is None else self.replay(since)
        try:
            for frame in backlog:
                if frame["event"] != RESET_EVENT:
                    last = frame["seq"]
                yield frame
            while True:
                frame = await queue.get()
                if frame is None:
                    return
                if frame["seq"] <= last:
                    continue
                last = frame["seq"]
                yield frame
        finally:
            self._clients.discard(queue)

    def close(self) -> None:
        """Why: server shutdown and test teardown must leave the singleton bus clean.
        What: unsubscribes from the bus and ends every open stream; idempotent.
        Test: after close(), bus emits no longer reach the buffer."""
        if self._closed:
            return
        self._closed = True
        self.bus.off("*", self._on_event)
        for queue in list(self._clients):
            self._drop(queue)
        self._clients.clear()


def parse_since(since: str | None, last_event_id: str | None) -> int | None:
    """Why: ``Last-Event-ID`` (browser reconnect) wins over ``?since=`` (first load).
    What: the first of the two that is a non-negative integer of at most 18
    digits, else None.
    Test: parse_since("3", "7") == 7; parse_since("x", None) is None.
    """
    for raw in (last_event_id, since):
        value = (raw or "").strip()
        # isascii: "²".isdigit(); the length cap: int() refuses > 4300 digits (a 500).
        if value.isascii() and value.isdigit() and len(value) <= 18:
            return int(value)
    return None


def to_sse(frame: Frame) -> dict[str, str]:
    """Why/What: one frame as the ``sse-starlette`` dict (``id``/``event``/``data``).
    Test: to_sse({"seq": 4, "event": "x"})["id"] == "4"."""
    return {
        "id": str(frame["seq"]),
        "event": str(frame["event"]),
        "data": json.dumps(frame, default=str, separators=(",", ":")),
    }


def event_stream_response(feed: EventFeed, since: int | None) -> Any:
    """Why: the route stays a one-liner; framing details live here.
    What: an ``EventSourceResponse`` over ``feed.subscribe(since)`` with a
    ``: hb`` comment every 15 s and no proxy buffering. On server shutdown
    sse_starlette 2.x stops the stream without the final empty body, so uvicorn
    logs "ASGI callable returned without completing response"; the subclass
    sends it (h1 QA F-1).
    Test: tests/test_ui_sse.py real-socket test reads ``id:``/``event:``/``data:``;
    tests/test_ui_idle_exit.py idle exit with an open stream logs no ERROR.
    """
    from sse_starlette.sse import EventSourceResponse, ServerSentEvent

    class _EndingEventSourceResponse(EventSourceResponse):
        async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
            started = ended = False

            async def tracking_send(message: Any) -> None:
                nonlocal started, ended
                started = started or message["type"] == "http.response.start"
                ended = ended or (
                    message["type"] == "http.response.body" and not message.get("more_body")
                )
                await send(message)

            await super().__call__(scope, receive, tracking_send)
            if started and not ended:  # a no-op once the client has gone
                await send({"type": "http.response.body", "body": b"", "more_body": False})

    async def frames() -> AsyncIterator[dict[str, str]]:
        async for frame in feed.subscribe(since):
            yield to_sse(frame)

    return _EndingEventSourceResponse(
        frames(),
        ping=HEARTBEAT_SECONDS,
        ping_message_factory=lambda: ServerSentEvent(comment="hb"),
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )
