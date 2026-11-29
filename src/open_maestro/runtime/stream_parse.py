"""Pure parsers for CLI runtime stream-json output (claude-cli, kimi-cli).

Why: The claude and kimi CLIs report tool activity only as stream-json lines on
stdout. That knowledge used to live inside ``StreamPrinter`` and only reached
the terminal; the EventBus (and anything subscribed to it, such as
``--stream --stream-format json`` or a future UI) saw nothing but heartbeats.
Parsing once, into plain data, lets the printer and the bus share one source of
truth.
What: ``parse_claude_stream_line`` and ``parse_kimi_stream_line`` turn one
output line into a list of ``ParsedEvent``. Events whose type is in
``BUS_EVENT_TYPES`` are published on the bus; the rest exist only so the
printer can render them.
Test: ``uv run pytest tests/test_stream_parse.py`` feeds recorded fixtures from
``tests/fixtures/stream/`` and asserts the exact event sequence.

Bus payloads (all keys always present unless marked optional):

- ``tool.call``: ``{tool_name, input_summary, tool_use_id?}``. ``tool_name``
  matches the key the SDK runtimes use; ``input_summary`` is a one-line
  summary capped at 100 characters (``summarize_tool_input``). The full tool
  input is deliberately not published: it can be an entire file.
- ``tool.result``: ``{tool_name, is_error, summary, tool_use_id?}`` (claude
  only). ``summary`` is the result text capped at 160 characters.
- ``runtime.text``: ``{delta}`` (+ ``truncated: true`` when cut): one assistant
  text block, capped at ``TEXT_DELTA_LIMIT`` characters.
- ``runtime.permission_denied``: ``{tool_name, input_summary, tool_use_id?,
  reason?}``, one per entry of the claude result event's
  ``permission_denials``. Claude's entries carry ``tool_name``, ``tool_use_id``
  and ``tool_input``; ``reason`` is copied only if a future CLI adds one.

``bus_event_forwarder`` (``stream_printer.py``) adds ``source: "cli-stream"``
(``events.bus.CLI_STREAM_SOURCE``) to every published payload; parsers do not.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

# Event types published on the EventBus. Everything else is printer-only.
TOOL_CALL = "tool.call"
TOOL_RESULT = "tool.result"
RUNTIME_TEXT = "runtime.text"
RUNTIME_PERMISSION_DENIED = "runtime.permission_denied"
BUS_EVENT_TYPES = frozenset({TOOL_CALL, TOOL_RESULT, RUNTIME_TEXT, RUNTIME_PERMISSION_DENIED})

# Printer-only event types.
RAW = "raw"  # not stream-json: the printer falls back to Markdown/plain text
SYSTEM_INIT = "system.init"
RESULT = "result"
META = "meta"  # kimi role=meta
UNKNOWN = "unknown"  # a JSON object of an unrecognised shape

TEXT_DELTA_LIMIT = 2048  # characters per runtime.text delta
INPUT_SUMMARY_LIMIT = 100
RESULT_SUMMARY_LIMIT = 160

# Claude stream-json event types that are internal noise and swallowed.
_CLAUDE_SILENT_EVENTS = {
    "rate_limit_event",
    "file_history_snapshot",
    "attachment",
    "queue_operation",
}

# Tool-input keys worth showing, most specific first.
_TOOL_INPUT_KEYS = (
    "file_path",
    "path",
    "file",
    "command",
    "pattern",
    "glob",
    "query",
    "prompt",
    "url",
)


@dataclass(frozen=True)
class ParsedEvent:
    """One meaningful thing found in a stream-json line.

    Why: A neutral value both the terminal printer and the bus bridge consume.
    What: ``type`` is a bus event name (``BUS_EVENT_TYPES``) or a printer-only
    type; ``payload`` is what goes on the bus. ``display`` carries text the
    printer renders when it differs from the payload (uncapped assistant text,
    kimi's raw tool input); it is never published.
    Test: ``ParsedEvent("runtime.text", {"delta": "hi"}) ==
    ParsedEvent("runtime.text", {"delta": "hi"})``.
    """

    type: str
    payload: dict[str, Any] = field(default_factory=dict)
    display: str | None = None

    @property
    def is_bus_event(self) -> bool:
        """Why: lets callers filter without importing the set.
        What: True when ``type`` is published on the EventBus.
        Test: True for ``tool.call``, False for ``raw``.
        """
        return self.type in BUS_EVENT_TYPES


def summarize_tool_input(tool_input: Any, limit: int = INPUT_SUMMARY_LIMIT) -> str:
    """One-line summary of a tool_use input (file path, command, ...).

    Why: Tool inputs can be whole files; observers need a short, stable hint.
    What: ``key=value`` for the first known key (first line, ``limit`` chars),
    else compact JSON cut to ``limit`` chars.
    Test: ``{"file_path": "a.py", "old_string": "x"}`` -> ``"file_path=a.py"``.
    """
    if not isinstance(tool_input, dict):
        return str(tool_input)[:limit]
    for key in _TOOL_INPUT_KEYS:
        value = tool_input.get(key)
        if value:
            return f"{key}={str(value).splitlines()[0][:limit]}"
    return json.dumps(tool_input, ensure_ascii=False)[:limit]


def _content_blocks(content: Any) -> list[dict[str, Any]]:
    """Normalize a message content field to a list of content blocks."""
    if isinstance(content, str):
        return [{"type": "text", "text": content}] if content else []
    if isinstance(content, list):
        return [b for b in content if isinstance(b, dict)]
    return []


def _load_object(line: str) -> dict[str, Any] | None:
    """Decode a non-blank line; ``None`` if it is not a JSON object.

    Valid JSON that is not an object (bare number, array, string) is treated
    like non-JSON: kimi-cli occasionally emits these.
    """
    try:
        obj = json.loads(line.strip())
    except json.JSONDecodeError:
        return None
    return obj if isinstance(obj, dict) else None


def _text_event(text: str) -> ParsedEvent:
    """Build a runtime.text event, capping the published delta."""
    payload: dict[str, Any] = {"delta": text[:TEXT_DELTA_LIMIT]}
    if len(text) > TEXT_DELTA_LIMIT:
        payload["truncated"] = True
    return ParsedEvent(RUNTIME_TEXT, payload, display=text)


def _with_id(payload: dict[str, Any], tool_use_id: Any) -> dict[str, Any]:
    if tool_use_id:
        payload["tool_use_id"] = str(tool_use_id)
    return payload


def _message_content(event: dict[str, Any]) -> list[dict[str, Any]]:
    message = event.get("message")
    return _content_blocks(message.get("content") if isinstance(message, dict) else None)


def _result_text(detail: Any) -> str:
    if isinstance(detail, list):
        detail = " ".join(str(b.get("text", "")) for b in detail if isinstance(b, dict))
    return str(detail)[:RESULT_SUMMARY_LIMIT]


def _claude_assistant(event: dict[str, Any], tool_names: dict[str, str]) -> list[ParsedEvent]:
    out: list[ParsedEvent] = []
    for block in _message_content(event):
        btype = block.get("type")
        if btype == "text":
            text = str(block.get("text", ""))
            if text.strip():
                out.append(_text_event(text))
        elif btype == "tool_use":
            name = str(block.get("name") or "tool")
            if block.get("id"):
                tool_names[str(block["id"])] = name
            payload = {"tool_name": name, "input_summary": summarize_tool_input(block.get("input"))}
            out.append(ParsedEvent(TOOL_CALL, _with_id(payload, block.get("id"))))
    return out


def _claude_user(event: dict[str, Any], tool_names: dict[str, str]) -> list[ParsedEvent]:
    out: list[ParsedEvent] = []
    for block in _message_content(event):
        if block.get("type") != "tool_result":
            continue
        tool_use_id = block.get("tool_use_id")
        payload = {
            "tool_name": tool_names.get(str(tool_use_id), "tool"),
            "is_error": bool(block.get("is_error")),
            "summary": _result_text(block.get("content")),
        }
        out.append(ParsedEvent(TOOL_RESULT, _with_id(payload, tool_use_id)))
    return out


def _claude_result(event: dict[str, Any]) -> list[ParsedEvent]:
    out = [
        ParsedEvent(
            RESULT,
            {
                "num_turns": event.get("num_turns"),
                "total_cost_usd": event.get("total_cost_usd"),
                "is_error": bool(event.get("is_error", False)),
                "session_id": event.get("session_id"),
            },
        )
    ]
    denials = event.get("permission_denials")
    for denial in denials if isinstance(denials, list) else []:
        if not isinstance(denial, dict):
            continue
        payload: dict[str, Any] = {
            "tool_name": str(denial.get("tool_name") or "tool"),
            "input_summary": summarize_tool_input(denial.get("tool_input") or {}),
        }
        _with_id(payload, denial.get("tool_use_id"))
        if denial.get("reason"):
            payload["reason"] = str(denial["reason"])
        out.append(ParsedEvent(RUNTIME_PERMISSION_DENIED, payload))
    return out


def parse_claude_stream_line(
    line: str, tool_names: dict[str, str] | None = None
) -> list[ParsedEvent]:
    """Parse one line of ``claude --output-format stream-json`` output.

    Why: Single source of truth for what a claude stream line means, shared by
    the terminal printer and the EventBus bridge.
    What: Returns ``[]`` for blank lines and swallowed noise, ``[RAW]`` for
    anything that is not a JSON object, else the events described in the
    module docstring, in block order. ``tool_names`` (optional, caller-owned)
    maps ``tool_use_id`` -> tool name across lines so ``tool.result`` can name
    its tool; without it results report ``tool_name="tool"``.
    Test: a ``tool_use`` line yields one ``tool.call``; a result line with two
    ``permission_denials`` yields ``result`` plus two denial events.
    """
    names = tool_names if tool_names is not None else {}
    if not line.strip():
        return []
    event = _load_object(line)
    if event is None:
        return [ParsedEvent(RAW, {"line": line})]

    etype = event.get("type")
    if etype == "assistant":
        return _claude_assistant(event, names)
    if etype == "user":
        return _claude_user(event, names)
    if etype == "system":
        if event.get("subtype") == "init":
            payload = {"session_id": event.get("session_id"), "model": event.get("model")}
            return [ParsedEvent(SYSTEM_INIT, payload)]
        return []  # thinking_tokens, hook responses, ...: internal noise
    if etype == "result":
        return _claude_result(event)
    if etype in _CLAUDE_SILENT_EVENTS:
        return []
    return [ParsedEvent(UNKNOWN, {"event": event})]


def parse_kimi_stream_line(line: str) -> list[ParsedEvent]:
    """Parse one line of ``kimi --output-format stream-json`` output.

    Why: Same sharing as the claude parser, for kimi-cli.
    What: ``role=assistant`` -> ``runtime.text`` (when content is non-empty);
    ``role=tool`` -> ``tool.call`` (``display`` keeps the raw input the printer
    shows); ``role=meta`` -> printer-only ``meta``; other objects -> ``unknown``;
    non-objects -> ``raw``; blank -> ``[]``.
    Test: ``{"role":"tool","name":"Bash","input":{"command":"ls"}}`` ->
    ``tool.call {tool_name: "Bash", input_summary: "command=ls"}``.
    """
    if not line.strip():
        return []
    msg = _load_object(line)
    if msg is None:
        return [ParsedEvent(RAW, {"line": line})]

    role = msg.get("role")
    if role == "assistant":
        content = msg.get("content")
        return [_text_event(str(content))] if content else []
    if role == "tool":
        name = str(msg.get("name") or msg.get("tool_name") or "tool")
        input_data = msg.get("input") or msg.get("tool_input") or {}
        payload = {"tool_name": name, "input_summary": summarize_tool_input(input_data)}
        return [ParsedEvent(TOOL_CALL, payload, display=str(input_data))]
    if role == "meta":
        return [ParsedEvent(META, {"type": msg.get("type"), "command": msg.get("command")})]
    return [ParsedEvent(UNKNOWN, {"event": msg})]
