"""Claude Code CLI runtime adapter."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import tempfile
import time
from collections.abc import Callable, Coroutine, Iterable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

from open_maestro.config.capabilities import TaskProfile
from open_maestro.config.models import ModelResolver
from open_maestro.events.bus import EventBus
from open_maestro.runtime.base import (
    CALL_ID_KEY,
    COST_BASIS_KEY,
    MODEL_TURNS,
    RESULT_SUBTYPE,
    RUNTIME_INTERRUPTED,
    SESSION_NOT_FOUND,
    AgentConfig,
    AgentResult,
    AgentRuntime,
    error_subtype_marker,
    turn_is_pinned,
)
from open_maestro.runtime.claude_settings import ClaudeSettingsScope, scope_for
from open_maestro.runtime.claude_version import warn_if_claude_predates_pin
from open_maestro.runtime.permissions import (
    is_read_only,
    read_only_tool_flags,
    to_claude_cli_mode,
    with_step_denies,
)
from open_maestro.runtime.session_cost import SessionCostLedger, per_call_report
from open_maestro.runtime.stream_parse import (
    claude_model_usage,
    claude_partial_usage,
    model_key,
    off_pin_report,
)
from open_maestro.runtime.stream_printer import (
    StreamPrinter,
    bus_event_forwarder,
    create_printer,
    pump_stream,
)

if TYPE_CHECKING:
    from open_maestro.runtime.claude_sdk import ClaudeSDKRuntime

logger = logging.getLogger(__name__)

# Tool names accepted by the ``claude`` CLI for --allowedTools/--disallowedTools.
# Other vendor-specific names (e.g. Kimi's ApplyPatch) are filtered out and
# enforced via system-prompt guardrails instead.
_KNOWN_CLAUDE_TOOLS: set[str] = {
    # Editing tools.  We deliberately omit ``MultiEdit`` because some Claude
    # CLI builds do not expose it and warn when it appears in
    # ``--disallowedTools``.  Blocking ``Edit`` is sufficient to prevent
    # multi-file edits on those builds, and the system-prompt guard still
    # forbids ``MultiEdit`` by name.
    "Bash",
    "Glob",
    "Grep",
    "LS",
    "Read",
    "Edit",
    "Write",
    "NotebookRead",
    "NotebookEdit",
    "WebFetch",
    "TodoRead",
    "TodoWrite",
    "WebSearch",
    # MAE-217: the subagent tool and its legacy name, so blocking delegation
    # sends ``--disallowedTools Agent,Task`` (an unknown name there is ignored).
    "Agent",
    "Task",
    "CreateTerminal",
    "WriteFile",
    "exit_plan_mode",
}

_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.IGNORECASE
)

# What ``claude -p --resume <id>`` prints when it cannot resume <id>: an id it
# never saw (another runtime's, or a session from another project directory),
# or one that is not a uuid/title at all. Deliberately narrow: a looser
# "session ... not found" also matches agent output ("tmux session not found").
_SESSION_NOT_FOUND_RE = re.compile(
    r"no conversation found with session id|requires a valid session id",
    re.IGNORECASE,
)


# MAE-217: Claude Code picks a subagent's model from (1) the Agent tool's
# ``model`` argument, (2) the agent file's ``model:``, (3)
# CLAUDE_CODE_SUBAGENT_MODEL, (4) the parent's model. With
# CLAUDE_CODE_SUBAGENT_MODEL_FORCE=1 it ignores (1) and (2) (the Agent tool
# loses its ``model`` parameter), so subagents run on (3). Both are read by
# claude 2.1.292 (verified in the binary and live, see the MAE-217 PR) and
# documented at https://code.claude.com/docs/en/sub-agents.
SUBAGENT_MODEL_ENV = "CLAUDE_CODE_SUBAGENT_MODEL"
SUBAGENT_MODEL_FORCE_ENV = "CLAUDE_CODE_SUBAGENT_MODEL_FORCE"
# Claude Code's own background calls (its "small fast" model, Haiku by
# default) use this model when it is set (claude 2.1.292 ``h_()``). None was
# seen on a Sonnet-pinned ``-p`` turn running Bash; it is set only for a
# Haiku-class pin (see ``subagent_pin_env``).
SMALL_FAST_MODEL_ENV = "ANTHROPIC_SMALL_FAST_MODEL"


def subagent_pin_env(model: str | None) -> dict[str, str]:
    """Why: MAE-217 (qa-003 D-13): on a Haiku-pinned turn the operator's own
    ``~/.claude/agents`` ran on Opus and Sonnet (51% of the spend), because
    ``--model`` only sets the main loop's model.
    What: the env overrides that keep every subagent on ``model`` when the
    current turn is pinned (``turn_is_pinned``) and a model is passed; else {}.
    Claude Code's background "small fast" model is moved onto the pin only
    when the pin is Haiku-class: it is Haiku already, and pointing it at a
    larger pin would raise the cost of every background call.
    Test: inside ``pinned_turn(True)``, subagent_pin_env("claude-haiku-4-5") ==
    {SUBAGENT_MODEL_ENV: ..., SUBAGENT_MODEL_FORCE_ENV: "1",
    SMALL_FAST_MODEL_ENV: ...}; a Sonnet pin has no SMALL_FAST_MODEL_ENV;
    outside it, {}.
    """
    if not model or not turn_is_pinned():
        return {}
    env = {SUBAGENT_MODEL_ENV: model, SUBAGENT_MODEL_FORCE_ENV: "1"}
    if "haiku" in model_key(model):
        env[SMALL_FAST_MODEL_ENV] = model
    return env


#: e3 S4 (DN-e3.6, MAE-295): env settings under which the child bills an API
#: key, an auth token or a cloud account rather than a subscription login.
#: ``ANTHROPIC_AUTH_TOKEN`` must be here: the captured init frame says
#: ``apiKeySource: "none"`` for it (tests/fixtures/stream/claude-init-auth-token.ndjson).
BILLED_KEY_ENV = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")
BILLED_PROVIDER_ENV = (
    "CLAUDE_CODE_USE_BEDROCK",
    "CLAUDE_CODE_USE_VERTEX",
    "CLAUDE_CODE_USE_FOUNDRY",
)
#: ``apiKeySource`` of a subscription (claude.ai) login, as claude 2.1.292
#: reports it (tests/fixtures/stream/claude-init-login.ndjson); a key source
#: names where the key came from (``ANTHROPIC_API_KEY``, ``apiKeyHelper``, ...).
LOGIN_KEY_SOURCE = "none"
#: Values Claude Code reads as "on" for ``BILLED_PROVIDER_ENV``; ``no``,
#: ``off`` and anything else leave the provider off.
FLAG_ON = frozenset({"1", "true", "yes", "on"})


def _init_key_source(stream: str) -> str | None:
    """Why/What: the ``apiKeySource`` of the stream's ``system/init`` frame,
    or None when the stream has no init frame (or it has no such key).
    Test: tests/test_claude_cli_cost_basis.py (captured frames)."""
    for line in stream.splitlines():
        if '"init"' not in line:
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict) and event.get("subtype") == "init":
            source = event.get("apiKeySource")
            return str(source) if source is not None else None
    return None


def claude_cost_basis(
    env: Mapping[str, str], stream: str, *, project_settings: bool = False
) -> str | None:
    """Why: DN-e3.6 (MAE-295, OQ-e3-6): under a subscription login claude-cli
    still reports ``total_cost_usd``; summed as spend it overstates the bill.
    What: ``reported`` when the env the child actually got (``env``) holds an
    API key or auth token, or sets Bedrock, Vertex or Foundry on (``FLAG_ON``),
    or when the init frame's ``apiKeySource`` names a key source; else
    ``notional``, or None (unknown) when the project's own Claude Code
    settings load (``project_settings``): their ``env`` can select a billed
    provider this env does not show. A key in ``env`` wins over a frame that
    says ``none``: an auth token's frame says ``none`` too (OQ-e3-6).
    Test: tests/test_claude_cli_cost_basis.py.
    """
    if any(env.get(name, "").strip() for name in BILLED_KEY_ENV):
        return "reported"
    if any(env.get(name, "").strip().lower() in FLAG_ON for name in BILLED_PROVIDER_ENV):
        return "reported"
    source = _init_key_source(stream)
    if source is not None and source != LOGIN_KEY_SOURCE:
        return "reported"
    return None if project_settings else "notional"


def _with_model_report(
    result: AgentResult,
    printer: StreamPrinter,
    requested_model: str | None,
    resumed_from: str | None = None,
    child_env: Mapping[str, str] | None = None,
    project_settings: bool = False,
) -> AgentResult:
    """Why: MAE-217: the record must name every model the turn spent on;
    MAE-226: a resumed call reports the session's cumulative cost.
    What: reduces ``result`` to this call's cost (``per_call_report``, with
    ``resumed_from`` the ``--resume`` session id) and merges
    ``off_pin_report`` of this call's model usage (``models_seen``,
    ``off_pin_models``, ``subagent_models_unknown``) into ``result.metadata``
    with the call's ``call_id`` (``printer`` is the call's stdout printer);
    returns ``result``.
    Test: a stream whose result ``modelUsage`` lists haiku and sonnet, requested
    haiku -> metadata["off_pin_models"] == {"claude-sonnet-5-5": cost};
    tests/test_session_cost.py for resumed calls. e3 S4: also sets
    ``metadata["cost_basis"]`` (``claude_cost_basis`` of ``child_env``, the
    env the child ran with; None = it inherited ``os.environ``;
    ``project_settings``: the project's own settings loaded).
    """
    stream = printer.get_buffer()
    usage = per_call_report(result, stream, resumed_from=resumed_from)
    result.metadata.update(off_pin_report(usage, requested_model))
    result.metadata[CALL_ID_KEY] = printer.call_id
    env = os.environ if child_env is None else child_env
    result.metadata[COST_BASIS_KEY] = claude_cost_basis(
        env, stream, project_settings=project_settings
    )
    return result


def _forget_session_cost(session_id: str | None) -> None:
    """Why/What: MAE-226: a resumed call that never reached its result spent
    on the session uncounted; forget the session's baseline so the next
    resume is flagged ``usage_partial`` rather than charged for both calls.
    Callers skip it for a fork: the fork spends on its own new session, so
    the parent's baseline stays valid (whether a fork inherits the parent's
    cumulative counter is unverified; see ``runtime/session_cost.py``).
    Test: tests/test_session_cost.py test_cancelled_resume_forgets_the_baseline,
    test_cancelled_fork_keeps_the_parent_baseline.
    """
    if session_id:
        SessionCostLedger().forget(session_id)


# Interrupted-usage emits still running after a second cancel (kept referenced).
_PENDING_EMITS: set[asyncio.Task[None]] = set()


async def _emit_interrupted_usage(printer: StreamPrinter, model: str | None) -> None:
    """Why: MAE-219 (qa-003 D-15): a cancelled plan-001 spent about $1.46 and
    its record said ``tokens: null, cost: null``; MAE-217 review: a killed run
    must still name the off-pin model it spent on.
    What: emits ``runtime.interrupted`` with the tokens the partial stream
    reported (``claude_partial_usage``) and its model report (``models_seen``,
    ``off_pin_models``, ...); the cost is unknown until claude's result event,
    which never came; ``call_id`` names the call (``printer`` is its stdout
    printer). The emit is shielded, so a second cancellation while it
    is delivered does not drop it. Never raises: it runs while a cancellation
    or error is propagating, and the caller re-raises that.
    Test: tests/test_cancelled_usage.py test_killed_claude_call_reports_streamed_tokens,
    test_killed_call_names_an_off_pin_model, test_interrupted_usage_survives_a_second_cancel.
    """
    try:
        stream = printer.get_buffer()
        usage = claude_partial_usage(stream)
        payload = {
            "runtime": "claude-cli",
            "model": model,
            "input_tokens": usage["input"],
            "output_tokens": usage["output"],
            "cost": None,
            "partial": True,
            CALL_ID_KEY: printer.call_id,
            **off_pin_report(claude_model_usage(stream), model),
        }
        task = asyncio.ensure_future(EventBus().emit(RUNTIME_INTERRUPTED, payload))
        _PENDING_EMITS.add(task)
        task.add_done_callback(_PENDING_EMITS.discard)
        await asyncio.shield(task)
    except asyncio.CancelledError:
        pass  # cancelled again mid-delivery; the shielded emit still completes
    except Exception as exc:  # never mask the cancellation being propagated
        logger.debug("Could not report interrupted claude usage: %s", exc)


def is_session_not_found(text: str) -> bool:
    """Why: a resume of an unknown session fails every later turn in 0.2 s with
    no hint; the turn layer can recover only if it can tell this error apart
    (MAE-203).
    What: True when ``text`` is claude's unknown/invalid-session error.
    Test: "No conversation found with session ID: x" -> True; "API Error: 529" -> False.
    """
    return bool(text) and _SESSION_NOT_FOUND_RE.search(text) is not None


def _flag_session_not_found(result: AgentResult, session_id: str | None) -> AgentResult:
    """Why/What: marks a failed resume/fork of ``session_id`` with
    ``SESSION_NOT_FOUND`` so callers need not parse runtime text. Only when no
    model turn ran (claude rejects an unknown session before starting), so a
    retry can never repeat work the agent already did.
    Test: an is_error result saying "No conversation found" gets the key; the
    same text with num_turns=3 does not."""
    if (
        session_id
        and result.is_error
        and not result.num_turns
        and is_session_not_found(result.text)
    ):
        result.metadata[SESSION_NOT_FOUND] = session_id
    return result


def _rejected_session_id(session_id: str, exc: ValueError) -> AgentResult:
    """Why: an id claude would read as an option can never be resumed; treat it
    like an unknown session so the turn layer starts fresh instead of failing.
    What: an is_error result flagged ``SESSION_NOT_FOUND``; claude never runs.
    Test: resume("--help", ...) -> is_error with metadata[SESSION_NOT_FOUND]."""
    return AgentResult(
        text=str(exc), is_error=True, num_turns=0, metadata={SESSION_NOT_FOUND: session_id}
    )


def _normalize_claude_session_id(session_id: str | None) -> str | None:
    """Return a bare UUID/session title suitable for ``claude --resume``.

    Claude's ``--resume`` flag expects a UUID or a session title.  Some
    runtimes/versions return IDs prefixed with ``session_``; strip that prefix
    when the remainder is a UUID so the CLI can validate it.  An id starting
    with ``-`` would be parsed by claude as an option, so it raises
    ``ValueError`` instead of reaching argv.
    Test: "session_<uuid>" -> "<uuid>"; "--dangerously-skip-permissions" raises.
    """
    if not session_id:
        return session_id
    if session_id.startswith("-"):
        raise ValueError(f"invalid session id {session_id!r}: must not start with '-'")
    if session_id.startswith("session_") and _UUID_RE.match(session_id[8:]):
        return session_id[8:]
    return session_id


def _filter_claude_tool_names(tool_names: Iterable[str] | None) -> list[str]:
    """Return only the tool names that the Claude CLI recognizes.

    Input order is preserved — callers join the result into a CLI argument,
    so a set would randomize it on every process.
    """
    if not tool_names:
        return []
    valid: list[str] = []
    for name in tool_names:
        # MCP tool names (and per-server patterns like "mcp__linear__*") are
        # meaningful to the Claude CLI even though they are not built-in
        # tools; dropping them silently locked user-configured MCP servers
        # out of --allowedTools/--disallowedTools.
        # A scoped rule such as "Bash(git log:*)" is valid for a known tool
        # (MAE-228: read-only steps allow and deny Bash by pattern).
        base = name.split("(", 1)[0] if name.endswith(")") else name
        if base in _KNOWN_CLAUDE_TOOLS or name.startswith("mcp__"):
            valid.append(name)
        else:
            logger.debug(
                "Skipping blocked tool %r for claude-cli; will rely on system prompt guard",
                name,
            )
    return valid


class ClaudeCLIRuntime(AgentRuntime):
    """Execute agents via the ``claude`` command-line tool."""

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
    def from_config(cls, config: AgentConfig) -> ClaudeCLIRuntime:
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
        return "claude-cli"

    def is_available(self) -> bool:
        return shutil.which("claude") is not None

    def _resolve_model(self, model: str | None, profile: TaskProfile | None = None) -> str | None:
        return self._resolver.resolve(model, self.runtime_name, profile=profile)

    def _model_for(self, config: AgentConfig | None) -> str | None:
        """Why/What: the model id passed as ``--model`` for ``config`` (its
        model, else the runtime's, resolved with its task profile); None = none.
        Test: ClaudeCLIRuntime()._model_for(AgentConfig(model="claude-haiku"))
        == "claude-haiku-4-5-20251001"."""
        model = self._model
        if config is not None and config.model is not None:
            model = config.model
        profile = config.task_profile if config is not None else None
        return self._resolve_model(model, profile=profile)

    def _build_args(
        self,
        prompt: str,
        *,
        resume_session: str | None = None,
        fork: bool = False,
        stream_json: bool = True,
        config: AgentConfig | None = None,
        temp_files: list[str] | None = None,
    ) -> list[str]:
        # The prompt must come immediately after ``claude -p``.  Variadic
        # options such as ``--allowedTools`` will otherwise consume the prompt
        # as a tool name and Claude will complain that no input was provided.
        args: list[str] = ["claude", "-p", prompt]

        if stream_json:
            # ``stream-json`` (which requires ``--verbose`` in -p mode) emits
            # NDJSON events as they happen, so tool calls and file edits are
            # visible live instead of one silent blob at the end; the final
            # ``{"type": "result"}`` event carries the same payload the plain
            # ``json`` format returns.
            args.extend(["--output-format", "stream-json", "--verbose"])

        resolved = self._model_for(config)
        if resolved:
            args.extend(["--model", resolved])

        max_turns = self._max_turns
        if config is not None and config.max_turns is not None:
            max_turns = config.max_turns
        if max_turns is not None:
            args.extend(["--max-turns", str(max_turns)])

        if resume_session:
            args.extend(["--resume", _normalize_claude_session_id(resume_session)])
            if fork:
                args.append("--fork-session")

        system_prompt = self._system_prompt
        if config is not None and config.system_prompt is not None:
            system_prompt = config.system_prompt
        if system_prompt:
            # Write the system prompt to a temp file to avoid hitting the OS
            # argument length limit when agents embed many skills.
            sp_path = self._write_system_prompt(system_prompt)
            if sp_path:
                args.extend(["--system-prompt-file", sp_path])
                if temp_files is not None:
                    temp_files.append(sp_path)

        if config is None:
            # MAE-234/MAE-235: no agent step writes Maestro's state or commits.
            args.extend(["--disallowedTools", ",".join(with_step_denies((), None))])
        else:
            if is_read_only(config):
                # MAE-228: allowlist + deny rules enforce read-only (see
                # runtime.permissions): no bare Bash, scoped read-only Bash,
                # no MCP server wildcard, edit/delegation tools denied.
                allowed, disallowed = read_only_tool_flags(
                    _filter_claude_tool_names(dict.fromkeys(config.allowed_tools or ())),
                    _filter_claude_tool_names(set(config.blocked_tools or ())),
                    config.mcp_servers,
                )
                args.extend(["--allowedTools", ",".join(allowed)])
                args.extend(["--disallowedTools", ",".join(with_step_denies(disallowed, config))])
            else:
                self._extend_tool_args(args, config)

            if config.permission_mode:
                # MAE-141: claude rejects Maestro's names; translate them.
                args.extend(["--permission-mode", to_claude_cli_mode(config.permission_mode)])

            if config.no_tools:
                # MAE-233: no built-in tools, no MCP servers, no skills, and no
                # settings or CLAUDE.md (``scope_for``): the call can only
                # answer in text, so it cannot end on a tool call.
                args.extend(["--tools", "", "--strict-mcp-config", "--disable-slash-commands"])
            elif config.sealed_tools is not None:
                # MAE-158: exactly these built-in tools, no MCP servers, no
                # settings or CLAUDE.md (``scope_for``, as for the planner), and
                # --restricted confines the file tools to the cwd: a live
                # probe's Grep on an absolute path above the cwd ran otherwise.
                args.extend(["--tools", ",".join(config.sealed_tools), "--strict-mcp-config"])
                args.extend(["--disable-slash-commands", "--restricted"])
            elif config.mcp_servers:
                mcp_path = self._write_mcp_config(config.mcp_servers)
                if mcp_path:
                    args.extend(["--mcp-config", mcp_path])
                    if temp_files is not None:
                        temp_files.append(mcp_path)

        # MAE-241: never the operator's settings (output style, hooks, allow
        # rules); the project's CLAUDE.md still loads (runtime.claude_settings).
        args.extend(self._settings_scope(config).cli_args())
        return args

    def _cwd_for(self, config: AgentConfig | None) -> str | None:
        """Why/What: the call's working directory: the config's, else the
        runtime's; None means the parent process's cwd.
        Test: ClaudeCLIRuntime(cwd="/a")._cwd_for(AgentConfig(cwd="/b")) == "/b".
        """
        return self._cwd if config is None or config.cwd is None else config.cwd

    def _settings_scope(self, config: AgentConfig | None) -> ClaudeSettingsScope:
        """Why/What: MAE-241 settings scope for this call (see ``scope_for``).
        Test: a no_tools or sealed_tools config -> ClaudeSettingsScope() (nothing loaded).
        """
        # MAE-158: a sealed seat (review persona) loads nothing either.
        sealed = config is not None and (config.no_tools or config.sealed_tools is not None)
        return scope_for(self._cwd_for(config), no_tools=sealed)

    @staticmethod
    def _extend_tool_args(args: list[str], config: AgentConfig) -> None:
        """Why: a writer step's tool flags; split out of ``_build_args`` when
        read-only steps got their own rules (MAE-228).
        What: appends ``--allowedTools`` (caller order, plus a per-server MCP
        wildcard) and ``--disallowedTools`` (sorted: the blocked tools plus
        the MAE-234/MAE-235 step deny rules, always present) to *args*.
        Test: allowed ["Bash", "Read"] with a ``linear`` MCP server ->
        ``--allowedTools Bash,Read,mcp__linear__*``; ``--disallowedTools``
        holds ``Edit(.open-maestro/milestones.yaml)``.
        """
        if config.allowed_tools:
            # Preserve the caller's tool order (dict.fromkeys dedupes
            # deterministically); a plain set() would randomize the CLI
            # argument on every process.
            allowed = _filter_claude_tool_names(dict.fromkeys(config.allowed_tools))
            # An agent-level allowlist must not silently lock out
            # user-configured MCP servers: widen it with a per-server
            # pattern for every server maestro is passing along.  (A
            # global "mcp__*" is rejected by the CLI — patterns must
            # name the server scope.)
            if allowed and config.mcp_servers:
                servers = config.mcp_servers.get("mcpServers", config.mcp_servers)
                for server_name in servers:
                    pattern = f"mcp__{server_name}__*"
                    if pattern not in allowed:
                        allowed.append(pattern)
            args.extend(["--allowedTools", ",".join(allowed)])

        blocked = _filter_claude_tool_names(set(config.blocked_tools or ()))
        args.extend(["--disallowedTools", ",".join(with_step_denies(blocked, config))])

    @staticmethod
    def _write_system_prompt(system_prompt: str) -> str | None:
        """Write a system prompt to a temporary file for Claude CLI."""
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                suffix=".md",
                delete=False,
                encoding="utf-8",
            ) as f:
                f.write(system_prompt)
                return f.name
        except Exception as exc:
            logger.warning("Failed to write system prompt file: %s", exc)
            return None

    @staticmethod
    def _write_mcp_config(mcp_servers: dict[str, Any]) -> str | None:
        """Write MCP server config to a temporary JSON file for Claude CLI.

        The input is expected to be either a dict already containing
        ``mcpServers`` or a flat mapping of server names to their config.
        """
        try:
            if "mcpServers" in mcp_servers:
                payload = dict(mcp_servers)
            else:
                payload = {"mcpServers": dict(mcp_servers)}

            with tempfile.NamedTemporaryFile(
                mode="w",
                suffix=".json",
                delete=False,
            ) as f:
                json.dump(payload, f)
                return f.name
        except Exception as exc:
            logger.warning("Failed to write MCP config: %s", exc)
            return None

    async def _invoke(
        self,
        prompt: str,
        *,
        resume_session: str | None = None,
        fork: bool = False,
        config: AgentConfig | None = None,
    ) -> AgentResult:
        temp_files: list[str] = []
        args = self._build_args(
            prompt,
            resume_session=resume_session,
            fork=fork,
            config=config,
            temp_files=temp_files,
        )

        requested_model = self._model_for(config)
        pin_env = subagent_pin_env(requested_model)
        if pin_env:
            await asyncio.to_thread(warn_if_claude_predates_pin)
        # MAE-241: the add-dir CLAUDE.md switch; None inherits the parent
        # environment unchanged (an unpinned planner call).
        scope = self._settings_scope(config)
        extra_env = {**pin_env, **scope.env()}
        project = "project" in scope.sources  # e3 S4: cost basis unknown
        env = {**os.environ, **extra_env} if extra_env else None

        start = time.monotonic()
        heartbeat = asyncio.create_task(self._working_heartbeat(start))

        stdout_printer = create_printer("claude", use_stderr=False)
        stderr_printer = create_printer("claude", use_stderr=True)

        try:
            process = await asyncio.create_subprocess_exec(
                *args,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=self._cwd_for(config),
                env=env,
            )

            # stdout carries stream-json: forward tool activity to the EventBus
            # (MAE-112). stderr is diagnostics only and stays terminal-only.
            stdout_task = asyncio.create_task(
                pump_stream(process.stdout, stdout_printer, on_event=bus_event_forwarder())
            )
            stderr_task = asyncio.create_task(pump_stream(process.stderr, stderr_printer))

            try:
                await asyncio.wait_for(
                    asyncio.gather(stdout_task, stderr_task, process.wait()),
                    timeout=self._timeout_seconds,
                )
            except TimeoutError:
                process.kill()
                # MAE-219: the call never reached its result event; keep the
                # tokens it streamed (its cost is unknown, so usage is partial).
                partial = stdout_printer.get_buffer()
                streamed = claude_partial_usage(partial)
                timed_out = AgentResult(
                    text="Claude CLI subprocess timed out",
                    is_error=True,
                    duration_ms=int((time.monotonic() - start) * 1000),
                    input_tokens=streamed["input"],
                    output_tokens=streamed["output"],
                    metadata={"usage_partial": True},
                )
                if not fork:  # a fork spends on its own session, not the parent's
                    _forget_session_cost(resume_session)
                return _with_model_report(
                    timed_out, stdout_printer, requested_model, None, env, project
                )
            except BaseException:
                # A reader task or process.wait() failed (stream error,
                # cancellation, ...). Kill the child and let the pumps drain
                # to EOF before propagating: an orphaned CLI process would
                # keep working the task unattended — still calling the model
                # and writing files with nobody consuming its output. The
                # pumps must drain rather than be cancelled: a paused pipe
                # transport with no reader never sees EOF and never closes.
                process.kill()
                try:
                    await asyncio.wait_for(
                        asyncio.gather(
                            stdout_task,
                            stderr_task,
                            process.wait(),
                            return_exceptions=True,
                        ),
                        timeout=10,
                    )
                except BaseException:
                    pass
                # MAE-219: the call never reached its result event; report the
                # tokens it streamed so a cancelled run still shows its spend.
                if not fork:  # a fork spends on its own session, not the parent's
                    _forget_session_cost(resume_session)
                await _emit_interrupted_usage(stdout_printer, requested_model)
                raise

        finally:
            heartbeat.cancel()
            try:
                await heartbeat
            except asyncio.CancelledError:
                pass
            for path in temp_files:
                try:
                    Path(path).unlink(missing_ok=True)
                except Exception as exc:
                    logger.warning("Failed to clean up temp MCP config %s: %s", path, exc)

        duration_ms = int((time.monotonic() - start) * 1000)
        stdout = stdout_printer.get_buffer()
        stderr = stderr_printer.get_buffer()

        if process.returncode != 0:
            # Claude writes structured errors to stdout as JSON; prefer that
            # over stderr when available.
            if stdout.strip():
                parsed = self._parse_stream_output(stdout, duration_ms=duration_ms)
                if parsed.is_error or parsed.text:
                    return _with_model_report(
                        parsed, stdout_printer, requested_model, resume_session, env, project
                    )
            logger.error("Claude CLI failed (rc=%s): %s", process.returncode, stderr)
            return AgentResult(
                text=stderr or f"claude exited with code {process.returncode}",
                is_error=True,
                duration_ms=duration_ms,
                metadata={CALL_ID_KEY: stdout_printer.call_id},
            )

        parsed = self._parse_stream_output(stdout, duration_ms=duration_ms)
        return _with_model_report(
            parsed, stdout_printer, requested_model, resume_session, env, project
        )

    @staticmethod
    def _result_from_dict(data: dict[str, Any], *, duration_ms: int | None = None) -> AgentResult:
        """Build an AgentResult from a parsed result payload.

        MAE-249: ``subtype``/``terminal_reason``/``stop_reason`` stay on
        ``metadata``; a turn-capped result (``error_max_turns``, null
        ``result``) gets ``[claude-cli: error_max_turns]`` as its text.
        """
        raw = data.get("result")
        if raw is None:
            raw = data.get("text")
        text = "" if raw is None else str(raw)
        is_error = bool(data.get("is_error", False))
        if not text.strip():
            text = error_subtype_marker("claude-cli", data.get(RESULT_SUBTYPE), is_error) or text
        usage = data.get("usage") or {}
        return AgentResult(
            text=text,
            session_id=data.get("session_id"),
            cost_usd=data.get("cost_usd") or data.get("total_cost_usd"),
            num_turns=data.get("num_turns"),
            duration_ms=duration_ms,
            input_tokens=usage.get("input_tokens") if usage else None,
            output_tokens=usage.get("output_tokens") if usage else None,
            tokens_used=usage.get("total_tokens") if usage else None,
            is_error=is_error,
            metadata={
                k: v
                for k, v in data.items()
                if k
                not in {
                    "result",
                    "text",
                    "session_id",
                    "cost_usd",
                    "total_cost_usd",
                    "num_turns",
                    "is_error",
                    "usage",
                    # stream-json result-event extras (MAE-249 keeps
                    # subtype, terminal_reason and stop_reason)
                    "uuid",
                    "modelUsage",
                    "fast_mode_state",
                    "permission_denials",
                    "duration_api_ms",
                    "time_to_request_ms",
                    "ttft_ms",
                    "ttft_stream_ms",
                    "api_error_status",
                }
            },
        )

    @staticmethod
    def _parse_stream_output(raw: str, *, duration_ms: int | None = None) -> AgentResult:
        """Parse Claude ``--output-format stream-json`` (NDJSON) output.

        The stream ends with a ``{"type": "result"}`` event carrying the same
        payload the plain json format returns in whole; earlier lines are
        assistant/user/system events that the stream printer has already
        rendered live. MAE-251: ``metadata[MODEL_TURNS]`` = distinct assistant
        message ids, the unit ``--max-turns`` caps; claude-cli's own
        ``num_turns`` also counts each tool result, so parallel tool calls
        push it past the cap (tests/test_claude_cli_turn_cap.py).
        """
        result_event: dict[str, Any] | None = None
        texts: list[str] = []
        # MAE-251: one id per model response; parallel tool calls share it.
        response_ids: set[str] = set()
        for line in raw.splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            try:
                event = json.loads(stripped)
            except json.JSONDecodeError:
                continue
            if not isinstance(event, dict):
                continue
            etype = event.get("type")
            if etype == "result":
                result_event = event
            elif etype == "assistant":
                message = event.get("message", {})
                if message.get("id"):
                    response_ids.add(str(message["id"]))
                for block in message.get("content") or []:
                    if isinstance(block, dict) and block.get("type") == "text":
                        texts.append(str(block.get("text", "")))
        if result_event is not None:
            data = dict(result_event)
            data.pop("type", None)
            parsed = ClaudeCLIRuntime._result_from_dict(data, duration_ms=duration_ms)
            if response_ids:
                parsed.metadata[MODEL_TURNS] = len(response_ids)
            return parsed
        if texts:
            # No result event (truncated stream): recover the assistant text.
            return AgentResult(
                text="\n".join(t for t in texts if t).strip(), duration_ms=duration_ms
            )
        return ClaudeCLIRuntime._parse_output(raw, duration_ms=duration_ms)

    @staticmethod
    def _parse_output(raw: str, *, duration_ms: int | None = None) -> AgentResult:
        """Parse Claude --output-format json output."""
        try:
            data: Any = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            return AgentResult(text=raw.strip(), duration_ms=duration_ms)
        if not isinstance(data, dict):
            return AgentResult(text=raw.strip(), duration_ms=duration_ms)
        return ClaudeCLIRuntime._result_from_dict(data, duration_ms=duration_ms)

    @staticmethod
    async def _working_heartbeat(start: float, interval: float = 5.0) -> None:
        """Emit periodic runtime.working events while the CLI subprocess runs."""
        bus = EventBus()
        while True:
            await asyncio.sleep(interval)
            duration_ms = int((time.monotonic() - start) * 1000)
            await bus.emit("runtime.working", {"duration_ms": duration_ms})

    async def run(
        self,
        prompt: str,
        config: AgentConfig | None = None,
    ) -> AgentResult:
        return await self._invoke(prompt, config=config)

    def _try_sdk_runtime(self, config: AgentConfig | None = None) -> ClaudeSDKRuntime | None:
        """Return a Claude SDK runtime if the Agent SDK is installed and configured.

        The CLI runtime delegates ``run_with_hooks`` to the SDK runtime so that
        tool calls can be intercepted without forcing the user to switch runtimes.
        """
        try:
            import claude_agent_sdk as _sdk  # noqa: F401
        except ImportError:
            return None
        # The SDK ultimately needs an Anthropic API key to actually run.
        if not os.environ.get("ANTHROPIC_API_KEY"):
            return None
        from open_maestro.runtime.claude_sdk import ClaudeSDKRuntime

        return ClaudeSDKRuntime(
            system_prompt=self._system_prompt,
            model=self._model,
            cwd=self._cwd if config is None or config.cwd is None else config.cwd,
            max_turns=self._max_turns,
            timeout_seconds=self._timeout_seconds,
            extra=self._extra,
        )

    async def run_with_hooks(
        self,
        prompt: str,
        tool_guard: Callable[[str, dict[str, Any]], Coroutine[Any, Any, bool]] | None = None,
        blocked_tools: set[str] | None = None,
        config: AgentConfig | None = None,
    ) -> AgentResult:
        """Execute with optional tool interception.

        If the Claude Agent SDK is installed, delegate to it so individual tool
        calls are guarded.  Otherwise fall back to system-prompt guardrails.
        """
        sdk_runtime = self._try_sdk_runtime(config)
        if sdk_runtime is not None and (tool_guard is not None or blocked_tools):
            logger.info("Claude CLI runtime delegating to claude-sdk for real tool interception")
            return await sdk_runtime.run_with_hooks(
                prompt,
                tool_guard=tool_guard,
                blocked_tools=blocked_tools,
                config=config,
            )

        # Fall back to system-prompt guardrails.
        if tool_guard is not None:
            logger.debug(
                "Claude CLI runtime cannot apply async tool_guard; "
                "relying on system-prompt guardrails"
            )
        if blocked_tools:
            guard = (
                "You are forbidden from using these tools under any circumstances: "
                + ", ".join(sorted(blocked_tools))
                + "."
            )
            merged = self._merge_config(config, system_prompt_append=guard)
            return await self.run(prompt, config=merged)
        return await self.run(prompt, config=config)

    async def resume(
        self,
        session_id: str,
        prompt: str,
        config: AgentConfig | None = None,
    ) -> AgentResult:
        try:
            sid = _normalize_claude_session_id(session_id)
        except ValueError as exc:
            return _rejected_session_id(session_id, exc)
        result = await self._invoke(prompt, resume_session=sid, config=config)
        return _flag_session_not_found(result, sid)

    async def fork(
        self,
        session_id: str,
        prompt: str,
        config: AgentConfig | None = None,
    ) -> AgentResult:
        try:
            sid = _normalize_claude_session_id(session_id)
        except ValueError as exc:
            return _rejected_session_id(session_id, exc)
        result = await self._invoke(prompt, resume_session=sid, fork=True, config=config)
        return _flag_session_not_found(result, sid)

    def _merge_config(
        self,
        config: AgentConfig | None,
        *,
        system_prompt_append: str,
    ) -> AgentConfig:
        base_sp = self._system_prompt or ""
        if config is not None and config.system_prompt is not None:
            base_sp = config.system_prompt

        new_sp = f"{base_sp}\n\n{system_prompt_append}" if base_sp else system_prompt_append

        if config is None:
            return AgentConfig(system_prompt=new_sp)

        from dataclasses import replace

        return replace(config, system_prompt=new_sp)
