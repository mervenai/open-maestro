"""Tests for the presentable subprocess StreamPrinter.

Why: The StreamPrinter is responsible for turning raw CLI output into styled
terminal output. These tests prove it buffers input and formats lines.
What: Tests ``StreamPrinter.write``, ``create_printer``, and ``pump_stream``.
Test: ``uv run pytest tests/test_stream_printer.py``
"""

from __future__ import annotations

import asyncio
import io
from pathlib import Path

import pytest
from rich.console import Console

from open_maestro.runtime.stream_printer import StreamPrinter, create_printer, pump_stream


def test_create_printer_sets_color_by_label() -> None:
    """create_printer chooses known colors for kimi/claude."""
    kimi = create_printer("kimi")
    assert kimi.color == "green"
    claude = create_printer("claude")
    assert claude.color == "magenta"
    other = create_printer("openai")
    assert other.color == "cyan"


def test_stream_printer_buffers_all_input() -> None:
    """Everything written is available via get_buffer."""
    printer = StreamPrinter("test")
    printer.write("line one\n")
    printer.write("line two\n")
    assert printer.get_buffer() == "line one\nline two\n"


def test_stream_printer_decodes_kimi_assistant_content(capsys) -> None:
    """Kimi stream-json assistant lines are printed as content, not raw JSON."""
    printer = StreamPrinter("kimi")
    printer.write('{ "role": "assistant", "content": "hello" }\n')
    captured = capsys.readouterr()
    assert "hello" in captured.out
    assert '{"role": "assistant"' not in captured.out


def test_stream_printer_decodes_kimi_tool_line(capsys) -> None:
    """Kimi stream-json tool lines show tool name and input."""
    printer = StreamPrinter("kimi")
    printer.write('{ "role": "tool", "name": "Bash", "input": {"command": "ls"} }\n')
    captured = capsys.readouterr()
    assert "Bash" in captured.out
    assert "ls" in captured.out


def test_stream_printer_raw_json_for_unknown_shape(capsys) -> None:
    """Unknown JSON shapes are printed compactly."""
    printer = StreamPrinter("kimi")
    printer.write('{ "role": "unknown", "foo": "bar" }\n')
    captured = capsys.readouterr()
    assert "unknown" in captured.out


@pytest.mark.parametrize("line", ["0", "42", "[1, 2, 3]", '"hello"'])
def test_stream_printer_non_object_json_line_does_not_crash(capsys, line) -> None:
    """Bare JSON scalars/arrays from kimi-cli fall back to raw printing.

    kimi-cli occasionally emits lines that parse as JSON but aren't message
    objects; the printer must not crash on msg.get() for those.
    """
    printer = StreamPrinter("kimi")
    printer.write(line + "\n")
    captured = capsys.readouterr()
    assert "[kimi]" in captured.out
    assert line in captured.out


def test_stream_printer_plain_line_gets_prefix(capsys) -> None:
    """Non-JSON lines receive a colored label prefix."""
    printer = StreamPrinter("claude", color="magenta")
    printer.write("plain text\n")
    captured = capsys.readouterr()
    assert "[claude]" in captured.out
    assert "plain text" in captured.out


def test_stream_printer_decodes_claude_text_block(capsys) -> None:
    """Claude stream-json assistant text is printed as content, not raw JSON."""
    printer = StreamPrinter("claude", color="magenta")
    printer.write(
        '{"type":"assistant","message":{"content":[{"type":"text","text":"working on it"}]}}\n'
    )
    captured = capsys.readouterr()
    assert "working on it" in captured.out
    assert '"type": "assistant"' not in captured.out


def test_stream_printer_decodes_claude_tool_use(capsys) -> None:
    """Claude tool_use events show tool name plus a one-line input summary."""
    printer = StreamPrinter("claude", color="magenta")
    printer.write(
        '{"type":"assistant","message":{"content":[{"type":"tool_use","name":"Edit",'
        '"input":{"file_path":"docs/blueprint.md","old_string":"a","new_string":"b"}}]}}\n'
    )
    captured = capsys.readouterr()
    assert "Edit" in captured.out
    assert "file_path=docs/blueprint.md" in captured.out
    assert "old_string" not in captured.out  # bulky payload stays hidden


def test_stream_printer_surfaces_claude_tool_error(capsys) -> None:
    """Failed tool_results (e.g. permission denials) are shown, not swallowed."""
    printer = StreamPrinter("claude", color="magenta")
    printer.write(
        '{"type":"user","message":{"content":[{"type":"tool_result","is_error":true,'
        '"content":"Claude requested permissions to write to x, '
        "but you haven't granted it yet.\"}]}}\n"
    )
    captured = capsys.readouterr()
    assert "ERROR" in captured.out
    assert "permissions" in captured.out


def test_stream_printer_swallows_claude_noise_but_buffers_raw(capsys) -> None:
    """System/result events render minimally; raw lines stay in the buffer."""
    printer = StreamPrinter("claude", color="magenta")
    line = '{"type":"system","subtype":"thinking_tokens","session_id":"s1"}\n'
    printer.write(line)
    captured = capsys.readouterr()
    assert "thinking_tokens" not in captured.out
    assert printer.get_buffer() == line


