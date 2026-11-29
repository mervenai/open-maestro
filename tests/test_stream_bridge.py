"""Tests for the stream-json -> EventBus bridge (MAE-112).

Why: claude-cli and kimi-cli used to publish only ``runtime.working``
heartbeats; tool activity reached the terminal but never the bus. These tests
prove the runtimes now publish ``tool.call``, ``tool.result``,
``runtime.text`` and ``runtime.permission_denied``, in stream order, and that
the ``--stream --stream-format json`` NDJSON consumer serialises them as is.
What: Drives the real ``ClaudeCLIRuntime._invoke`` / ``KimiCLIRuntime._invoke``
with a fake subprocess whose stdout replays a recorded fixture, and exercises
``pump_stream(on_event=...)`` directly.
Test: ``uv run pytest tests/test_stream_bridge.py``
"""

from __future__ import annotations

import asyncio
import io
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from open_maestro.events.bus import CLI_STREAM_SOURCE, EVENT_SOURCE_KEY, EventBus
from open_maestro.events.progress import InteractiveProgressHandler
from open_maestro.events.stream import StreamingHandler
from open_maestro.runtime.base import AgentConfig
from open_maestro.runtime.claude_cli import ClaudeCLIRuntime
from open_maestro.runtime.kimi_cli import KimiCLIRuntime
from open_maestro.runtime.stream_parse import BUS_EVENT_TYPES, ParsedEvent
from open_maestro.runtime.stream_printer import (
    bus_event_forwarder,
    create_printer,
    pump_stream,
)

FIXTURES = Path(__file__).parent / "fixtures" / "stream"


@pytest.fixture
def bus() -> Iterator[EventBus]:
    """A fresh singleton bus for the test, discarded afterwards."""
    EventBus._instance = None
    yield EventBus()
    EventBus._instance = None


def _reader(data: bytes) -> asyncio.StreamReader:
    reader = asyncio.StreamReader()
    reader.feed_data(data)
    reader.feed_eof()
    return reader


class _FakeProcess:
    """Stands in for ``asyncio.subprocess.Process`` replaying a fixture."""

    def __init__(self, stdout: bytes) -> None:
        self.stdout = _reader(stdout)
        self.stderr = _reader(b"")
        self.returncode = 0

    async def wait(self) -> int:
        return 0

    def kill(self) -> None:  # pragma: no cover - only on failure paths
        pass


def _recorder(bus: EventBus) -> list[tuple[str, dict[str, Any]]]:
    seen: list[tuple[str, dict[str, Any]]] = []
    bus.on("*", lambda name, payload: seen.append((name, payload)))
    return seen


async def _run_with_fixture(runtime: Any, fixture: str, tmp_path: Path) -> Any:
    data = (FIXTURES / fixture).read_bytes()

    async def fake_exec(*_args: str, **_kwargs: object) -> _FakeProcess:
        return _FakeProcess(data)

    with patch("asyncio.create_subprocess_exec", fake_exec):
        return await runtime._invoke("hi", config=AgentConfig(cwd=str(tmp_path)))


_CLAUDE_PAYLOADS: list[tuple[str, dict[str, Any]]] = [
    ("runtime.text", {"delta": "I'll read the README first."}),
    (
        "tool.call",
        {
            "tool_name": "Read",
            "input_summary": "file_path=/work/demo/README.md",
            "tool_use_id": "toolu_01Read",
        },
    ),
    (
        "tool.result",
        {
            "tool_name": "Read",
            "is_error": False,
            "summary": "     1\t# Open Maestro\n     2\t\n     3\tMulti-agent orchestration.",
            "tool_use_id": "toolu_01Read",
        },
    ),
    (
        "tool.call",
        {
            "tool_name": "Bash",
            "input_summary": "command=git push origin main",
            "tool_use_id": "toolu_02Bash",
        },
    ),
    (
        "tool.result",
        {
            "tool_name": "Bash",
            "is_error": True,
            "summary": "Claude requested permissions to use Bash, but you haven't granted it yet.",
            "tool_use_id": "toolu_02Bash",
        },
    ),
    ("runtime.text", {"delta": "# Open Maestro"}),
    (
        "runtime.permission_denied",
        {
            "tool_name": "Bash",
            "input_summary": "command=git push origin main",
            "tool_use_id": "toolu_02Bash",
        },
    ),
]


def _tagged(events: list[tuple[str, dict[str, Any]]]) -> list[tuple[str, dict[str, Any]]]:
    """Add the bridge's ``source`` marker to every expected payload."""
    return [(name, {**payload, EVENT_SOURCE_KEY: CLI_STREAM_SOURCE}) for name, payload in events]


CLAUDE_EXPECTED = _tagged(_CLAUDE_PAYLOADS)


