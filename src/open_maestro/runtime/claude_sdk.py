"""Claude Agent SDK runtime adapter.

This adapter runs agents via the ``claude-agent-sdk`` Python package, which
enables real async tool interception through the ``can_use_tool`` callback and
streaming event observation.
"""

from __future__ import annotations

import dataclasses
import logging
import os
import sys
import time
from typing import TYPE_CHECKING, Any

from open_maestro.config.capabilities import TaskProfile
from open_maestro.config.models import ModelResolver
from open_maestro.events.bus import EventBus
from open_maestro.runtime.base import (
    COST_BASIS_KEY,
    RESULT_SUBTYPE,
    STOP_REASON,
    AgentResult,
    AgentRuntime,
    error_subtype_marker,
)
from open_maestro.runtime.claude_cli import (
    _flag_session_not_found,
    claude_cost_basis,
    subagent_pin_env,
)
from open_maestro.runtime.claude_settings import scope_for
from open_maestro.runtime.permissions import (
    is_read_only,
    read_only_tool_flags,
    to_claude_cli_mode,
    with_step_denies,
)
from open_maestro.runtime.session_cost import CallReduction, reduce_to_call
from open_maestro.runtime.stream_parse import (
    SUBAGENT_TOOL_NAMES,
    model_key,
    model_usage_rows,
    off_pin_report,
    subtract_model_usage,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine

    from open_maestro.runtime.base import AgentConfig

logger = logging.getLogger(__name__)


def _import_sdk() -> Any:
    try:
        import claude_agent_sdk

        return claude_agent_sdk
    except ImportError as exc:
        raise RuntimeError(
            "The 'claude-agent-sdk' package is required for the claude-sdk runtime. "
            "Install it with: pip install claude-agent-sdk"
        ) from exc


def _sdk_model_usage(
    events: list[Any], final: Any | None, how: CallReduction | None = None
) -> dict[str, Any]:
    """Why: MAE-217 review: the SDK path dropped the per-model report the CLI
    path builds from ``stream-json``.
    What: ``claude_model_usage``'s shape from SDK messages: ``model_usage`` from
    ``final.model_usage``, ``models_seen`` from each message's ``model`` plus
    those names, ``subagent_calls`` counting ``Agent``/``Task`` tool-use blocks.
    Duck-typed so test fakes need not import the SDK. MAE-226: ``how`` (from
    ``reduce_to_call``) reduces a resumed session's cumulative rows to this call.
    Test: [assistant(model=haiku, content=[tool_use Agent])], final with
    model_usage {sonnet: ...} -> models_seen [haiku, sonnet], subagent_calls 1.
    """
    seen: dict[str, str] = {}
    calls = 0
    for event in events:
        model = getattr(event, "model", None)
        if isinstance(model, str) and model.strip() and model != "<synthetic>":
            seen.setdefault(model_key(model), model.strip())
        content = getattr(event, "content", None)
        for block in content if isinstance(content, list) else []:
            if hasattr(block, "input") and getattr(block, "name", None) in SUBAGENT_TOOL_NAMES:
                calls += 1
    by_model = model_usage_rows(getattr(final, "model_usage", None))
    if how is not None and how.drop_reported:
        by_model = {}
    elif how is not None and how.baseline is not None:
        by_model = subtract_model_usage(by_model, how.baseline)
    for name in by_model:
        seen[model_key(name)] = name
    return {"model_usage": by_model, "models_seen": sorted(seen.values()), "subagent_calls": calls}


def sdk_model_report(
    events: list[Any],
    final: Any | None,
    requested_model: str | None,
    how: CallReduction | None = None,
) -> dict[str, Any]:
    """Why: MAE-217 review: a claude-sdk record must name off-pin spend like a
    claude-cli one, and say so when it cannot tell.
    What: ``off_pin_report`` over ``_sdk_model_usage``; when the result has no
    ``model_usage`` (older SDK/CLI) and a subagent was started, also
    ``subagent_models_unknown`` and ``usage_partial``.
    Test: tests/test_claude_sdk_usage.py.
    """
    usage = _sdk_model_usage(events, final, how)
    report = off_pin_report(usage, requested_model)
    if usage["subagent_calls"] and getattr(final, "model_usage", None) is None:
        report["subagent_models_unknown"] = True
        report["usage_partial"] = True
    return report


class ClaudeSDKRuntime(AgentRuntime):
    """Execute agents via the Claude Agent SDK."""

    def __init__(
        self,
        system_prompt: str | None = None,
        model: str | None = None,
        cwd: str | None = None,
        max_turns: int | None = None,
        timeout_seconds: float | None = None,
        extra: dict[str, Any] | None = None,
    ) -> None:
        self._system_prompt = system_prompt
        self._model = model
        self._cwd = cwd
        self._max_turns = max_turns
        self._timeout_seconds = timeout_seconds
        self._extra = extra or {}
        self._resolver = ModelResolver()

    @classmethod
    def from_config(cls, config: AgentConfig) -> ClaudeSDKRuntime:
        return cls(
            system_prompt=config.system_prompt,
            model=config.model,
            cwd=config.cwd,
            max_turns=config.max_turns,
            timeout_seconds=config.timeout_seconds,
            extra=config.extra,
        )

    @property
    def runtime_name(self) -> str:
        return "claude-sdk"

    def is_available(self) -> bool:
        try:
            _import_sdk()
            return True
        except RuntimeError:
            return False

    def _resolve_model(self, model: str | None, profile: TaskProfile | None = None) -> str | None:
        return self._resolver.resolve(model, self.runtime_name, profile=profile)

    def _model_for(self, config: AgentConfig | None) -> str | None:
        """Why: MAE-224: ``--model``, the subagent pin and the off-pin check must
        all use one id; ``ModelResolver`` gives claude-sdk claude-cli's full ids.
        What: the turn's model (config's, else the runtime's) resolved for
        claude-sdk; None when no model is set.
        Test: AgentConfig(model="claude-haiku") -> "claude-haiku-4-5-20251001".
        """
        model = self._model
        if config is not None and config.model is not None:
            model = config.model
        profile = config.task_profile if config is not None else None
        return self._resolve_model(model, profile=profile)

    def _build_options(
        self,
        user_prompt: str,
        config: AgentConfig | None = None,
        *,
        resume_session: str | None = None,
        fork_session: str | None = None,
    ) -> Any:
        sdk = _import_sdk()

        system_prompt = self._system_prompt
        if config is not None and config.system_prompt is not None:
            system_prompt = config.system_prompt

        resolved_model = self._model_for(config)

        max_turns = self._max_turns
        if config is not None and config.max_turns is not None:
            max_turns = config.max_turns

        cwd = self._cwd if config is None or config.cwd is None else config.cwd
        # MAE-241: never the operator's settings; the project's CLAUDE.md
        # still loads through an add-dir (runtime.claude_settings).
        # MAE-158: a sealed seat (review persona) loads nothing either.
        sealed = config is not None and (config.no_tools or config.sealed_tools is not None)
        scope = scope_for(cwd, no_tools=sealed)
        options_kwargs: dict[str, Any] = {
            "system_prompt": system_prompt or "",
            "cwd": cwd,
            "extra_args": dict(self._extra),
            "setting_sources": list(scope.sources),
        }
        if scope.memory_dir:
            options_kwargs["add_dirs"] = [scope.memory_dir]

        if resolved_model:
            options_kwargs["model"] = resolved_model
        # MAE-217: a pinned turn keeps Claude Code subagents on the pin here
        # too (claude-cli hands guarded calls to this runtime).
        child_env = {**subagent_pin_env(resolved_model), **scope.env()}
        if child_env:
            options_kwargs["env"] = child_env
        if max_turns is not None:
            options_kwargs["max_turns"] = max_turns
        if config is not None and is_read_only(config):
            # MAE-228: allowlist + deny rules enforce read-only (see
            # runtime.permissions): no bare Bash, scoped read-only Bash, the
            # edit and delegation tools denied.
            allowed, disallowed = read_only_tool_flags(
                config.allowed_tools, config.blocked_tools, config.mcp_servers
            )
            options_kwargs["allowed_tools"] = allowed
            options_kwargs["disallowed_tools"] = with_step_denies(disallowed, config)
        else:
            if config is not None and config.allowed_tools:
                options_kwargs["allowed_tools"] = list(config.allowed_tools)
            # MAE-234/MAE-235: every step denies writes under .open-maestro/
            # and, unless the agent allows it, git commit/push.
            blocked = config.blocked_tools if config is not None else None
            options_kwargs["disallowed_tools"] = with_step_denies(blocked, config)
        if config is not None and config.permission_mode:
            # MAE-141: the SDK forwards this verbatim to `claude --permission-mode`.
            options_kwargs["permission_mode"] = to_claude_cli_mode(config.permission_mode)
        if config is not None and config.no_tools:
            # MAE-233: a pure-text call: no tools or MCP servers (and, via
            # scope_for, no settings or CLAUDE.md).
            options_kwargs["tools"] = []
            options_kwargs["strict_mcp_config"] = True
        elif config is not None and config.sealed_tools is not None:
            # MAE-158: a sealed seat: exactly these tools, no MCP servers (and,
            # via scope_for, no settings or CLAUDE.md); file tools confined to
            # the cwd (``claude --restricted``).
            options_kwargs["tools"] = list(config.sealed_tools)
            options_kwargs["strict_mcp_config"] = True
            options_kwargs["extra_args"] = {**options_kwargs["extra_args"], "restricted": None}
        elif config is not None and config.mcp_servers:
            options_kwargs["mcp_servers"] = config.mcp_servers
        if resume_session:
            options_kwargs["resume"] = resume_session
        if fork_session:
            options_kwargs["fork_session"] = fork_session

        # Merge any extra SDK-specific options the user provided.
        if config is not None and config.extra:
            for key, value in config.extra.items():
                if key not in ("skills_dirs",):
                    options_kwargs.setdefault(key, value)

        return sdk.ClaudeAgentOptions(**options_kwargs)

    @staticmethod
    def _extract_text(events: list[Any]) -> str:
        parts: list[str] = []
        for event in events:
            text = getattr(event, "text", None)
            if text:
                parts.append(str(text))
        return "\n".join(parts).strip()

    @staticmethod
    def _extract_session_id(events: list[Any]) -> str | None:
        for event in reversed(events):
            sid = getattr(event, "session_id", None)
            if sid:
                return str(sid)
        return None

    @staticmethod
    async def _emit_tool_event(event_bus: EventBus, event: Any) -> None:
        tool_name = getattr(event, "tool_name", None) or getattr(event, "name", None)
        tool_input = getattr(event, "tool_input", None) or getattr(event, "input", None)
        if tool_name:
            payload: dict[str, Any] = {"tool_name": str(tool_name)}
            if tool_input is not None:
                payload["tool_input"] = tool_input
            await event_bus.emit("tool.call", payload)
            return

        tool_result = getattr(event, "tool_result", None) or getattr(event, "output", None)
        tool_error = getattr(event, "tool_error", None) or getattr(event, "error", None)
        if tool_result is not None or tool_error is not None:
            await event_bus.emit(
                "tool.result",
                {
                    "result": tool_result,
                    "error": tool_error,
                },
            )

    async def _execute(
        self,
        prompt: str,
        config: AgentConfig | None = None,
        *,
        resume_session: str | None = None,
        fork_session: str | None = None,
        tool_guard: Callable[[str, dict[str, Any]], Coroutine[Any, Any, bool]] | None = None,
    ) -> AgentResult:
        sdk = _import_sdk()
        options = self._build_options(
            prompt,
            config,
            resume_session=resume_session,
            fork_session=fork_session,
        )

        if tool_guard is not None:
            options = self._attach_tool_guard(options, tool_guard)

        stderr_lines: list[str] = []
        if resume_session:
            options = self._capture_stderr(options, stderr_lines)

        start = time.monotonic()
        events: list[Any] = []
        event_bus = EventBus()
        try:
            async for event in sdk.query(prompt=prompt, options=options):
                events.append(event)
                await self._emit_tool_event(event_bus, event)
        except Exception as exc:
            logger.exception("Claude SDK query failed")
            # The SDK's ProcessError carries only "Command failed with exit
            # code N"; claude's reason is on stderr, captured above.
            detail = "\n".join([f"Claude SDK error: {exc}", *stderr_lines])
            error = AgentResult(
                text=detail,
                is_error=True,
                duration_ms=int((time.monotonic() - start) * 1000),
            )
            return _flag_session_not_found(error, resume_session)

        duration_ms = int((time.monotonic() - start) * 1000)
        final = self._extract_result_message(events)
        is_error = bool(final is not None and final.is_error)
        text = self._extract_text(events)
        if is_error and final is not None:
            text = "\n".join([text, *self._result_error_lines(final), *stderr_lines]).strip()
        # MAE-249: the subtype (error_max_turns) is how a turn cap shows.
        subtype = getattr(final, RESULT_SUBTYPE, None)
        if not text:
            text = error_subtype_marker(self.runtime_name, subtype, is_error) or text
        usage = getattr(final, "usage", None) or {}
        result = AgentResult(
            text=text,
            session_id=self._extract_session_id(events),
            cost_usd=getattr(final, "total_cost_usd", None),
            is_error=is_error,
            num_turns=final.num_turns if final is not None else None,
            duration_ms=duration_ms,
            input_tokens=usage.get("input_tokens"),
            output_tokens=usage.get("output_tokens"),
            tokens_used=usage.get("total_tokens"),
            metadata={"event_count": len(events)},
        )
        for key, value in (
            (RESULT_SUBTYPE, subtype),
            (STOP_REASON, getattr(final, STOP_REASON, None)),
        ):
            if value is not None:
                result.metadata[key] = value
        # MAE-226: a resumed (or forked) session reports cumulative cost.
        how = reduce_to_call(
            result,
            model_usage_rows(getattr(final, "model_usage", None)),
            resumed_from=resume_session or fork_session,
        )
        result.metadata.update(sdk_model_report(events, final, self._model_for(config), how))
        # e3 S4 (DN-e3.6): the SDK's child runs claude with this env on top of ours.
        child_env = {**os.environ, **(getattr(options, "env", None) or {})}
        project = "project" in (getattr(options, "setting_sources", None) or [])
        result.metadata[COST_BASIS_KEY] = claude_cost_basis(child_env, "", project_settings=project)
        return _flag_session_not_found(result, resume_session)

    @staticmethod
    def _capture_stderr(options: Any, sink: list[str]) -> Any:
        """Why: on a rejected resume claude prints its reason to stderr and
        exits non-zero; the SDK raises a ProcessError without that text, so
        SESSION_NOT_FOUND could never be classified (MAE-203).
        What: returns options whose stderr callback appends each line to
        ``sink`` and still echoes it to our stderr; unchanged when the caller
        set its own callback or the options type has no ``stderr`` field.
        Test: resume with a fake SDK that calls options.stderr("No conversation
        found ...") then raises -> the result is flagged SESSION_NOT_FOUND.
        """
        fields = getattr(options, "__dataclass_fields__", {})
        if "stderr" not in fields or getattr(options, "stderr", None) is not None:
            return options

        def on_stderr(line: str) -> None:
            sink.append(line.rstrip("\n"))
            sys.stderr.write(line if line.endswith("\n") else line + "\n")

        return dataclasses.replace(options, stderr=on_stderr)

    @staticmethod
    def _extract_result_message(events: list[Any]) -> Any | None:
        """Why/What: the SDK's final ResultMessage carries is_error and
        num_turns; duck-typed so test fakes need not import the SDK.
        Test: [text event, obj(is_error=True, num_turns=0)] -> that obj; [] -> None.
        """
        for event in reversed(events):
            if hasattr(event, "is_error") and hasattr(event, "num_turns"):
                return event
        return None

    @staticmethod
    def _result_error_lines(final: Any) -> list[str]:
        """Why/What: an error ResultMessage keeps its reason in ``result`` /
        ``errors`` rather than assistant text; surface both as lines.
        Test: obj(result=None, errors=["boom"]) -> ["boom"].
        """
        lines = [str(final.result)] if getattr(final, "result", None) else []
        lines.extend(str(e) for e in getattr(final, "errors", None) or [])
        return lines

    @staticmethod
    def _attach_tool_guard(
        options: Any,
        tool_guard: Callable[[str, dict[str, Any]], Coroutine[Any, Any, bool]],
    ) -> Any:
        sdk = _import_sdk()

        async def can_use_tool(
            tool_name: str,
            tool_input: dict[str, Any],
            _context: Any,
        ) -> Any:
            allowed = await tool_guard(tool_name, tool_input)
            if allowed:
                return sdk.PermissionResultAllow()
            return sdk.PermissionResultDeny(reason="blocked by Open Maestro tool guard")

        # If the SDK options object is a frozen dataclass, replace it.
        kwargs = {k: getattr(options, k) for k in options.__dataclass_fields__}
        kwargs["can_use_tool"] = can_use_tool
        return sdk.ClaudeAgentOptions(**kwargs)

    async def run(
        self,
        prompt: str,
        config: AgentConfig | None = None,
    ) -> AgentResult:
        return await self._execute(prompt, config)

    async def run_with_hooks(
        self,
        prompt: str,
        tool_guard: Callable[[str, dict[str, Any]], Coroutine[Any, Any, bool]] | None = None,
        blocked_tools: set[str] | None = None,
        config: AgentConfig | None = None,
    ) -> AgentResult:
        if tool_guard is None and blocked_tools:
            blocked = set(blocked_tools)

            async def guard(tool_name: str, _tool_input: dict[str, Any]) -> bool:
                return tool_name not in blocked

            tool_guard = guard

        return await self._execute(prompt, config, tool_guard=tool_guard)

    async def resume(
        self,
        session_id: str,
        prompt: str,
        config: AgentConfig | None = None,
    ) -> AgentResult:
        return await self._execute(prompt, config, resume_session=session_id)

    async def fork(
        self,
        session_id: str,
        prompt: str,
        config: AgentConfig | None = None,
    ) -> AgentResult:
        return await self._execute(prompt, config, fork_session=session_id)