def _reader(*chunks: bytes) -> asyncio.StreamReader:
    """Build a StreamReader with the production default 64 KiB line limit."""
    reader = asyncio.StreamReader()
    for chunk in chunks:
        reader.feed_data(chunk)
    reader.feed_eof()
    return reader


async def test_pump_stream_single_line_longer_than_64k_limit():
    # Stream-json tool calls can put a whole file's content on one line;
    # readline() used to raise LimitOverrunError ("Separator is found, but
    # chunk is longer than limit") and kill the entire turn.
    payload = b"x" * (200 * 1024)
    printer = StreamPrinter("kimi")
    await pump_stream(_reader(payload), printer)
    assert printer.get_buffer() == payload.decode()


async def test_pump_stream_preserves_lines_split_across_chunks():
    printer = StreamPrinter("kimi")
    await pump_stream(_reader(b"hello\nwor", b"ld\n", b"tail"), printer)
    assert printer.get_buffer() == "hello\nworld\ntail"


async def test_pump_stream_none_stream_is_noop():
    printer = StreamPrinter("kimi")
    await pump_stream(None, printer)
    assert printer.get_buffer() == ""


class _ExplodingPrinter:
    """Printer whose write() raises on lines containing 'boom'."""

    def __init__(self) -> None:
        self.buffer: list[str] = []

    def write(self, text: str) -> None:
        self.buffer.append(text)
        if "boom" in text:
            raise ValueError("boom")

    def get_buffer(self) -> str:
        return "".join(self.buffer)


async def test_pump_stream_printer_exception_does_not_stop_drain():
    # A presentational printer bug must never kill the turn: the pump keeps
    # draining the stream, the bad line is logged, and no exception
    # propagates into the turn's task tree.
    printer = _ExplodingPrinter()
    await pump_stream(_reader(b"ok\nboom\nstill-going\n"), printer)
    assert printer.get_buffer() == "ok\nboom\nstill-going\n"


# --- MAE-112: printer output is byte-identical after the parser extraction ---

_FIXTURES = Path(__file__).parent / "fixtures" / "stream"


def _captured(printer: StreamPrinter) -> io.StringIO:
    """Point *printer* at an in-memory, fixed-width, ANSI-enabled console."""
    buf = io.StringIO()
    printer._console = Console(
        file=buf, force_terminal=True, soft_wrap=True, width=100, color_system="standard"
    )
    return buf


@pytest.mark.parametrize(
    "fixture",
    ["claude-read-tool.ndjson", "claude-edge-cases.ndjson", "kimi-session.ndjson"],
)
def test_printer_output_matches_pre_refactor_snapshot(fixture: str) -> None:
    """Why: moving JSON recognition into stream_parse must not change what the
    terminal shows. The ``.printer.txt`` snapshots were captured on origin/main
    (dcbb460) before the extraction, ANSI styling included.
    """
    path = _FIXTURES / fixture
    printer = create_printer(path.name.split("-", 1)[0])
    buf = _captured(printer)
    for line in path.read_text().splitlines(keepends=True):
        printer.write(line)
    expected = (_FIXTURES / f"{path.stem}.printer.txt").read_text()
    assert buf.getvalue() == expected


def test_quiet_printer_renders_nothing_but_parses_and_buffers() -> None:
    path = _FIXTURES / "claude-read-tool.ndjson"
    printer = create_printer("claude", quiet=True)
    buf = _captured(printer)
    events = []
    for line in path.read_text().splitlines(keepends=True):
        events.extend(printer.write(line))
    printer.write("## markdown-looking raw line\n")
    printer.write("plain raw line\n")
    assert buf.getvalue() == ""
    assert printer.get_buffer().startswith(path.read_text())
    assert [e.type for e in events if e.is_bus_event] == [
        "runtime.text",
        "tool.call",
        "tool.result",
        "tool.call",
        "tool.result",
        "runtime.text",
        "runtime.permission_denied",
    ]


def test_write_returns_no_events_for_labels_without_a_parser() -> None:
    printer = create_printer("openai", quiet=True)
    assert printer.write('{"type":"assistant"}\n') == []


def test_runtime_usage_is_returned_but_never_rendered() -> None:
    """e2.1 S2: the REPL must not print ``runtime.usage``; the terminal output
    of the pinned fixture equals that of the same lines without ``usage``."""
    import json

    lines = (_FIXTURES / "claude-subagent-pinned.ndjson").read_text().splitlines(keepends=True)

    def strip(line: str) -> str:
        event = json.loads(line)
        if event.get("type") == "assistant":
            event["message"].pop("usage", None)
        return json.dumps(event) + "\n"

    outputs, usage_events = [], []
    for variant in (lines, [strip(line) for line in lines]):
        printer = create_printer("claude")
        buf = _captured(printer)
        for line in variant:
            usage_events.extend(e for e in printer.write(line) if e.type == "runtime.usage")
        outputs.append(buf.getvalue())
    assert outputs[0] == outputs[1]
    assert len(usage_events) == 4
    # One printer per runtime call: its estimates share one call id, another
    # printer (the stripped variant's) has its own.
    assert len({e.payload["call_id"] for e in usage_events}) == 1
    assert usage_events[0].payload["call_id"] != printer.call_id