async def test_claude_cli_publishes_stream_events_on_bus_in_order(
    bus: EventBus, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    seen = _recorder(bus)
    result = await _run_with_fixture(
        ClaudeCLIRuntime(cwd=str(tmp_path)), "claude-read-tool.ndjson", tmp_path
    )

    assert result.text == "# Open Maestro"
    assert result.is_error is False
    # Heartbeats (5 s interval) never fire in this fast test; filter anyway.
    assert [e for e in seen if e[0] != "runtime.working"] == CLAUDE_EXPECTED
    # Terminal rendering is unchanged by the bridge.
    assert "→ Read: file_path=/work/demo/README.md" in capsys.readouterr().out


async def test_kimi_cli_publishes_stream_events_on_bus_in_order(
    bus: EventBus, tmp_path: Path
) -> None:
    seen = _recorder(bus)
    result = await _run_with_fixture(
        KimiCLIRuntime(cwd=str(tmp_path)), "kimi-session.ndjson", tmp_path
    )

    assert result.metadata["resume_command"] == "kimi --session kimi-sess-1"
    assert [e for e in seen if e[0] != "runtime.working"] == _tagged(
        [
            ("runtime.text", {"delta": "Let me look at the README."}),
            ("tool.call", {"tool_name": "ReadFile", "input_summary": "path=README.md"}),
            ("tool.call", {"tool_name": "Shell", "input_summary": "command=ls -la"}),
            ("tool.call", {"tool_name": "tool", "input_summary": "{}"}),
            ("runtime.text", {"delta": "# Open Maestro"}),
        ]
    )


async def test_ndjson_stream_consumer_serialises_bridged_events(
    bus: EventBus, tmp_path: Path
) -> None:
    out = io.StringIO()
    bus.on("*", StreamingHandler(stream=out, format="json", include_timestamp=False))
    await _run_with_fixture(
        ClaudeCLIRuntime(cwd=str(tmp_path)), "claude-read-tool.ndjson", tmp_path
    )

    records = [json.loads(line) for line in out.getvalue().splitlines() if line]
    bridged = [r for r in records if r["event"] in BUS_EVENT_TYPES]
    # Outside a turn the NDJSON record carries run_id: null (MAE-114).
    expected = [{"event": name, "run_id": None, **payload} for name, payload in CLAUDE_EXPECTED]
    assert bridged == expected


async def test_pump_stream_forwards_only_bus_events_and_survives_callback_errors(
    bus: EventBus,
) -> None:
    seen = _recorder(bus)
    forward = bus_event_forwarder(bus)
    calls: list[str] = []

    def flaky(event: ParsedEvent) -> None:
        calls.append(event.type)
        if event.type == "tool.call":
            raise RuntimeError("observer bug")

    async def both(event: ParsedEvent) -> None:
        await forward(event)
        flaky(event)

    lines = (
        b"not json\n"
        b'{"type":"system","subtype":"init","session_id":"s","model":"m"}\n'
        b'{"type":"assistant","message":{"content":[{"type":"tool_use","id":"t","name":"Read",'
        b'"input":{"file_path":"a"}}]}}\n'
        # final line without a trailing newline still reaches on_event
        b'{"type":"assistant","message":{"content":[{"type":"text","text":"bye"}]}}'
    )
    printer = create_printer("claude", quiet=True)
    await pump_stream(_reader(lines), printer, on_event=both)

    assert calls == ["raw", "system.init", "tool.call", "runtime.text"]
    assert [name for name, _ in seen] == ["tool.call", "runtime.text"]


async def test_pump_stream_accepts_sync_callback_and_printers_returning_none() -> None:
    got: list[ParsedEvent] = []
    printer = create_printer("kimi", quiet=True)
    await pump_stream(_reader(b'{"role":"assistant","content":"hi"}\n'), printer, got.append)
    assert got == [ParsedEvent("runtime.text", {"delta": "hi"}, display="hi")]

    class _LegacyPrinter:
        def write(self, _line: str) -> None:
            return None

    await pump_stream(_reader(b"x\n"), _LegacyPrinter(), on_event=got.append)
    assert len(got) == 1


async def test_repl_progress_handler_ignores_bridged_tool_events(
    bus: EventBus, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Phase 0: REPL output is unchanged; the printer already renders CLI tools.

    Wire the REPL progress handler exactly as ``interactive.py`` does and run
    a real claude-cli turn: every bridged event reaches the bus, yet the
    handler writes nothing to stderr (no duplicate ``→ reading`` lines).
    """
    bus.on("*", InteractiveProgressHandler())
    await _run_with_fixture(
        ClaudeCLIRuntime(cwd=str(tmp_path)), "claude-read-tool.ndjson", tmp_path
    )
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize(
    ("event_type", "payload"),
    [
        ("tool.call", {"tool_name": "Read", "input_summary": "file_path=a.md"}),
        ("tool.result", {"tool_name": "Bash", "is_error": True, "allowed": False}),
    ],
)
async def test_progress_handler_skips_cli_stream_tool_events(
    event_type: str, payload: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    handler = InteractiveProgressHandler()
    await handler(event_type, {**payload, EVENT_SOURCE_KEY: CLI_STREAM_SOURCE})
    assert capsys.readouterr().err == ""


async def test_progress_handler_still_prints_sdk_tool_events(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """SDK runtimes publish unmarked payloads; their REPL lines are unchanged."""
    handler = InteractiveProgressHandler()
    await handler("tool.call", {"tool_name": "Read", "tool_input": {"path": "src/main.py"}})
    await handler("tool.result", {"tool_name": "Bash", "allowed": False})
    assert capsys.readouterr().err == "→ reading: src/main.py\n→ Blocked Bash\n"
