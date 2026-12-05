"""Tests for the pure stream-json parsers (MAE-112).

Why: ``parse_claude_stream_line`` / ``parse_kimi_stream_line`` are the single
source of truth for what a CLI runtime's stdout line means; both the terminal
printer and the EventBus bridge consume their output, so the exact event
sequence is the contract.
What: Feeds recorded fixtures from ``tests/fixtures/stream/`` line by line and
asserts the full ``ParsedEvent`` sequence, plus focused edge cases.
Test: ``uv run pytest tests/test_stream_parse.py``
"""

from __future__ import annotations

import json
from pathlib import Path

from open_maestro.runtime.stream_parse import (
    BUS_EVENT_TYPES,
    INPUT_SUMMARY_LIMIT,
    TEXT_DELTA_LIMIT,
    ParsedEvent,
    parse_claude_stream_line,
    parse_kimi_stream_line,
    summarize_tool_input,
)

FIXTURES = Path(__file__).parent / "fixtures" / "stream"
SID = "3b1c9a52-0d7e-4f61-9a2b-5c8e1f0a7d44"


def _lines(name: str) -> list[str]:
    return (FIXTURES / name).read_text().splitlines(keepends=True)


def _parse_claude_fixture(name: str) -> list[ParsedEvent]:
    names: dict[str, str] = {}
    return [ev for line in _lines(name) for ev in parse_claude_stream_line(line, names)]


def _text(text: str) -> ParsedEvent:
    return ParsedEvent("runtime.text", {"delta": text}, display=text)


def test_claude_read_tool_fixture_exact_sequence() -> None:
    assert _parse_claude_fixture("claude-read-tool.ndjson") == [
        ParsedEvent("system.init", {"session_id": SID, "model": "claude-opus-5-5"}),
        _text("I'll read the README first."),
        ParsedEvent(
            "tool.call",
            {
                "tool_name": "Read",
                "input_summary": "file_path=/work/demo/README.md",
                "tool_use_id": "toolu_01Read",
            },
        ),
        ParsedEvent(
            "tool.result",
            {
                "tool_name": "Read",
                "is_error": False,
                "summary": "     1\t# Open Maestro\n     2\t\n     3\tMulti-agent orchestration.",
                "tool_use_id": "toolu_01Read",
            },
        ),
        ParsedEvent(
            "tool.call",
            {
                "tool_name": "Bash",
                "input_summary": "command=git push origin main",
                "tool_use_id": "toolu_02Bash",
            },
        ),
        ParsedEvent(
            "tool.result",
            {
                "tool_name": "Bash",
                "is_error": True,
                "summary": (
                    "Claude requested permissions to use Bash, but you haven't granted it yet."
                ),
                "tool_use_id": "toolu_02Bash",
            },
        ),
        _text("# Open Maestro"),
        ParsedEvent(
            "result",
            {"num_turns": 3, "total_cost_usd": 0.0123, "is_error": False, "session_id": SID},
        ),
        ParsedEvent(
            "runtime.permission_denied",
            {
                "tool_name": "Bash",
                "input_summary": "command=git push origin main",
                "tool_use_id": "toolu_02Bash",
            },
        ),
    ]


