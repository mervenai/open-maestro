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
- ``runtime.usage``: ``{input_tokens, output_tokens, call_id?}`` (claude only, e2.1 S2):
  this call's running totals, published when an assistant message reports
  new ``usage``. A lower bound until the call's ``result``: claude-cli streams
  usage per message without thinking tokens (H-3). ``input_tokens`` counts
  main-thread messages only (as the result does); ``output_tokens`` counts
  subagent messages too. ``call_id`` names the call when the caller passes
  one (``StreamPrinter.call_id``). ``--include-partial-messages`` stays off.

``bus_event_forwarder`` (``stream_printer.py``) adds ``source: "cli-stream"``
(``events.bus.CLI_STREAM_SOURCE``) to every published payload; parsers do not.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from open_maestro.runtime.base import CALL_ID_KEY

# Event types published on the EventBus. Everything else is printer-only.
TOOL_CALL = "tool.call"
TOOL_RESULT = "tool.result"
RUNTIME_TEXT = "runtime.text"
RUNTIME_PERMISSION_DENIED = "runtime.permission_denied"
RUNTIME_USAGE = "runtime.usage"
BUS_EVENT_TYPES = frozenset(
    {TOOL_CALL, TOOL_RESULT, RUNTIME_TEXT, RUNTIME_PERMISSION_DENIED, RUNTIME_USAGE}
)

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


def _claude_usage(
    event: dict[str, Any], usage: dict[str, dict[str, int]], call_id: str | None = None
) -> list[ParsedEvent]:
    """Why: MAE-195: the console's counters must tick before the call's result.
    What: records this message's usage in ``usage`` (message id -> {input,
    output}; input only for main-thread messages) and returns one
    ``runtime.usage`` with the call's totals (and ``call_id`` when given, so
    concurrent calls of one run stay apart), or [] when the message reports
    no usage or the same usage again (one event per content block).
    Test: tests/test_stream_parse.py runtime.usage cases."""
    message = event.get("message")
    raw = message.get("usage") if isinstance(message, dict) else None
    if not isinstance(raw, dict):
        return []
    key = str(message.get("id") or f"message-{len(usage)}")
    main_thread = not event.get("parent_tool_use_id")
    entry = {
        "input": (_count(raw.get("input_tokens")) or 0) if main_thread else 0,
        "output": _count(raw.get("output_tokens")) or 0,
    }
    if usage.get(key) == entry:
        return []
    usage[key] = entry
    totals: dict[str, Any] = {
        "input_tokens": sum(u["input"] for u in usage.values()),
        "output_tokens": sum(u["output"] for u in usage.values()),
    }
    if call_id:
        totals[CALL_ID_KEY] = call_id
    return [ParsedEvent(RUNTIME_USAGE, totals)]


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
    line: str,
    tool_names: dict[str, str] | None = None,
    usage: dict[str, dict[str, int]] | None = None,
    call_id: str | None = None,
) -> list[ParsedEvent]:
    """Parse one line of ``claude --output-format stream-json`` output.

    Why: Single source of truth for what a claude stream line means, shared by
    the terminal printer and the EventBus bridge.
    What: Returns ``[]`` for blank lines and swallowed noise, ``[RAW]`` for
    anything that is not a JSON object, else the events described in the
    module docstring, in block order. ``tool_names`` (optional, caller-owned)
    maps ``tool_use_id`` -> tool name across lines so ``tool.result`` can name
    its tool; without it results report ``tool_name="tool"``. ``usage``
    (optional, caller-owned, one per call) keeps each message's usage so
    ``runtime.usage`` carries the call's totals; ``system/init`` resets it.
    ``call_id`` (optional) tags ``runtime.usage`` with the call it measures.
    Test: a ``tool_use`` line yields one ``tool.call``; a result line with two
    ``permission_denials`` yields ``result`` plus two denial events.
    """
    names = tool_names if tool_names is not None else {}
    per_message = usage if usage is not None else {}
    if not line.strip():
        return []
    event = _load_object(line)
    if event is None:
        return [ParsedEvent(RAW, {"line": line})]

    etype = event.get("type")
    if etype == "assistant":
        return _claude_assistant(event, names) + _claude_usage(event, per_message, call_id)
    if etype == "user":
        return _claude_user(event, names)
    if etype == "system":
        if event.get("subtype") == "init":
            per_message.clear()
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


