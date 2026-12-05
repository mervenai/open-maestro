"""Presentable real-time streaming for CLI runtime subprocess output.

Why: Subprocess CLI output piped through ``asyncio.subprocess.PIPE`` is plain
 text, often raw JSON, and can look like an unreadable blob. This module
turns it into styled terminal output with colored prefixes, lightweight
parsing of known formats (Kimi stream-json), and Markdown/code rendering where
appropriate.
What: ``StreamPrinter`` reads lines from a subprocess stream and prints them
via Rich with consistent formatting. Line *parsing* lives in ``stream_parse``;
the printer renders the resulting ``ParsedEvent``s and returns them, so
``pump_stream(..., on_event=...)`` can forward them to the EventBus.
``quiet=True`` keeps parsing and buffering but renders nothing.
Test: ``StreamPrinter`` can be exercised by feeding it sample lines;
``tests/test_stream_printer.py`` snapshots fixture output byte-for-byte.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from rich.console import Console
from rich.markdown import Markdown
from rich.text import Text

from open_maestro.events.bus import CLI_STREAM_SOURCE, EVENT_SOURCE_KEY, EventBus
from open_maestro.runtime.stream_parse import (
    META,
    RAW,
    RESULT,
    RUNTIME_TEXT,
    SYSTEM_INIT,
    TOOL_CALL,
    TOOL_RESULT,
    UNKNOWN,
    ParsedEvent,
    parse_claude_stream_line,
    parse_kimi_stream_line,
)

logger = logging.getLogger(__name__)

EventCallback = Callable[[ParsedEvent], Awaitable[None] | None]


class StreamPrinter:
    """Print subprocess output lines in a presentable way."""

    def __init__(
        self,
        label: str,
        color: str = "cyan",
        *,
        use_stderr: bool = False,
        quiet: bool = False,
    ) -> None:
        self.label = label
        self.color = color
        self.use_stderr = use_stderr
        self.quiet = quiet
        self._console = Console(
            stderr=use_stderr,
            soft_wrap=True,
            force_terminal=True,
        )
        self._buffer: list[str] = []
        # tool_use_id -> tool name, so claude tool.result events name their tool.
        self._tool_names: dict[str, str] = {}
        # message id -> usage, so runtime.usage carries this call's totals (MAE-195).
        self._usage: dict[str, dict[str, int]] = {}
        # One printer per runtime call: tags its runtime.usage and the call's end
        # (claude_cli puts it in AgentResult.metadata) for the usage meter.
        self.call_id = uuid.uuid4().hex

    def _emit(self, line: str, *, style: str | None = None) -> None:
        """Print a single line with a colored label prefix."""
        if self.quiet:
            return
        prefix = Text(f"[{self.label}] ", style=f"bold {self.color}")
        if style:
            prefix.append(line.rstrip("\n"), style=style)
        else:
            prefix.append(line.rstrip("\n"))
        self._console.print(prefix)

    def _parse(self, line: str) -> list[ParsedEvent] | None:
        """Parse *line* for stream-json labels; ``None`` for other labels."""
        label = self.label.lower()
        if label == "kimi":
            return parse_kimi_stream_line(line)
        if label == "claude":
            return parse_claude_stream_line(line, self._tool_names, self._usage, self.call_id)
        return None

    def _render_event(self, event: ParsedEvent, line: str) -> None:
        """Render one parsed stream-json event (claude and kimi shapes)."""
        payload = event.payload
        if event.type == RUNTIME_TEXT:
            self._emit(event.display or payload["delta"], style="default")
        elif event.type == TOOL_CALL:
            detail = payload["input_summary"] if event.display is None else event.display
            self._emit(f"→ {payload['tool_name']}: {detail}", style="dim")
        elif event.type == TOOL_RESULT:
            # Permission denials and failed tools surface here; they are
            # the difference between "still working" and "blocked".
            if payload["is_error"]:
                self._emit(f"← tool_result ERROR: {payload['summary']}", style="bold red")
        elif event.type == SYSTEM_INIT:
            self._emit(f"session {payload['session_id']} model {payload['model']}", style="dim")
        elif event.type == RESULT:
            cost = payload["total_cost_usd"]
            cost_s = f"${cost:.2f}" if isinstance(cost, (int, float)) else "?"
            self._emit(f"done: {payload['num_turns']} turn(s), {cost_s}", style="dim")
        elif event.type == META:
            if payload["type"] == "session.resume_hint":
                self._emit(f"session hint: {payload['command']}", style="dim")
            else:
                self._emit(f"meta: {payload['type']}", style="dim")
        elif event.type == UNKNOWN:
            # Unknown JSON shape: print compactly rather than as a blob.
            self._emit(json.dumps(payload["event"], ensure_ascii=False), style="dim")
        elif event.type == RAW:
            self._render_plain(line)
        # runtime.permission_denied is not rendered: the denied call was
        # already shown as a "tool_result ERROR" line. runtime.usage is for
        # the bus only: the REPL shows usage once, from the result.

    def _try_render_markdown(self, line: str) -> bool:
        """If a line looks like Markdown, render it."""
        stripped = line.strip()
        markdown_indicators = ("# ", "## ", "- ", "* ", "```", "| ", "**", "`")
        if not any(stripped.startswith(ind) for ind in markdown_indicators):
            return False
        if self.quiet:
            return True
        try:
            md = Markdown(stripped)
            prefix = Text(f"[{self.label}] ", style=f"bold {self.color}")
            self._console.print(prefix, md)
            return True
        except Exception:
            return False

    def _render_plain(self, line: str) -> None:
        """Render a non-stream-json line: Markdown if it looks like it, else plain."""
        if self._try_render_markdown(line):
            return
        self._emit(line.rstrip("\n"), style="default")

    def write(self, line: str) -> list[ParsedEvent]:
        """Process and print one line of subprocess output.

        Why: one call per line both renders the line and reports what it meant.
        What: buffers the raw line, renders it, and returns the parsed events
        (``[]`` for labels without a stream-json parser).
        Test: ``create_printer("claude", quiet=True).write(tool_use_line)``
        returns one ``tool.call`` event and prints nothing.
        """
        self._buffer.append(line)

        # Kimi and Claude use stream-json; decode it for readability.
        events = self._parse(line)
        if events is None:
            self._render_plain(line)
            return []
        for event in events:
            self._render_event(event, line)
        return events

    def get_buffer(self) -> str:
        """Return everything that has been written."""
        return "".join(self._buffer)

    def flush(self) -> None:
        """No-op for compatibility with file-like objects."""


def create_printer(label: str, *, use_stderr: bool = False, quiet: bool = False) -> StreamPrinter:
    """Return a configured StreamPrinter for a runtime label.

    ``quiet=True`` disables terminal rendering while still parsing, buffering
    and returning events: the hook for a UI surface. Not wired to a CLI flag.
    """
    color = "cyan"
    if label.lower() == "claude":
        color = "magenta"
    elif label.lower() == "kimi":
        color = "green"
    return StreamPrinter(label=label, color=color, use_stderr=use_stderr, quiet=quiet)


def bus_event_forwarder(bus: EventBus | None = None) -> EventCallback:
    """Build an ``on_event`` callback that publishes stream events on the bus.

    Why: claude-cli and kimi-cli tool activity must reach the EventBus the same
    way the SDK runtimes publish theirs (``await bus.emit(name, payload)``).
    What: returns an async callback emitting ``event.type``/``event.payload``
    for ``ParsedEvent.is_bus_event`` events, each payload tagged
    ``source="cli-stream"`` so consumers can tell bridged events from SDK ones;
    printer-only events are dropped.
    Test: subscribe ``bus.on("*", h)``, await the callback with a ``tool.call``
    and a ``raw`` event, and assert ``h`` saw only ``tool.call``, tagged.
    """
    target = bus or EventBus()

    async def forward(event: ParsedEvent) -> None:
        if event.is_bus_event:
            await target.emit(event.type, {**event.payload, EVENT_SOURCE_KEY: CLI_STREAM_SOURCE})

    return forward


async def pump_stream(
    stream: asyncio.StreamReader | None,
    printer: Any,
    on_event: EventCallback | None = None,
) -> None:
    """Relay a subprocess stream to a printer, line by line.

    Reads fixed-size chunks and splits on newlines ourselves instead of using
    ``StreamReader.readline()``, which enforces asyncio's 64 KiB per-line
    limit and raises ``LimitOverrunError`` ("Separator is found, but chunk is
    longer than limit") when the subprocess emits a longer single line. The
    CLI runtimes do exactly that: stream-json tool calls can carry a whole
    file's content as one line.

    ``on_event`` (sync or async) receives each ``ParsedEvent`` returned by
    ``printer.write``, in stream order; it is awaited before the next line is
    processed, so bus subscribers observe events in order.
    """
    if stream is None:
        return

    async def _safe_write(text: str) -> None:
        # Presentation must never kill a turn: a printer bug on one weird
        # line should be logged, not propagated into the turn's task tree.
        try:
            events = printer.write(text)
        except Exception:
            logger.exception("stream printer failed on a line; continuing")
            return
        if on_event is None or not events:
            return
        for event in events:
            try:
                result = on_event(event)
                if inspect.isawaitable(result):
                    await result
            except Exception:
                logger.exception("stream on_event callback failed; continuing")

    pending = b""
    while True:
        chunk = await stream.read(65536)
        if not chunk:
            break
        pending += chunk
        *lines, pending = pending.split(b"\n")
        for line in lines:
            await _safe_write(line.decode(errors="replace") + "\n")
    if pending:
        await _safe_write(pending.decode(errors="replace"))