def test_claude_edge_case_fixture_exact_sequence() -> None:
    long_text = "Summary: " + ("lorem ipsum dolor sit amet " * 100)
    assert len(long_text) > TEXT_DELTA_LIMIT
    assert _parse_claude_fixture("claude-edge-cases.ndjson") == [
        ParsedEvent("raw", {"line": "plain stderr-ish text line\n"}),
        ParsedEvent("raw", {"line": "## A markdown heading from a raw line\n"}),
        ParsedEvent("raw", {"line": "42\n"}),
        ParsedEvent(
            "runtime.text",
            {"delta": long_text[:TEXT_DELTA_LIMIT], "truncated": True},
            display=long_text,
        ),
        _text("bare string content"),
        ParsedEvent(
            "tool.call",
            {"tool_name": "Grep", "input_summary": "path=src", "tool_use_id": "toolu_03"},
        ),
        ParsedEvent(
            "tool.call",
            {
                "tool_name": "tool",
                "input_summary": '{"x": 1, "y": [1, 2]}',
                "tool_use_id": "toolu_04",
            },
        ),
        ParsedEvent(
            "tool.result",
            {
                "tool_name": "Grep",
                "is_error": True,
                "summary": "rg: src: No such file or directory",
                "tool_use_id": "toolu_03",
            },
        ),
        ParsedEvent(
            "tool.result",
            {
                "tool_name": "tool",
                "is_error": False,
                "summary": "ok",
                "tool_use_id": "toolu_unknown",
            },
        ),
        ParsedEvent(
            "unknown", {"event": {"type": "stream_event", "event": {"type": "message_start"}}}
        ),
        ParsedEvent(
            "result",
            {"num_turns": 2, "total_cost_usd": None, "is_error": True, "session_id": "s-edge"},
        ),
    ]


def test_kimi_session_fixture_exact_sequence() -> None:
    events = [ev for line in _lines("kimi-session.ndjson") for ev in parse_kimi_stream_line(line)]
    assert events == [
        _text("Let me look at the README."),
        ParsedEvent(
            "tool.call",
            {"tool_name": "ReadFile", "input_summary": "path=README.md"},
            display="{'path': 'README.md'}",
        ),
        ParsedEvent(
            "tool.call",
            {"tool_name": "Shell", "input_summary": "command=ls -la"},
            display="{'command': 'ls -la'}",
        ),
        ParsedEvent("tool.call", {"tool_name": "tool", "input_summary": "{}"}, display="{}"),
        _text("# Open Maestro"),
        ParsedEvent(
            "meta", {"type": "session.resume_hint", "command": "kimi --session kimi-sess-1"}
        ),
        ParsedEvent("meta", {"type": "usage", "command": None}),
        ParsedEvent("unknown", {"event": {"role": "unknown", "foo": "bar"}}),
        ParsedEvent("raw", {"line": "[1, 2, 3]\n"}),
        ParsedEvent("raw", {"line": "not json at all\n"}),
    ]


def test_claude_tool_result_without_name_map_reports_generic_tool() -> None:
    line = json.dumps(
        {
            "type": "user",
            "message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "content": "x"}]},
        }
    )
    [event] = parse_claude_stream_line(line)
    assert event.payload["tool_name"] == "tool"


def test_claude_permission_denial_reason_copied_and_bad_entries_skipped() -> None:
    line = json.dumps(
        {
            "type": "result",
            "permission_denials": [
                {"tool_name": "Write", "tool_input": {"file_path": "x.md"}, "reason": "policy"},
                "not-a-dict",
                {},
            ],
        }
    )
    events = parse_claude_stream_line(line)
    denials = [e.payload for e in events if e.type == "runtime.permission_denied"]
    assert denials == [
        {"tool_name": "Write", "input_summary": "file_path=x.md", "reason": "policy"},
        {"tool_name": "tool", "input_summary": "{}"},
    ]


def test_claude_non_list_permission_denials_ignored() -> None:
    events = parse_claude_stream_line('{"type":"result","permission_denials":{"a":1}}')
    assert [e.type for e in events] == ["result"]


def test_claude_non_dict_message_does_not_crash() -> None:
    assert parse_claude_stream_line('{"type":"assistant","message":"oops"}') == []


def test_input_summary_capped_at_100_chars() -> None:
    summary = summarize_tool_input({"command": "x" * 500})
    assert summary == "command=" + "x" * INPUT_SUMMARY_LIMIT
    assert len(summarize_tool_input({"unknown": "y" * 500})) == INPUT_SUMMARY_LIMIT
    assert summarize_tool_input("z" * 500) == "z" * INPUT_SUMMARY_LIMIT