# --- MAE-217: per-model usage of a claude turn, subagents included ---------

#: Claude Code's subagent tool. ``tool_use`` blocks name it ``Agent``; ``Task``
#: is its legacy name (2.1.x still lists ``Task`` in the ``system/init`` tools).
SUBAGENT_TOOL_NAMES = frozenset({"Agent", "Task"})

_DATE_SUFFIX = re.compile(r"-\d{8}$")


def model_key(model: str) -> str:
    """Why: one model shows up as ``claude-haiku-4-5-20251001`` on assistant
    messages, ``claude-haiku-4-5`` in ``modelUsage`` and maybe with ``[1m]``.
    What: the lowercased id without a ``[...]`` suffix or a trailing ``-YYYYMMDD``.
    Test: model_key("claude-haiku-4-5-20251001") == model_key("Claude-Haiku-4-5[1m]").
    """
    base = model.strip().lower().split("[", 1)[0]
    return _DATE_SUFFIX.sub("", base)


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def _count(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def model_usage_rows(usage: Any) -> dict[str, dict[str, Any]]:
    """Why: claude-cli's ``modelUsage`` and the Agent SDK's
    ``ResultMessage.model_usage`` (the same dict, verbatim) feed one report.
    What: that mapping as ``{model: {cost, input, output}}``; {} when absent.
    Test: {"m": {"costUSD": 0.1, "inputTokens": 1, "outputTokens": 2}} ->
    {"m": {"cost": 0.1, "input": 1, "output": 2}}; None -> {}.
    """
    if not isinstance(usage, dict):
        return {}
    return {
        str(name): {
            "cost": _number(row.get("costUSD")),
            "input": _count(row.get("inputTokens")),
            "output": _count(row.get("outputTokens")),
        }
        for name, row in usage.items()
        if isinstance(row, dict)
    }


def _less(value: Any, base: Any) -> Any:
    if not isinstance(value, int | float) or isinstance(value, bool):
        return value
    prior = base if isinstance(base, int | float) and not isinstance(base, bool) else 0
    return max(value - prior, 0)


def subtract_model_usage(
    cumulative: Mapping[str, Mapping[str, Any]], baseline: Mapping[str, Mapping[str, Any]]
) -> dict[str, dict[str, Any]]:
    """Why: MAE-226 (qa-003 D-20): a resumed claude call's ``modelUsage`` is
    the whole session's, so per-model spend must be the change since the
    session's previous result.
    What: ``cumulative`` minus ``baseline`` per model (matched by
    ``model_key``; cost, input and output, never below 0, None stays None);
    a model the baseline knew that has no new cost or tokens is dropped.
    Test: {"h": {"cost": 0.25, "input": 84}} minus {"h": {"cost": 0.15,
    "input": 66}} -> {"h": {"cost": 0.10, "input": 18, ...}}; equal rows -> {}.
    """
    base = {model_key(name): row for name, row in baseline.items()}
    out: dict[str, dict[str, Any]] = {}
    for name, row in cumulative.items():
        prior = base.get(model_key(name))
        delta = {k: _less(row.get(k), (prior or {}).get(k)) for k in ("cost", "input", "output")}
        if prior is None or any(delta.values()):
            out[name] = delta
    return out


def claude_model_usage(
    raw: str,
    baseline: Mapping[str, Mapping[str, Any]] | None = None,
    *,
    drop_reported: bool = False,
) -> dict[str, Any]:
    """Why: MAE-217 (qa-003 D-13): a turn run with ``--model`` X can spend on
    other models through Claude Code subagents, while the run record named X.
    What: scans a whole ``stream-json`` capture and returns ``{"model_usage":
    {model: {"cost", "input", "output"}}, "models_seen": [...],
    "subagent_calls": int}``. ``model_usage`` is the last ``result`` event's
    ``modelUsage`` (Claude Code 2.1.x: one entry per model, subagents
    included, its ``costUSD`` values summing to ``total_cost_usd``); empty when
    the CLI does not report it. ``models_seen`` (sorted, one name per
    ``model_key``, ``modelUsage`` names preferred) also takes every assistant
    message's ``model`` (nested subagent messages carry ``parent_tool_use_id``)
    and each subagent result's ``tool_use_result.resolvedModel``.
    ``subagent_calls`` counts ``Agent``/``Task`` ``tool_use`` blocks.
    MAE-226: on a resumed session ``modelUsage`` is cumulative; with
    ``baseline`` (the session's previous ``model_usage``) it becomes this
    call's change (``subtract_model_usage``), and with ``drop_reported`` (no
    baseline known) it is ignored, so only this call's messages name models.
    Test: tests/fixtures/stream/claude_subagent_off_pin.ndjson -> models_seen
    ["claude-haiku-4-5", "claude-sonnet-5-5"], subagent_calls 1;
    tests/test_session_cost.py for the baseline cases.
    """
    seen: dict[str, str] = {}
    model_usage: dict[str, dict[str, Any]] = {}
    calls = 0

    def note(model: Any) -> None:
        if isinstance(model, str) and model.strip() and model != "<synthetic>":
            seen.setdefault(model_key(model), model.strip())

    for line in raw.splitlines():
        event = _load_object(line) if line.strip() else None
        if event is None:
            continue
        etype = event.get("type")
        if etype == "assistant":
            message = event.get("message")
            note(message.get("model") if isinstance(message, dict) else None)
            calls += sum(
                1
                for block in _message_content(event)
                if block.get("type") == "tool_use" and block.get("name") in SUBAGENT_TOOL_NAMES
            )
        elif etype == "user" and isinstance(event.get("tool_use_result"), dict):
            note(event["tool_use_result"].get("resolvedModel"))
        elif etype == "result":
            model_usage = model_usage_rows(event.get("modelUsage")) or model_usage
    if drop_reported:
        model_usage = {}
    elif baseline is not None:
        model_usage = subtract_model_usage(model_usage, baseline)
    for name in model_usage:
        seen[model_key(name)] = name
    return {
        "model_usage": model_usage,
        "models_seen": sorted(seen.values()),
        "subagent_calls": calls,
    }


def claude_partial_usage(raw: str) -> dict[str, int | None]:
    """Why: MAE-219 (qa-003 D-15): a cancelled claude call never reaches its
    ``result`` event, so its spend was dropped from the record entirely.
    What: ``{"input": int | None, "output": int | None}`` summed over the
    assistant messages seen so far (subagent messages included), each message
    id counted once with its last reported ``usage`` (a message streams one
    event per content block). ``input`` is uncached input tokens, as in the
    result event. None when no message reported usage.
    Test: two events of one message id with output 5 then 8, plus another
    message with output 2 -> output 10.
    """
    per_message: dict[str, dict[str, Any]] = {}
    for n, line in enumerate(raw.splitlines()):
        event = _load_object(line) if line.strip() else None
        if event is None or event.get("type") != "assistant":
            continue
        message = event.get("message")
        if not isinstance(message, dict) or not isinstance(message.get("usage"), dict):
            continue
        per_message[str(message.get("id") or f"line-{n}")] = message["usage"]
    if not per_message:
        return {"input": None, "output": None}
    return {
        "input": sum(_count(u.get("input_tokens")) or 0 for u in per_message.values()),
        "output": sum(_count(u.get("output_tokens")) or 0 for u in per_message.values()),
    }


def off_pin_report(usage: dict[str, Any], requested_model: str | None) -> dict[str, Any]:
    """Why: MAE-217: the record must say when a turn spent outside the model
    Maestro asked for, and say so when it cannot tell.
    What: AgentResult metadata from ``claude_model_usage`` output:
    ``models_seen`` (when any); ``off_pin_models`` ``{model: cost | None}`` for
    each seen model other than ``requested_model`` (never when no model was
    requested); ``subagent_models_unknown`` True when a subagent was started
    but the stream reported no per-model usage and named no model besides one
    (so its spend may be on any model).
    Test: seen [haiku, sonnet], requested haiku -> off_pin_models
    {"claude-sonnet-5-5": 0.05}; no subagent and one model -> only models_seen.
    """
    out: dict[str, Any] = {}
    seen: list[str] = usage.get("models_seen") or []
    by_model: dict[str, dict[str, Any]] = usage.get("model_usage") or {}
    if seen:
        out["models_seen"] = list(seen)
    if requested_model:
        want = model_key(requested_model)
        costs = {model_key(name): row.get("cost") for name, row in by_model.items()}
        off = {m: costs.get(model_key(m)) for m in seen if model_key(m) != want}
        if off:
            out["off_pin_models"] = off
    if usage.get("subagent_calls") and not by_model and len(seen) <= 1:
        out["subagent_models_unknown"] = True
    return out
