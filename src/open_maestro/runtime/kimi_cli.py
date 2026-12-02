"""Kimi Code CLI runtime adapter."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import sys
import time
from typing import TYPE_CHECKING, Any

from open_maestro.config.capabilities import TaskProfile
from open_maestro.config.models import ModelResolver
from open_maestro.events.bus import EventBus
from open_maestro.runtime.base import AgentConfig, AgentResult, AgentRuntime
from open_maestro.runtime.permissions import (
    is_read_only,
    read_only_unenforced_notice,
    tool_guard_unenforced_notice,
)
from open_maestro.runtime.stream_printer import bus_event_forwarder, create_printer, pump_stream

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine

    from open_maestro.runtime.base import AgentConfig
    from open_maestro.runtime.kimi_acp import KimiACPRuntime

_termios: Any | None = None
try:
    import termios

    _termios = termios
except ImportError:
    pass

logger = logging.getLogger(__name__)


def _session_not_found(text: str) -> bool:
    """Return True if *text* indicates the requested Kimi session does not exist."""
    lowered = text.lower()
    return "session" in lowered and "not found" in lowered


def _normalize_kimi_session_id(session_id: str) -> str:
    """Return a session ID in the form Kimi's ``-r`` flag expects.

    Kimi prints the resume hint as ``kimi -r session_<uuid>``, so we ensure the
    ``session_`` prefix is present even if Maestro stored a bare UUID.
    """
    session_id = session_id.strip()
    if session_id.startswith("session_"):
        return session_id
    return f"session_{session_id}"


# Set to True after the first resume failure so we stop warning the user on
# every subsequent turn.  Kimi CLI prompt-mode sessions appear to be ephemeral.
_RESUME_BROKEN: bool = False


def resume_broken() -> bool:
    """True after a resume failure disabled session resumption."""
    return _RESUME_BROKEN


class _TerminalAttrs:
    """Save and restore Unix terminal attributes around a subprocess.

    CLI tools such as ``kimi`` may put the terminal into raw mode.  If they
    exit without restoring cooked mode, subsequent ``input()`` calls in the
    parent process receive corrupted keystrokes (e.g. backspace becomes ``^C``).
    """

    def __init__(self) -> None:
        self._fd: int | None = None
        self._attrs: list[Any] | None = None

    def save(self) -> None:
        if _termios is None:
            return
        try:
            fd = sys.stdin.fileno()
            if not sys.stdin.isatty():
                return
            self._fd = fd
            self._attrs = _termios.tcgetattr(fd)
        except Exception as exc:
            logger.debug("Could not save terminal attributes: %s", exc)

    def restore(self) -> None:
        if _termios is None or self._fd is None or self._attrs is None:
            return
        try:
            _termios.tcsetattr(self._fd, _termios.TCSADRAIN, self._attrs)
        except Exception as exc:
            logger.debug("Could not restore terminal attributes: %s", exc)


class KimiCLIRuntime(AgentRuntime):
    """Execute agents via the ``kimi`` command-line tool."""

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
    def from_config(cls, config: AgentConfig) -> KimiCLIRuntime:
        """Create a Kimi CLI runtime from a vendor-neutral ``AgentConfig``."""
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
        return "kimi-cli"

    def is_available(self) -> bool:
        return shutil.which("kimi") is not None

    def _resolve_model(self, model: str | None, profile: TaskProfile | None = None) -> str | None:
        return self._resolver.resolve(model, self.runtime_name, profile=profile)

    def _build_prompt(self, user_prompt: str, system_prompt: str | None = None) -> str:
        """Kimi prompt mode has no --system-prompt, so we prepend it inline."""
        sp = system_prompt if system_prompt is not None else self._system_prompt
        if sp:
            return f"{sp}\n\n{user_prompt}"
        return user_prompt

    def _build_args(
        self,
        prompt: str,
        *,
        resume_session: str | None = None,
        output_json: bool = True,
        config: AgentConfig | None = None,
    ) -> list[str]:
        args: list[str] = ["kimi"]

        if resume_session:
            # Kimi's `kimi -r` expects the full `session_<uuid>` form; bare UUIDs
            # are reported as "Session ... not found".
            args.extend(["-r", _normalize_kimi_session_id(resume_session)])

        args.extend(["-p", prompt])

        if output_json:
            args.extend(["--output-format", "stream-json"])

        model = self._model
        if config is not None and config.model is not None:
            model = config.model
        profile = config.task_profile if config is not None else None
        resolved = self._resolve_model(model, profile=profile)
        if resolved:
            args.extend(["-m", resolved])

        if config is not None:
            if config.permission_mode == "auto":
                args.append("--auto")
            elif config.permission_mode == "yolo":
                args.append("--yolo")

            skills_dirs = (config.extra or {}).get("skills_dirs", [])
            for skills_dir in skills_dirs:
                args.extend(["--skills-dir", str(skills_dir)])

            if config.allowed_tools:
                logger.debug(
                    "kimi-cli runtime does not support --allowed-tools; "
                    "allowed tools will be enforced via system prompt only."
                )
            if config.blocked_tools:
                logger.debug(
                    "kimi-cli runtime does not support --blocked-tools; "
                    "blocked tools will be enforced via system prompt only."
                )
            if config.max_turns is not None:
                logger.debug("kimi-cli runtime does not support --max-turns; ignoring.")
            if config.mcp_servers:
                logger.debug(
                    "kimi-cli runtime does not support passing MCP servers via CLI flags; "
                    "configure MCP in the Kimi Code settings instead."
                )

        return args

    async def _invoke(
        self,
        prompt: str,
        *,
        resume_session: str | None = None,
        config: AgentConfig | None = None,
    ) -> AgentResult:
        system_prompt = self._system_prompt
        if config is not None and config.system_prompt is not None:
            system_prompt = config.system_prompt
        full_prompt = self._build_prompt(prompt, system_prompt)
        if is_read_only(config):
            # MAE-228: kimi-cli has no read-only or plan mode to enforce it.
            await EventBus().emit(
                "notice",
                {"level": "warning", "message": read_only_unenforced_notice(self.runtime_name)},
            )

        args = self._build_args(
            full_prompt,
            resume_session=resume_session,
            config=config,
        )

        start = time.monotonic()
        term_attrs = _TerminalAttrs()
        term_attrs.save()
        heartbeat = asyncio.create_task(self._working_heartbeat(start))

        stdout_printer = create_printer("kimi", use_stderr=False)
        stderr_printer = create_printer("kimi", use_stderr=True)

        try:
            process = await asyncio.create_subprocess_exec(
                *args,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=self._cwd if config is None or config.cwd is None else config.cwd,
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
                return AgentResult(
                    text="Kimi CLI subprocess timed out",
                    is_error=True,
                    duration_ms=int((time.monotonic() - start) * 1000),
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
                raise

        finally:
            heartbeat.cancel()
            try:
                await heartbeat
            except asyncio.CancelledError:
                pass
            term_attrs.restore()

        duration_ms = int((time.monotonic() - start) * 1000)
        stdout = stdout_printer.get_buffer()
        stderr = stderr_printer.get_buffer()

        if process.returncode != 0:
            logger.error("Kimi CLI failed (rc=%s): %s", process.returncode, stderr)
            return AgentResult(
                text=stderr or f"kimi exited with code {process.returncode}",
                is_error=True,
                duration_ms=duration_ms,
            )

        return self._parse_output(stdout, duration_ms=duration_ms)

    @staticmethod
    def _parse_output(raw: str, *, duration_ms: int | None = None) -> AgentResult:
        """Parse Kimi stream-json output."""
        text_parts: list[str] = []
        session_id: str | None = None
        metadata: dict[str, Any] = {}

        for line in raw.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                msg: dict[str, Any] = json.loads(line)
            except json.JSONDecodeError:
                # Non-JSON line; treat as plain text fallback
                text_parts.append(line)
                continue
            if not isinstance(msg, dict):
                # Valid JSON but not an object (bare number, array, string);
                # same plain-text fallback as malformed lines.
                text_parts.append(line)
                continue

            role = msg.get("role")
            if role == "assistant":
                content = msg.get("content")
                if content:
                    text_parts.append(str(content))
            elif role == "meta":
                if msg.get("type") == "session.resume_hint":
                    session_id = msg.get("session_id")
                    metadata["resume_command"] = msg.get("command")

        return AgentResult(
            text="\n".join(text_parts).strip(),
            session_id=session_id,
            duration_ms=duration_ms,
            metadata=metadata,
        )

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

    def _try_acp_runtime(self, config: AgentConfig | None = None) -> KimiACPRuntime | None:
        """Return a Kimi ACP runtime only when explicitly enabled.

        Auto-delegating ``kimi-cli`` to ACP has proven brittle across ACP
        versions (set_session_model removal, schema changes, "Invalid params" on
        tool calls). To keep ``kimi-cli`` stable, ACP delegation is now opt-in
        via ``MAESTRO_KIMI_ACP_DELEGATION=1``. Use the explicit ``kimi-acp``
        runtime if you need real tool interception.
        """
        if os.environ.get("MAESTRO_KIMI_ACP_DELEGATION") != "1":
            return None

        try:
            import acp as _acp  # noqa: F401
        except ImportError:
            return None
        if shutil.which("kimi") is None:
            return None

        # ACP 0.11.0+ removed session/set_model and changed several schemas.
        # Delegating to an incompatible ACP version produces "Invalid params"
        # errors during tool calls, so fall back to system-prompt guardrails.
        try:
            from importlib.metadata import version as _pkg_version

            acp_version = _pkg_version("agent-client-protocol")
            major, minor, *_ = acp_version.split(".")
            if int(major) > 0 or int(minor) >= 11:
                logger.warning(
                    "agent-client-protocol %s is not supported by the kimi-acp "
                    "runtime; set MAESTRO_KIMI_ACP_DELEGATION=0 or downgrade to "
                    "'agent-client-protocol<0.11.0'",
                    acp_version,
                )
                return None
        except Exception:
            pass

        from open_maestro.runtime.kimi_acp import KimiACPRuntime

        return KimiACPRuntime(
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

        If the Kimi Agent Client Protocol (ACP) package and ``kimi`` binary are
        available, delegate to the ACP runtime so tool calls are intercepted and
        guarded.  Otherwise *tool_guard* is NOT enforced: ``blocked_tools`` are
        only asked for in the system prompt, and a ``notice`` ("tool guard not
        enforceable on kimi-cli") is emitted to the run record (MAE-158).
        """
        acp_runtime = self._try_acp_runtime(config)
        if acp_runtime is not None and (tool_guard is not None or blocked_tools):
            logger.info("Kimi CLI runtime delegating to kimi-acp for real tool interception")
            return await acp_runtime.run_with_hooks(
                prompt,
                tool_guard=tool_guard,
                blocked_tools=blocked_tools,
                config=config,
            )

        # Fall back to system-prompt guardrails.
        if blocked_tools:
            guard = (
                "You are forbidden from using these tools under any circumstances: "
                + ", ".join(sorted(blocked_tools))
                + ". If you need one of them, stop and ask the user instead."
            )
            merged_config = self._merge_config(config, system_prompt_append=guard)
        else:
            merged_config = config

        if tool_guard is not None:
            # MAE-158: say so in the run record, not only in a debug log; a
            # caller relying on the guard (a review persona) must not assume
            # it held. Review personas are confined by their staged root.
            await EventBus().emit(
                "notice",
                {"level": "warning", "message": tool_guard_unenforced_notice(self.runtime_name)},
            )

        return await self.run(prompt, config=merged_config)

    async def resume(
        self,
        session_id: str,
        prompt: str,
        config: AgentConfig | None = None,
    ) -> AgentResult:
        global _RESUME_BROKEN
        if _RESUME_BROKEN:
            logger.debug(
                "Kimi CLI resume is disabled after a prior failure; starting a fresh session."
            )
            return await self._invoke(prompt, config=config)

        result = await self._invoke(
            prompt,
            resume_session=_normalize_kimi_session_id(session_id),
            config=config,
        )
        if result.is_error and _session_not_found(result.text):
            _RESUME_BROKEN = True
            logger.warning(
                "Kimi session '%s' could not be resumed; starting a fresh session. "
                "Future turns will use fresh sessions automatically.",
                session_id,
            )
            return await self._invoke(prompt, config=config)
        return result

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