def test_kimi_long_assistant_content_delta_capped() -> None:
    content = "k" * (TEXT_DELTA_LIMIT + 10)
    [event] = parse_kimi_stream_line(json.dumps({"role": "assistant", "content": content}))
    assert event.payload == {"delta": "k" * TEXT_DELTA_LIMIT, "truncated": True}
    assert event.display == content


def test_bus_event_types_are_exactly_the_bridged_five() -> None:
    assert BUS_EVENT_TYPES == {
        "tool.call",
        "tool.result",
        "runtime.text",
        "runtime.permission_denied",
        "runtime.usage",
    }
    assert ParsedEvent("tool.call").is_bus_event
    assert not ParsedEvent("result").is_bus_event


# --- e2.1 S2 (MAE-195): runtime.usage, this call's streamed usage ----------


def _usage_events(name: str) -> list[dict[str, object]]:
    names: dict[str, str] = {}
    usage: dict[str, dict[str, int]] = {}
    return [
        ev.payload
        for line in _lines(name)
        for ev in parse_claude_stream_line(line, names, usage)
        if ev.type == "runtime.usage"
    ]


def _results(name: str) -> list[dict[str, int]]:
    events = [json.loads(line) for line in _lines(name)]
    return [e["usage"] for e in events if e.get("type") == "result"]


def test_assistant_usage_becomes_this_calls_running_totals() -> None:
    """Pinned fixture, call 1: main-thread input 10 + 8; output 3 (main) +
    3 (subagent) + 1 (main); call 2 restarts at its own ``system/init``."""
    assert _usage_events("claude-subagent-pinned.ndjson") == [
        {"input_tokens": 10, "output_tokens": 3},
        {"input_tokens": 10, "output_tokens": 6},
        {"input_tokens": 18, "output_tokens": 7},
        {"input_tokens": 10, "output_tokens": 2},
    ]


def test_streamed_output_is_a_lower_bound_of_the_result() -> None:
    """H-3: claude-cli streams usage per assistant message without thinking
    tokens, so a call's last streamed output is below its result (3+3+1 vs
    720 in the pinned fixture); main-thread input equals the result's."""
    streamed = _usage_events("claude-subagent-pinned.ndjson")
    first_call, second_call = streamed[2], streamed[3]
    result_1, result_2 = _results("claude-subagent-pinned.ndjson")
    assert first_call["output_tokens"] == 3 + 3 + 1
    assert result_1["output_tokens"] == 720
    assert first_call["output_tokens"] < result_1["output_tokens"]
    assert second_call["output_tokens"] < result_2["output_tokens"]
    assert first_call["input_tokens"] == result_1["input_tokens"]
    assert second_call["input_tokens"] == result_2["input_tokens"]


def test_repeated_usage_of_one_message_is_not_republished() -> None:
    """A message streams one event per content block, each repeating its usage."""
    line = json.dumps(
        {
            "type": "assistant",
            "message": {
                "id": "m1",
                "content": [{"type": "text", "text": "hi"}],
                "usage": {"input_tokens": 4, "output_tokens": 2},
            },
        }
    )
    usage: dict[str, dict[str, int]] = {}
    first = parse_claude_stream_line(line, {}, usage)
    again = parse_claude_stream_line(line, {}, usage)
    assert ParsedEvent("runtime.usage", {"input_tokens": 4, "output_tokens": 2}) in first
    assert [e.type for e in again] == ["runtime.text"]
    tagged = parse_claude_stream_line(line.replace('"m1"', '"m2"'), {}, {}, "call-7")
    assert (
        ParsedEvent("runtime.usage", {"input_tokens": 4, "output_tokens": 2, "call_id": "call-7"})
        in tagged
    )


def test_assistant_without_usage_emits_no_usage_event() -> None:
    line = json.dumps({"type": "assistant", "message": {"content": "hello"}})
    assert [e.type for e in parse_claude_stream_line(line)] == ["runtime.text"]
