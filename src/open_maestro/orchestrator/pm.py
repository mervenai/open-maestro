"""Simple Project Manager orchestrator.

The PM receives a user task, recalls relevant project context, optionally
searches the codebase, selects a specialist agent, and delegates execution
through a vendor-neutral ``AgentRuntime``.
"""

from __future__ import annotations

import functools
import logging
import os
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, ParamSpec, TypeVar

from open_maestro.agents.definition import AgentDefinition
from open_maestro.agents.registry import (
    AgentRegistry,
    _agent_can_mutate,
    _agent_is_read_only,
    _current_task,
    _task_requests_write,
    _task_requires_writing,
)
from open_maestro.config.capabilities import (
    CapabilityRegistry,
    CostLevel,
    TaskProfile,
    TaskProfiler,
    _score_model,
)
from open_maestro.config.models import ModelResolver
from open_maestro.context.budget import ContextBudget
from open_maestro.context.monitor import ContextMonitor, ContextSnapshot
from open_maestro.events.bus import EventBus
from open_maestro.milestones import format_dossier_context, format_prompt_context
from open_maestro.orchestrator import critic as critic_mod
from open_maestro.orchestrator.chain import (
    ARTIFACT_CRITIC_ROW,
    PLANNER_ROW,
    ChainExecutor,
    ChainPlanner,
    RuntimePin,
    apply_step_totals,
    call_usage,
    fold_passes,
    is_direct_action,
    pass_result,
    step_record,
    usage_row,
)
from open_maestro.orchestrator.gate_hook import CriticGateHook, GateCounter
from open_maestro.orchestrator.load import (
    LoadLevel,
    apply_source_load,
    estimate_source_load,
)
from open_maestro.orchestrator.swarm import SwarmExecutor, SwarmPlanner
from open_maestro.runtime import quota as quota_mod
from open_maestro.runtime.availability import is_model_available
from open_maestro.runtime.base import (
    SESSION_NOT_FOUND,
    AgentConfig,
    AgentResult,
    AgentRuntime,
    pinned_turn,
)
from open_maestro.runtime.factory import create_runtime, select_runtime_for_task
from open_maestro.runtime.latency import record_result
from open_maestro.runtime.permissions import is_read_only, with_state_dir_notice
from open_maestro.runtime.session_cost import BASELINE_UNKNOWN_NOTICE, COST_BASELINE_UNKNOWN
from open_maestro.security import clones as clone_guard_mod
from open_maestro.security.policy import (
    _MUTATING_TOOLS,
    SUBAGENT_TOOLS,
    PermissionPolicy,
    evaluate,
    step_permission_mode,
    subagent_block,
)
from open_maestro.session.store import SessionRecord, SessionStore
from open_maestro.todos.store import TodoStore
from open_maestro.turns.critic_gates import CRITIC_GATE_EVENT

if TYPE_CHECKING:
    from open_maestro.memory import MemoryClient
    from open_maestro.orchestrator.router import LLMTaskRouter
    from open_maestro.search.vector_client import VectorSearchClient

logger = logging.getLogger(__name__)

_RUNTIME_VENDOR_LABELS: dict[str, str] = {
    "kimi-cli": "Kimi",
    "kimi-acp": "Kimi",
    "claude-cli": "Anthropic Claude",
    "claude-sdk": "Anthropic Claude",
    "openai-sdk": "OpenAI / OpenAI-compatible",
}


def _project_relative(path: Path | None) -> str | None:
    """Why: a gate's ``review_path`` is shown in the console, which knows the
    project root; an absolute path would leak the operator's home directory.
    What: ``path`` relative to the working directory (the project root), else
    as given; None stays None.
    Test: _project_relative(Path.cwd() / "docs/r.md") == "docs/r.md".
    """
    if path is None:
        return None
    try:
        return str(Path(path).resolve().relative_to(Path.cwd().resolve()))
    except ValueError:
        return str(path)


def _orchestration_kind(result: AgentResult) -> str | None:
    """Why: chain/swarm results stitch several runtime sessions together; their
    session id is not resumable as the turn runtime's conversation (MAE-203).
    What: "chain" or "swarm" from the executor's metadata flag, else None.
    Test: AgentResult("x", metadata={"swarm": True}) -> "swarm".
    """
    for kind in ("chain", "swarm"):
        if result.metadata.get(kind):
            return kind
    return None


#: Metadata key: a handoff writer's own usage (MAE-225; see ``_session_view``).
_SESSION_USAGE = "session_usage"


def _session_view(result: AgentResult) -> AgentResult:
    """Why: MAE-225: a handoff's totals now include the read-only agent's call,
    which ran in another (resumed) session; the context budget tracks the
    session the conversation continues in, the writer's.
    What: ``result`` with tokens and cost replaced by ``metadata["session_usage"]``
    when present; otherwise ``result`` itself.
    Test: tests/test_interactive_golden.py (sessions.yaml unchanged by MAE-225).
    """
    own = result.metadata.get(_SESSION_USAGE)
    if not isinstance(own, dict):
        return result
    return replace(
        result,
        input_tokens=own.get("input"),
        output_tokens=own.get("output"),
        cost_usd=own.get("cost"),
    )


def _handoff_wanted(prompt: str, *, agent_pinned: bool) -> bool:
    """Why: MAE-225 narrowed the read-only -> writer handoff to explicit write
    requests (``_task_requests_write``); a pinned read-only agent (a playbook
    ``agent_hint``) that misses one would be back to D-2/D-14 (artifact never
    written).
    What: True for a write request; for a pinned agent, also when the older,
    broader ``_task_requires_writing`` finds a write keyword in the current
    task (safety net; a bare file name does not count, or D-19's question
    about a ``.md`` file would run two agents again).
    Test: tests/test_handoff_cost.py test_pinned_read_only_agent_keeps_the_safety_net.
    """
    if _task_requests_write(prompt):
        return True
    return agent_pinned and _task_requires_writing(_current_task(prompt), file_mentions=False)


_P = ParamSpec("_P")
_R = TypeVar("_R")


def _scoped_to_pin(fn: Callable[_P, Awaitable[_R]]) -> Callable[_P, Awaitable[_R]]:
    """Why: MAE-217: runtimes must know a turn is pinned (``pin_runtime``) to
    keep nested calls Maestro cannot see (Claude Code subagents) on the pin.
    What: runs ``fn`` inside ``pinned_turn(pin_runtime)``.
    Test: a runtime called from ``pm.handle(..., pin_runtime=True)`` sees
    ``turn_is_pinned()`` True; with ``pin_runtime=False`` it sees False.
    """

    @functools.wraps(fn)
    async def wrapper(*args: _P.args, **kwargs: _P.kwargs) -> _R:
        # Reads ``pin_runtime`` from kwargs only: a positional pin_runtime
        # would be missed, so the wrapped methods must keep it keyword-only.
        with pinned_turn(bool(kwargs.get("pin_runtime", False))):
            return await fn(*args, **kwargs)

    return wrapper


def _vendor_label(runtime_name: str) -> str:
    return _RUNTIME_VENDOR_LABELS.get(runtime_name, runtime_name)


_SOLE_AGENT_DIRECTIVE = """\
---
Sole-agent directive: you are the only agent executing this task. There is no
lead agent and no merge step in this run. Do not role-play a read-only worker
and do not hand off writes to another agent — complete the task yourself,
including writing every artifact the task asks for. If you produce content that
belongs in a file, write the file in this turn.
"""


def _with_sole_agent_directive(prompt: str) -> str:
    """Append the sole-agent directive for single-agent (non-chain/swarm) runs.

    Prior swarm worker outputs ("read-only task, as assigned … handing off to
    the lead agent") can prime a model to replay that role on a single-agent
    turn, where no lead exists and the artifact never gets written. The
    directive asserts the opposite framing. Chain/swarm runs are excluded —
    their workers genuinely are read-only with a lead merge.
    """
    if _SOLE_AGENT_DIRECTIVE in prompt:
        return prompt
    return prompt.rstrip("\n") + "\n\n" + _SOLE_AGENT_DIRECTIVE


_READ_ONLY_NOTICE = """\
Read-only turn: file writes and shell commands are blocked for this turn
(permission mode `plan` plus `--disallowedTools Edit,Write`). Do not attempt to
create or edit files, notebooks or other artifacts, and do not run shell
commands. This overrides any instruction to write, place or save artifacts:
report your findings in your response instead."""


def _is_read_only_turn(read_only: bool, permission_mode: str | None) -> bool:
    """Why: MAE-146 — both entry points to a read-only turn must get the notice.
    What: True for a ``read_only`` playbook prompt or ``--permission-mode read-only``.
    Test: ``(True, None)`` and ``(False, "read-only")`` are True; ``(False, "allow")`` False.
    """
    return read_only or permission_mode == "read-only"


def _with_read_only_notice(system_prompt: str | None) -> str:
    """Why: MAE-146 — a read-only agent that is not told writes are blocked burns
    the turn attempting artifacts the runtime refuses.
    What: Appends the read-only notice to *system_prompt* (idempotent).
    Test: The result contains ``_READ_ONLY_NOTICE`` once, even when applied twice.
    """
    base = system_prompt or ""
    if _READ_ONLY_NOTICE in base:
        return base
    return f"{base}\n\n{_READ_ONLY_NOTICE}".strip()


@dataclass
class OrchestrationContext:
    """Context assembled for a delegated task."""

    original_prompt: str
    memories: list[str] = field(default_factory=list)
    code_results: list[dict[str, Any]] = field(default_factory=list)
    selected_agent: AgentDefinition | None = None
    enriched_prompt: str = ""
    source_load: Any | None = None
    executed_as_chain: bool = False
    read_only: bool = False
    #: The caller named the agent (``agent_id``), e.g. a playbook agent_hint.
    agent_pinned: bool = False


_MAX_QUOTA_FALLBACKS = 3

# MSTRO-113: how much of a turn's final text is persisted for handoff to a
# follow-up turn.  Sized to keep the "Recommendations / Next steps" tail that
# execution-style follow-ups ("ok, proceed with the next steps") refer to.
_LAST_OUTPUT_CAP = 6000


class ProjectManager:
    """Minimal vendor-agnostic PM orchestrator."""

    def __init__(
        self,
        runtime: AgentRuntime,
        registry: AgentRegistry,
        memory: MemoryClient | None = None,
        search: VectorSearchClient | None = None,
        router: LLMTaskRouter | None = None,
        session_store: SessionStore | None = None,
        context_budget: ContextBudget | None = None,
        event_bus: EventBus | None = None,
        critic_gate: bool = True,
        critic_gate_hook: CriticGateHook | None = None,
    ):
        self.runtime = runtime
        self.registry = registry
        self.memory = memory
        self.search = search
        self.router = router
        self.session_store = session_store or SessionStore()
        self.context_budget = context_budget or ContextBudget()
        self.context_monitor = ContextMonitor(budget=self.context_budget)
        self.event_bus = event_bus or EventBus()
        #: Sessions this turn already noticed as "cost baseline unknown" (MAE-226).
        self._baseline_notices: set[str] = set()
        env_flag = os.environ.get("MAESTRO_CRITIC_GATE", "").strip().lower()
        self.critic_gate = critic_gate and env_flag not in {"off", "0", "false", "no"}
        # e2 B1.4 (DN-e2-1/3): ``--critic-blocking``'s hook, handed to every
        # ChainExecutor; None = chains never pause.
        self.critic_gate_hook = critic_gate_hook
        # R3 / D-B: the run's gate numbers, shared by every critic path and by
        # every executor this run builds (quota re-runs, dead-session retries).
        self.gate_counter = GateCounter()

    @_scoped_to_pin
    async def handle(
        self,
        prompt: str,
        *,
        agent_id: str | None = None,
        use_memory: bool = True,
        use_search: bool = False,
        search_query: str | None = None,
        task_profile: TaskProfile | None = None,
        model: str | None = None,
        allowed_tools: list[str] | None = None,
        blocked_tools: list[str] | None = None,
        read_only: bool = False,
        permission_mode: str | None = None,
        deny_dangerous: bool = False,
        max_turns: int | None = None,
        mcp_servers: dict[str, Any] | None = None,
        session_id: str | None = None,
        resume: bool = False,
        fork: bool = False,
        dry_run: bool = False,
        chain: bool = False,
        swarm: bool = True,
        runtime_config: AgentConfig | None = None,
        prefer_local: bool = False,
        pin_runtime: bool = False,
    ) -> AgentResult:
        """Handle a user task by delegating to the best specialist agent.

        ``pin_runtime`` (MAE-191): the caller pinned this turn's runtime
        (``self.runtime``) and/or ``model``; chain steps, critic passes and
        swarm workers then run there instead of on per-agent selections.
        """
        profile = task_profile or TaskProfiler.from_prompt(prompt)
        ctx = OrchestrationContext(original_prompt=prompt)
        self._baseline_notices = set()

        # Seed context monitor from a previous session when resuming or forking.
        if session_id and (resume or fork):
            self._seed_context_from_session(session_id)
            if chain:
                # MAE-227: a resumed/forked turn runs one agent in that session
                # (TurnService starts chained turns fresh); never silently.
                verb = "resuming" if resume else "forking"
                await self.event_bus.emit(
                    "notice",
                    {
                        "level": "warning",
                        "message": (
                            f"chain skipped: {verb} session {session_id}; "
                            "reset the session to chain"
                        ),
                    },
                )

        await self.event_bus.emit(
            "task.received",
            {"prompt": prompt, "agent_id": agent_id, "runtime": self.runtime.runtime_name},
        )

        # 1. Recall project memory
        if use_memory and self.memory is not None:
            try:
                ctx.memories = await self.memory.recall(prompt)
                logger.debug("Recalled %s memories", len(ctx.memories))
                await self.event_bus.emit(
                    "memory.recalled",
                    {"count": len(ctx.memories)},
                )
            except Exception as exc:
                logger.warning("Memory recall failed: %s", exc)

        # 2. Search codebase if requested
        if use_search and self.search is not None:
            query = search_query or prompt
            try:
                ctx.code_results = await self.search.search_code(query)
                logger.debug("Code search returned %s results", len(ctx.code_results))
                await self.event_bus.emit(
                    "search.completed",
                    {"count": len(ctx.code_results)},
                )
            except Exception as exc:
                logger.warning("Code search failed: %s", exc)

        # 2.5 Re-measure source load now that the memory count is known and
        #     raise the profile requirements accordingly. apply_source_load
        #     is idempotent (it only ever raises), so this is safe when the
        #     interactive layer already applied an artifact/repo estimate.
        load = estimate_source_load(prompt, Path.cwd(), memories=len(ctx.memories))
        profile = apply_source_load(profile, load)
        ctx.source_load = load
        if load.level != LoadLevel.LOW:
            await self.event_bus.emit(
                "source.load",
                {
                    "level": load.level.value,
                    "artifacts": load.artifacts,
                    "repos": load.repos,
                    "memories": load.memories,
                },
            )

        # 3. Select agent
        if agent_id:
            ctx.selected_agent = self.registry.get(agent_id)
            ctx.agent_pinned = True
        elif self.router is not None:
            try:
                ctx.selected_agent = await self.router.select(
                    prompt, self.registry, task_profile=profile
                )
            except Exception as exc:
                logger.warning("LLM routing failed: %s", exc)
                candidates = self.registry.select(_current_task(ctx.original_prompt))
                ctx.selected_agent = candidates[0] if candidates else None
        else:
            # Score this turn's request, not an injected transcript.
            candidates = self.registry.select(_current_task(ctx.original_prompt))
            ctx.selected_agent = candidates[0] if candidates else None

        if ctx.selected_agent is None:
            return AgentResult(
                text="No suitable agent found for this task.",
                is_error=True,
            )

        await self.event_bus.emit(
            "agent.selected",
            {
                "agent_id": ctx.selected_agent.id,
                "role": ctx.selected_agent.role,
                "model": ctx.selected_agent.model,
            },
        )

        # 4. Merge agent capability requirements into the task profile so model
        #    selection respects what the agent actually needs.
        if ctx.selected_agent.required_capabilities is not None:
            profile = ctx.selected_agent.required_capabilities.merge_into_profile(profile)

        # MSTRO-109: read-only playbook prompts (analysis/pre-dev turns) must
        # not mutate code repos. Merge the policy's mutating tools into the
        # blocked set so every runtime path (single, chain, swarm) enforces
        # it; the guard text then also lands in the system prompt.
        ctx.read_only = _is_read_only_turn(read_only, permission_mode)
        if read_only:
            merged_blocked = set(blocked_tools or ())
            merged_blocked.update(_MUTATING_TOOLS)
            # MAE-217: nor may it delegate to a (writing) subagent.
            merged_blocked.update(SUBAGENT_TOOLS)
            blocked_tools = sorted(merged_blocked)
            # MAE-228: every step of the turn (single, chain, swarm) runs in
            # the runtime's read-only mode.
            permission_mode = "read-only"

        # MSTRO-109: during pre-implementation milestones, snapshot nested
        # code-repo clones before the turn and revert any new tracked
        # modifications afterwards (swarm workers once wrote into clone JSON
        # files during design-blueprint). Skipped for dry runs.
        clone_repos: list[Path] = []
        clone_snapshots: dict[Path, set[str]] | None = None
        if not dry_run and clone_guard_mod.clone_guard_active(Path.cwd()):
            clone_repos = clone_guard_mod.find_clone_repos(Path.cwd())
            if clone_repos:
                clone_snapshots = clone_guard_mod.snapshot_clones(clone_repos)

        # 5-9. Execute once, then degrade gracefully: when a model's quota is
        #     exhausted mid-task, remember it on the session circuit breaker
        #     and re-run with the next capable model instead of dead-ending
        #     the turn.
        exec_kwargs: dict[str, Any] = dict(
            allowed_tools=allowed_tools,
            blocked_tools=blocked_tools,
            permission_mode=permission_mode,
            deny_dangerous=deny_dangerous,
            max_turns=max_turns,
            mcp_servers=mcp_servers,
            session_id=session_id,
            resume=resume,
            fork=fork,
            dry_run=dry_run,
            chain=chain,
            swarm=swarm,
            runtime_config=runtime_config,
            prefer_local=prefer_local,
            pin_runtime=pin_runtime,
        )
        result, config, resolved_model = await self._execute_once(
            ctx,
            profile,
            prompt=prompt,
            model=model,
            resolved_model=None,
            **exec_kwargs,
        )

        attempts = 0
        swapped_from: str | None = None
        while (
            result.is_error
            and result.metadata.get("quota_exhausted")
            and attempts < _MAX_QUOTA_FALLBACKS
        ):
            reason = str(result.metadata["quota_exhausted"])
            failed_model = result.metadata.get("quota_exhausted_model") or resolved_model
            quota_mod.mark_exhausted(failed_model)
            exclude = quota_mod.exhausted()
            if pin_runtime:
                # MAE-191: a pinned turn never changes provider; only another
                # model on the pinned runtime may take over.
                new_runtime, new_model = self._select_pinned_fallback(profile, exclude)
            else:
                new_runtime, new_model = self._select_fallback(
                    profile, exclude, prefer_local, failed_model
                )
            await self.event_bus.emit(
                "model.quota_exhausted",
                {
                    "model": failed_model,
                    "runtime": self.runtime.runtime_name,
                    "reason": reason,
                    "fallback": new_model,
                },
            )
            if not new_runtime or not new_model:
                break
            if pin_runtime and swapped_from is None:
                # One notice per turn: the pinned model was swapped (same runtime).
                await self.event_bus.emit(
                    "notice",
                    {
                        "level": "warning",
                        "message": (
                            f"Pinned model {failed_model} is out of quota ({reason}); "
                            f"continuing on {new_runtime}/{new_model} (same runtime)."
                        ),
                    },
                )
            swapped_from = swapped_from or failed_model
            if new_runtime != self.runtime.runtime_name:
                self.runtime = create_runtime(new_runtime, config=runtime_config)
            logger.info(
                "Quota exhausted on %s (%s); falling back to %s via %s",
                failed_model,
                reason,
                new_model,
                new_runtime,
            )
            # The selected model just died: force the fallback choice for the
            # retry. A pinned model stays pinned, now to its same-runtime
            # replacement, so chain steps and critics follow it.
            model = new_model if pin_runtime and model is not None else None
            resolved_model = new_model
            attempts += 1
            result, config, resolved_model = await self._execute_once(
                ctx,
                profile,
                prompt=prompt,
                model=model,
                resolved_model=resolved_model,
                **exec_kwargs,
            )

        if swapped_from is not None:
            # MAE-191/200: the record and outcome must show what actually ran.
            result.metadata["model_fallback"] = {
                "from": swapped_from,
                "runtime": self.runtime.runtime_name,
                "model": resolved_model,
            }

        if result.is_error and result.metadata.get("quota_exhausted"):
            # The loop exited with the task still failing on quota: either no
            # alternative model could take it or the fallback budget ran out.
            failed_model = result.metadata.get("quota_exhausted_model") or resolved_model
            reason = str(result.metadata["quota_exhausted"])
            if pin_runtime:
                error = (
                    f"pinned runtime '{self.runtime.runtime_name}' has no usable model: "
                    f"{failed_model} quota exhausted ({reason})"
                )
                result.metadata["error"] = error
                result.text = (
                    f"⚠ {error}. Top up the balance or pick another runtime explicitly."
                    f"\n\n{result.text}"
                )
            else:
                result.text = (
                    f"⚠ Model '{failed_model}' quota exhausted "
                    f"({reason}); "
                    "no alternative model available. Top up the balance or "
                    "use /model to pick one explicitly."
                    f"\n\n{result.text}"
                )

        # MSTRO-109: the agent (and any critic passes) have run; revert any
        # new tracked modifications in cloned repos made during this turn.
        if clone_snapshots is not None:
            for clone, files in clone_guard_mod.restore_modified_clones(
                clone_repos, clone_snapshots
            ):
                shown = ", ".join(files[:10]) + (" ..." if len(files) > 10 else "")
                warning = (
                    f"Clone guard: '{clone.name}' was modified during this "
                    f"analysis turn; reverted {len(files)} file(s): {shown}"
                )
                logger.warning("%s", warning)
                result.text += f"\n\n---\n⚠️ {warning}"

        # 10. Credit the vendor and model used for this turn.
        if not dry_run and not result.is_error and not ctx.executed_as_chain:
            result.text += (
                f"\n\n---\n"
                f"Vendor: {_vendor_label(self.runtime.runtime_name)}\n"
                f"Model: {config.model or 'unspecified'}\n"
                f"Runtime: {self.runtime.runtime_name}"
            )

        # 10. Monitor context pressure and persist session state.
        threshold: str | None = None
        if not dry_run:
            threshold = self.context_monitor.update(_session_view(result))
            if threshold == "warning":
                logger.warning(
                    "Context usage passed warning threshold: %s tokens",
                    self.context_monitor.snapshot.tokens_used,
                )
            elif threshold == "critical":
                logger.warning(
                    "Context usage passed critical threshold: %s tokens",
                    self.context_monitor.snapshot.tokens_used,
                )

            if threshold:
                await self.event_bus.emit(
                    "context.threshold",
                    {
                        "threshold": threshold,
                        "tokens_used": self.context_monitor.snapshot.tokens_used,
                        "max_context_tokens": self.context_budget.max_context_tokens,
                    },
                )

            if not result.metadata.get(SESSION_NOT_FOUND):
                # MAE-203: re-saving an unknown session would make it the
                # latest record, which the REPL restores and resumes again.
                await self._persist_session(
                    prompt=prompt,
                    session_id=session_id,
                    resume=resume,
                    fork=fork,
                    agent=ctx.selected_agent,
                    config=config,
                    result=result,
                )
                await self.event_bus.emit(
                    "session.saved",
                    {
                        "session_id": result.session_id or session_id,
                        "agent_id": ctx.selected_agent.id,
                    },
                )

            if threshold == "critical":
                # Never discard the user's answer: the resume log is a
                # handoff artifact, not the response. Write it to disk and
                # surface a short warning alongside the real result.
                resume_log = self.context_monitor.build_resume_log(
                    ctx,
                    original_prompt=prompt,
                    result_text=result.text,
                )
                log_path = Path.cwd() / ".open-maestro" / "resume-log.md"
                try:
                    log_path.parent.mkdir(parents=True, exist_ok=True)
                    log_path.write_text(resume_log, encoding="utf-8")
                except OSError as exc:
                    logger.warning("Failed to write resume log: %s", exc)
                    log_path = None
                result.text += (
                    f"\n\n---\n⚠️ Context budget critical: "
                    f"{self.context_monitor.snapshot.tokens_used} tokens used "
                    f"this session (budget "
                    f"{self.context_budget.max_context_tokens}). "
                    "Consider /reset or a fresh session for the next task."
                )
                if log_path is not None:
                    result.text += f" Resume log written to {log_path}."
                result.metadata["context_threshold"] = "critical"
                result.metadata["context_snapshot"] = vars(self.context_monitor.snapshot)
                return result

        return result

    async def _execute_once(
        self,
        ctx: OrchestrationContext,
        profile: TaskProfile,
        *,
        prompt: str,
        model: str | None,
        resolved_model: str | None,
        allowed_tools: list[str] | None,
        blocked_tools: list[str] | None,
        permission_mode: str | None,
        deny_dangerous: bool,
        max_turns: int | None,
        mcp_servers: dict[str, Any] | None,
        session_id: str | None,
        resume: bool,
        fork: bool,
        dry_run: bool,
        chain: bool,
        swarm: bool,
        runtime_config: AgentConfig | None,
        prefer_local: bool,
        pin_runtime: bool = False,
    ) -> tuple[AgentResult, AgentConfig, str | None]:
        """Resolve the model and execute the task exactly once.

        Covers model resolution, prompt assembly, chain/swarm/single
        execution, and the critic gate.  Quota exhaustion is reported through
        ``result.metadata["quota_exhausted"]``; the retry loop in ``handle``
        marks the model on the session circuit and calls this again with the
        fallback model.
        """
        # 5. Resolve the concrete model for this runtime and profile.
        #    The task profile (including explicit CLI flags) overrides the
        #    agent's default model alias unless the user supplied an explicit
        #    --model value.  Models already marked quota-exhausted this
        #    session are excluded from automatic selection.
        resolver = ModelResolver()
        if model is not None:
            resolved_model = model
        elif resolved_model is None:
            resolved_model = resolver.select_for_task(
                self.runtime.runtime_name,
                profile,
                exclude=quota_mod.exhausted(),
            )
            if resolved_model is None:
                resolved_model = resolver.resolve(
                    ctx.selected_agent.model,
                    self.runtime.runtime_name,
                    profile=profile,
                )

        # 6. Assemble enriched prompt
        ctx.enriched_prompt = self._build_prompt(ctx)

        # 7. Chain execution: decompose the task into multiple specialist steps.
        #    Swarm mode is tried first inside chain mode: when the task names
        #    3+ independent targets, workers run in parallel (each with its own
        #    runtime/model selection); otherwise fall back to the sequential
        #    chain planner.
        ctx.executed_as_chain = False
        if chain and not resume and not fork and is_direct_action(prompt):
            # Direct-action tasks (post to Linear, file a Jira ticket) are
            # handled by the router-selected agent alone; decomposition only
            # scatters them into verification steps that never act.
            logger.info("Direct-action prompt detected; bypassing chain/swarm planning")
            chain = False
        if chain and not resume and not fork:
            ctx.executed_as_chain = True
            # DN-e2-16: the artifact critic runs once after a sequential
            # chain's final step (swarm keeps its own aggregate critic).
            chain_artifact_gate = False
            chain_before_ref: str | None = None
            chain_baseline: dict[str, int] = {}
            # MAE-191: a pinned turn runs every step, critic and worker on the
            # pin; the planners already use self.runtime and the pinned model.
            # A runtime-only pin picks each step's model on that runtime.
            pin = RuntimePin(self.runtime.runtime_name, model) if pin_runtime else None
            swarm_plan = None
            # Planning calls run on self.runtime before any executor; their
            # usage becomes ``planner`` rows in the result's steps (HIGH-2).
            planner_results: list[AgentResult | None] = []
            planner_model = resolved_model or "fast"
            if swarm:
                swarm_planner = SwarmPlanner(
                    runtime=self.runtime,
                    registry=self.registry,
                    model=resolved_model or "fast",
                )
                swarm_plan = await swarm_planner.plan(
                    prompt,
                    first_agent=ctx.selected_agent,
                    profile=profile,
                )
                planner_results.append(swarm_planner.last_result)
                await self._emit_planner_usage(swarm_planner.last_result, planner_model)
            if swarm_plan is not None:
                if dry_run:
                    return (
                        AgentResult(
                            text=SwarmPlanner.format_plan(swarm_plan),
                            metadata={
                                "selected_agent": ctx.selected_agent.id,
                                "swarm": True,
                                "dry_run": True,
                            },
                        ),
                        AgentConfig(model=model or resolved_model),
                        resolved_model,
                    )
                swarm_executor = SwarmExecutor(
                    registry=self.registry,
                    event_bus=self.event_bus,
                    base_config=runtime_config or AgentConfig(),
                    prefer_local=prefer_local,
                    critic_gate=self.critic_gate,
                    pin=pin,
                    gate_counter=self.gate_counter,
                )
                result = await swarm_executor.execute(
                    swarm_plan,
                    original_prompt=prompt,
                    base_profile=profile,
                    memories=ctx.memories,
                    code_results=ctx.code_results,
                    allowed_tools=allowed_tools,
                    blocked_tools=blocked_tools,
                    permission_mode=permission_mode,
                    deny_dangerous=deny_dangerous,
                    max_turns=max_turns,
                    mcp_servers=mcp_servers,
                )
                config = AgentConfig(model=model or resolved_model)
            else:
                planner = ChainPlanner(
                    runtime=self.runtime,
                    registry=self.registry,
                    model=resolved_model or "fast",
                    # MAE-233: a failed plan is a recorded notice, not silent;
                    # MAE-208: the fallback engineer fits the project's code.
                    event_bus=self.event_bus,
                    project_root=Path.cwd(),
                )
                plan = await planner.plan(
                    prompt,
                    first_agent=ctx.selected_agent,
                    profile=profile,
                )
                planner_results.append(planner.last_result)
                await self._emit_planner_usage(planner.last_result, planner_model)
                if dry_run:
                    return (
                        AgentResult(
                            text=ChainExecutor.format_plan(plan),
                            metadata={
                                "selected_agent": ctx.selected_agent.id,
                                "chain": True,
                                "dry_run": True,
                            },
                        ),
                        AgentConfig(model=model or resolved_model),
                        resolved_model,
                    )
                executor = self._chain_executor(
                    runtime_config=runtime_config, prefer_local=prefer_local, pin=pin
                )
                # A read-only turn writes no docs, so it gets no artifact pass.
                chain_artifact_gate = (
                    self.critic_gate and not ctx.read_only and critic_mod.artifact_gate_enabled()
                )
                if chain_artifact_gate:
                    chain_before_ref = critic_mod.snapshot_head(Path.cwd())
                    critic_mod.snapshot_mtimes(Path.cwd())
                    # Uncommitted before the chain = not the chain's work.
                    chain_baseline = critic_mod.change_baseline(Path.cwd())
                result = await executor.execute(
                    plan,
                    original_prompt=prompt,
                    base_profile=profile,
                    memories=ctx.memories,
                    code_results=ctx.code_results,
                    allowed_tools=allowed_tools,
                    blocked_tools=blocked_tools,
                    permission_mode=permission_mode,
                    deny_dangerous=deny_dangerous,
                    max_turns=max_turns,
                    mcp_servers=mcp_servers,
                )
                # Placeholder config for session persistence; real models are in metadata.
                config = AgentConfig(model=model or resolved_model)
            result = fold_passes(
                result,
                [
                    pass_result(
                        PLANNER_ROW,
                        ctx.selected_agent,
                        self.runtime.runtime_name,
                        planner_model,
                        planned,
                    )
                    for planned in planner_results
                    if planned is not None
                ],
            )
            if chain_artifact_gate and not result.is_error:
                artifacts = critic_mod.detect_artifact_changes_since(
                    Path.cwd(), chain_before_ref, chain_baseline
                )
                if artifacts:
                    result = await self._run_artifact_critic_pass(
                        ctx,
                        profile,
                        resolved_model,
                        result,
                        artifacts,
                        allowed_tools=allowed_tools,
                        blocked_tools=blocked_tools,
                        permission_mode=permission_mode,
                        deny_dangerous=deny_dangerous,
                        max_turns=max_turns,
                        mcp_servers=mcp_servers,
                        scope="chain",
                        # The docs were written by the chain's final step.
                        step_agent=plan.steps[-1].agent_id if plan.steps else None,
                    )

        # 8. Dry run: return the plan without invoking the runtime.
        if dry_run and not ctx.executed_as_chain:
            plan = self._format_plan(ctx, profile, resolved_model, self.runtime.runtime_name)
            return (
                AgentResult(
                    text=plan,
                    metadata={
                        "selected_agent": ctx.selected_agent.id,
                        "resolved_model": resolved_model,
                        "runtime": self.runtime.runtime_name,
                        "dry_run": True,
                    },
                ),
                AgentConfig(model=model or resolved_model),
                resolved_model,
            )

        # 8.5 Snapshot git HEAD so the critic gate can attribute source changes
        #     to this turn. None outside a git repo — the gate then only sees
        #     uncommitted changes, if any.
        before_ref = critic_mod.snapshot_head(Path.cwd()) if self.critic_gate else None
        # MSTRO-127: outside a git repo, the mtime snapshot becomes the
        # "before" anchor for the critic and deep-review gates (cheap no-op
        # inside a git repo, where git diff remains the source of truth).
        critic_mod.snapshot_mtimes(Path.cwd())

        # 9. Handoff: if the task requires writing but the selected agent is
        #    read-only, run the read-only agent first for analysis, then delegate
        #    the writing step to a mutating agent.
        if not ctx.executed_as_chain:
            needs_handoff = (
                not dry_run
                and _agent_is_read_only(ctx.selected_agent)
                and _handoff_wanted(prompt, agent_pinned=ctx.agent_pinned)
            )
            if needs_handoff:
                result, config = await self._run_with_handoff(
                    ctx,
                    profile,
                    resolved_model,
                    prompt=prompt,
                    allowed_tools=allowed_tools,
                    blocked_tools=blocked_tools,
                    permission_mode=permission_mode,
                    deny_dangerous=deny_dangerous,
                    max_turns=max_turns,
                    mcp_servers=mcp_servers,
                    session_id=session_id,
                    resume=resume,
                    fork=fork,
                )
            else:
                result, config = await self._execute_agent(
                    ctx,
                    profile,
                    resolved_model,
                    prompt=(
                        ctx.enriched_prompt
                        if ctx.read_only
                        else _with_sole_agent_directive(ctx.enriched_prompt)
                    ),
                    agent=ctx.selected_agent,
                    allowed_tools=allowed_tools,
                    blocked_tools=blocked_tools,
                    permission_mode=permission_mode,
                    deny_dangerous=deny_dangerous,
                    max_turns=max_turns,
                    mcp_servers=mcp_servers,
                    session_id=session_id,
                    resume=resume,
                    fork=fork,
                    dry_run=dry_run,
                )

        # 9.5 Critic gate: implementation turns that changed source code get an
        #     automatic adversarial review pass before the result is returned.
        if (
            self.critic_gate
            and not dry_run
            and not ctx.executed_as_chain
            and not result.is_error
            and _agent_can_mutate(ctx.selected_agent)
            and ctx.selected_agent.id != "code-critic"
        ):
            changes = critic_mod.detect_source_changes(Path.cwd(), before_ref)
            if changes and critic_mod.should_trigger(changes):
                result = await self._run_critic_pass(
                    ctx,
                    profile,
                    resolved_model,
                    result,
                    changes,
                    allowed_tools=allowed_tools,
                    blocked_tools=blocked_tools,
                    permission_mode=permission_mode,
                    deny_dangerous=deny_dangerous,
                    max_turns=max_turns,
                    mcp_servers=mcp_servers,
                )
            # 9.6 Artifact-critic gate: turns that produced a substantial design
            #     artifact (docs/*.md) get an adversarial citation-checking pass.
            if critic_mod.artifact_gate_enabled():
                artifacts = critic_mod.detect_artifact_changes(Path.cwd(), before_ref)
                if artifacts:
                    result = await self._run_artifact_critic_pass(
                        ctx,
                        profile,
                        resolved_model,
                        result,
                        artifacts,
                        allowed_tools=allowed_tools,
                        blocked_tools=blocked_tools,
                        permission_mode=permission_mode,
                        deny_dangerous=deny_dangerous,
                        max_turns=max_turns,
                        mcp_servers=mcp_servers,
                    )
            # 9.7 Auto deep review: milestone-significant blueprint changes
            #    (new artifact, big edit, or version-marker change) get the
            #    3-persona adversarial audit + gate ledger record (MSTRO-123).
            from open_maestro.review import blueprint as review_bp

            if review_bp.auto_review_enabled():
                deep_targets = review_bp.select_deep_review_targets(
                    Path.cwd(),
                    critic_mod._detect_changes(Path.cwd(), before_ref),
                    before_ref=before_ref,
                )
                if deep_targets:
                    # MAE-191: a pinned turn seats the personas on its pin.
                    pin = (self.runtime.runtime_name, model) if pin_runtime else None
                    result = await self._run_deep_review_pass(
                        ctx, result, deep_targets, pin=pin, main_model=config.model
                    )

        return result, config, resolved_model

    def _chain_executor(
        self,
        *,
        runtime_config: AgentConfig | None,
        prefer_local: bool,
        pin: RuntimePin | None,
    ) -> ChainExecutor:
        """Why: R3 / DN-e2-1: every executor a run builds (a quota fallback
        builds a new one) must share this PM's gate counter and hook.
        What: a ``ChainExecutor`` over this PM's registry, bus, critic gate,
        ``critic_gate_hook`` and ``gate_counter``, rooted at the cwd.
        Test: tests/test_critic_blocking.py::test_quota_rerun_continues_the_gate_numbering.
        """
        return ChainExecutor(
            registry=self.registry,
            event_bus=self.event_bus,
            base_config=runtime_config or AgentConfig(),
            prefer_local=prefer_local,
            critic_gate=self.critic_gate,
            pin=pin,
            project_root=Path.cwd(),
            critic_gate_hook=self.critic_gate_hook,
            gate_counter=self.gate_counter,
        )

    def _select_fallback(
        self,
        profile: TaskProfile,
        exclude: set[str],
        prefer_local: bool,
        failed_model: str | None,
    ) -> tuple[str | None, str | None]:
        """Pick the next runtime/model after a quota failure.

        An explicit ``routing.fallback_order`` in the user capabilities file
        wins when it contains the failed model; otherwise the capability-aware
        selector picks the cheapest capable model with the exhausted ones
        excluded.  Returns (None, None) when nothing else can take the task.
        """
        order = quota_mod.load_fallback_order()
        if order and failed_model:
            picked = self._pick_from_fallback_order(order, profile, exclude, failed_model)
            if picked is not None:
                return picked
        try:
            return select_runtime_for_task(
                profile,
                exclude=exclude,
                min_cost_level=CostLevel.LOW,
                prefer_local=prefer_local,
            )
        except RuntimeError:
            logger.warning("No fallback model available for profile %s", profile)
            return None, None

    def _select_pinned_fallback(
        self, profile: TaskProfile, exclude: set[str]
    ) -> tuple[str | None, str | None]:
        """Why: MAE-191: a pinned turn never changes provider, so a quota
        failure may only swap to another model on the pinned runtime.
        What: (pinned runtime, best non-excluded model on it) or (None, None).
        Test: tests/test_quota.py TestPinnedQuotaFallback.
        """
        runtime_name = self.runtime.runtime_name
        try:
            picked = ModelResolver().select_for_task(runtime_name, profile, exclude=exclude)
        except Exception as exc:  # a broken catalog must not crash the turn
            logger.warning("Pinned fallback selection on %s failed: %s", runtime_name, exc)
            return None, None
        if not picked or picked in exclude:
            return None, None
        return runtime_name, picked

    def _pick_from_fallback_order(
        self,
        order: list[str],
        profile: TaskProfile,
        exclude: set[str],
        failed_model: str,
    ) -> tuple[str, str] | None:
        """Walk the user-configured fallback chain past the failed model."""
        try:
            start = order.index(failed_model)
        except ValueError:
            start = -1
        registry = CapabilityRegistry.load()
        for entry in order[start + 1 :]:
            if entry in exclude:
                continue
            picked = self._resolve_order_entry(registry, entry, profile, exclude)
            if picked is not None:
                return picked
        return None

    @staticmethod
    def _resolve_order_entry(
        registry: CapabilityRegistry,
        entry: str,
        profile: TaskProfile,
        exclude: set[str],
    ) -> tuple[str, str] | None:
        """Resolve one fallback-chain entry to an available, capable model."""
        model = registry.models.get(entry)
        if model is None:
            # Not a canonical id: maybe a runtime identifier like "kimi-k3".
            for candidate in registry.list_models():
                if entry in candidate.identifiers.values():
                    model = candidate
                    break
        if model is None or model.id in exclude:
            return None
        if _score_model(model, profile) is None:
            return None
        for runtime_name, identifier in model.identifiers.items():
            if identifier in exclude:
                continue
            if is_model_available(runtime_name, model):
                return runtime_name, identifier
        return None

    def _seed_context_from_session(self, session_id: str) -> None:
        """Load previous token usage so the budget is cumulative across resumes."""
        try:
            previous = self.session_store.get(session_id)
        except Exception as exc:
            logger.warning("Failed to load session %s for context seed: %s", session_id, exc)
            return

        if previous is None:
            return

        self.context_monitor.snapshot = ContextSnapshot(
            tokens_used=previous.tokens_used or 0,
            input_tokens=previous.input_tokens or 0,
            output_tokens=previous.output_tokens or 0,
            cost_usd=previous.cost_usd or 0.0,
            num_turns=previous.num_turns or 0,
        )
        logger.debug(
            "Seeded context monitor from session %s: %s tokens",
            session_id,
            self.context_monitor.snapshot.tokens_used,
        )

    async def _persist_session(
        self,
        prompt: str,
        session_id: str | None,
        resume: bool,
        fork: bool,
        agent: AgentDefinition,
        config: AgentConfig,
        result: AgentResult,
    ) -> None:
        now = datetime.now(UTC)
        effective_id = result.session_id or session_id or uuid.uuid4().hex

        existing = None
        if session_id:
            try:
                existing = self.session_store.get(session_id)
            except Exception as exc:
                logger.warning("Failed to load existing session: %s", exc)

        created_at = now
        resumed_from: str | None = None
        forked_from: str | None = None
        if existing is not None:
            created_at = existing.created_at
            resumed_from = existing.resumed_from
            forked_from = existing.forked_from

        if resume and session_id:
            resumed_from = resumed_from or session_id
        elif fork and session_id:
            forked_from = session_id

        # MAE-203: a chain/swarm result carries its last step's session id,
        # which that step's runtime owns; record that runtime and mark the
        # record so it is never restored as this conversation's session.
        runtime_name = self.runtime.runtime_name
        metadata: dict[str, Any] = {
            "is_error": result.is_error,
            "duration_ms": result.duration_ms,
        }
        orchestration = _orchestration_kind(result)
        if orchestration is not None:
            metadata["orchestration"] = orchestration
            steps = result.metadata.get("steps") or result.metadata.get("workers") or []
            last_runtime = steps[-1].get("runtime") if steps else None
            runtime_name = str(last_runtime or runtime_name)

        record = SessionRecord(
            session_id=effective_id,
            runtime_name=runtime_name,
            agent_id=agent.id,
            model=config.model,
            prompt_summary=prompt[:240],
            created_at=created_at,
            updated_at=now,
            resumed_from=resumed_from,
            forked_from=forked_from,
            # MAE-225: the session's own cost (a handoff's writer), like its tokens.
            cost_usd=_session_view(result).cost_usd,
            num_turns=result.num_turns,
            tokens_used=self.context_monitor.snapshot.tokens_used,
            input_tokens=self.context_monitor.snapshot.input_tokens,
            output_tokens=self.context_monitor.snapshot.output_tokens,
            # MSTRO-113: keep the tail of the turn's final text so the next
            # turn can be handed off explicitly on execution-style follow-ups.
            last_output=(result.text[-_LAST_OUTPUT_CAP:] if result.text else None),
            metadata=metadata,
        )
        try:
            self.session_store.save(record)
            logger.debug("Persisted session %s", effective_id)
        except Exception as exc:
            logger.warning("Failed to persist session: %s", exc)

    @staticmethod
    def _build_prompt(ctx: OrchestrationContext) -> str:
        project_root = Path.cwd()
        parts: list[str] = [
            f"Task: {ctx.original_prompt}",
            "",
            f"Project root: {project_root}",
            "Place generated artifacts inside this project. Use existing subfolders "
            "when they exist and make sense: docs/ for documentation and PRDs, "
            "requirements/ for requirements documents, scripts/ for tooling, "
            "tests/ for test files, src/ for source code. Create a new folder only "
            "when the artifact clearly belongs there and no relevant folder exists.",
        ]

        milestone_context = format_prompt_context(project_root)
        if milestone_context:
            parts.append(milestone_context)
            parts.append(
                "\nMilestone instruction: Use ONLY the predefined milestones listed above. "
                "Do not invent new milestone names or reorganize the plan. "
                "When reporting progress, update the status of existing milestones in "
                "`.open-maestro/milestones.yaml` and keep milestone IDs unchanged."
            )

        # MSTRO-104: inject dossier open items so agents cannot silently
        # ignore unresolved decisions that may change frozen structure.
        dossier_context = format_dossier_context(project_root)
        if dossier_context:
            parts.append(dossier_context)

        if ctx.memories:
            parts.append("\nRelevant project context:")
            for memory in ctx.memories:
                parts.append(f"- {memory}")

        if ctx.code_results:
            parts.append("\nRelevant code snippets:")
            for result in ctx.code_results[:5]:
                path = result.get("file_path", "unknown")
                snippet = result.get("content", "")[:500]
                parts.append(f"\n{path}:\n{snippet}")

        parts.append(
            f"\nYou are the '{ctx.selected_agent.name}' specialist. "
            "Use your assigned role and tools to complete the task."
        )
        parts.append(
            "\n# Output formatting rules\n"
            "- Use clear Markdown hierarchy: a single top-level `#` title, "
            "then `##` sections, `###` subsections.\n"
            "- Format tables with proper Markdown syntax: a header row, "
            "a separator line `|---|---|`, and aligned cells.\n"
            "- Keep table rows concise; wrap or split cells that would exceed "
            "~60 characters.\n"
            "- Prefer bullet lists over dense paragraphs for sets of items, "
            "findings, or options.\n"
            "- Use inline code for file paths, identifiers, command names, "
            "and short code snippets.\n"
            "- Use fenced code blocks only for multi-line code or configuration.\n"
            "- Avoid emoji unless the user uses them first.\n"
            "- End with a brief 'Bottom line' or 'Next steps' section when appropriate."
        )
        return "\n".join(parts)

    @staticmethod
    def _format_plan(
        ctx: OrchestrationContext,
        profile: TaskProfile,
        resolved_model: str | None,
        runtime_name: str,
    ) -> str:
        agent = ctx.selected_agent
        lines: list[str] = [
            "Open Maestro execution plan",
            "",
        ]
        if agent is not None:
            lines.extend(
                [
                    f"Agent:        {agent.id} ({agent.name})",
                    f"Role:         {agent.role}",
                ]
            )
        lines.extend(
            [
                f"Runtime:      {runtime_name}",
                f"Vendor:       {_vendor_label(runtime_name)}",
                f"Model:        {resolved_model or 'unspecified'}",
                "",
                "Task profile:",
                f"  needs_tools:        {profile.needs_tools}",
                f"  needs_vision:       {profile.needs_vision}",
                f"  reasoning_depth:    {profile.reasoning_depth.value}",
                f"  coding_strength:    {profile.coding_strength.value}",
                f"  context_tokens:     {profile.context_tokens_estimate}",
                f"  latency_preference: {profile.latency_preference.value}",
                f"  cost_preference:    {profile.cost_preference.value}",
            ]
        )
        load = ctx.source_load
        if load is not None and load.level != LoadLevel.LOW:
            lines.extend(
                [
                    f"  source_load:        {load.level.value} "
                    f"({load.artifacts} artifacts, {load.repos} repos, "
                    f"{load.memories} memories)",
                ]
            )
        lines.extend(
            [
                "",
                "Enriched prompt:",
                ctx.enriched_prompt,
            ]
        )
        return "\n".join(lines)

    async def _execute_agent(
        self,
        ctx: OrchestrationContext,
        profile: TaskProfile,
        resolved_model: str | None,
        *,
        prompt: str,
        agent: AgentDefinition,
        allowed_tools: list[str] | None,
        blocked_tools: list[str] | None,
        permission_mode: str | None,
        deny_dangerous: bool,
        max_turns: int | None,
        mcp_servers: dict[str, Any] | None,
        session_id: str | None,
        resume: bool,
        fork: bool,
        dry_run: bool,
    ) -> tuple[AgentResult, AgentConfig]:
        """Run a single agent through the runtime and return its result."""
        agent_config = agent.to_config()
        agent_config["model"] = resolved_model
        # MAE-228: a read-only step runs in the runtime's read-only mode (no
        # Bash writes either), whatever mode the turn asked for.
        step_mode = step_permission_mode(agent, permission_mode, read_only_turn=ctx.read_only)
        if step_mode:
            agent_config["permission_mode"] = step_mode
        if max_turns is not None:
            agent_config["max_turns"] = max_turns
        if mcp_servers is not None:
            agent_config["mcp_servers"] = mcp_servers

        blocked = set(agent_config.get("blocked_tools") or set())
        if blocked_tools:
            blocked.update(blocked_tools)
        # MAE-217: a read-only role must not delegate to a writing subagent.
        blocked.update(subagent_block(agent))
        if blocked:
            agent_config["blocked_tools"] = blocked

        allowed = set(agent_config.get("allowed_tools") or set())
        if allowed_tools:
            allowed.update(allowed_tools)
        if allowed and mcp_servers:
            # Read-only auditor seats (agent-declared allowlists like the
            # code-critic's Read/Grep/Bash) must not lose semantic search:
            # union in the vetted read-only MCP tools so both the guard text
            # and the tool interception admit them. Mutating MCP tools
            # (index_project, save_report, review_*, kg_build, ...) stay
            # excluded — a read-only critic must not reach them.
            from open_maestro.mcp.policy import readonly_mcp_tool_names

            allowed.update(readonly_mcp_tool_names(mcp_servers))
        if allowed:
            agent_config["allowed_tools"] = sorted(allowed)

        config = AgentConfig(
            **agent_config,
            task_profile=profile,
        )

        # Inject any open project todos into the agent's system prompt so the
        # specialist knows what work is already in flight.
        try:
            todo_text = TodoStore(Path.cwd()).format_open()
        except Exception:
            todo_text = ""
        if todo_text:
            new_system_prompt = f"{config.system_prompt or ''}\n\n{todo_text}".strip()
            config = replace(config, system_prompt=new_system_prompt)

        # MAE-146: read-only turns state up front that writes are blocked.
        if ctx.read_only:
            config = replace(config, system_prompt=_with_read_only_notice(config.system_prompt))
        elif not is_read_only(config):
            # MAE-234: writers are told Maestro's state is off limits.
            config = replace(config, system_prompt=with_state_dir_notice(config.system_prompt))

        policy = PermissionPolicy(
            mode=permission_mode or "allow",
            dangerous_checks_enabled=deny_dangerous,
            blocked_tools=blocked,
            allowed_tools=allowed if allowed else None,
        )

        agent_read_only = agent.role.lower() in {r.lower() for r in policy.read_only_roles}
        needs_guard = bool(blocked) or policy.is_active() or agent_read_only

        await self.event_bus.emit(
            "runtime.started",
            {
                "runtime": self.runtime.runtime_name,
                "agent_id": agent.id,
                "model": config.model,
                "session_id": session_id,
                "resume": resume,
                "fork": fork,
            },
        )

        if dry_run:
            result = AgentResult(text="", metadata={"dry_run": True})
        elif resume and session_id:
            logger.info(
                "Resuming session '%s' via runtime '%s'",
                session_id,
                self.runtime.runtime_name,
            )
            result = await self.runtime.resume(session_id, prompt, config=config)
        elif fork and session_id:
            logger.info(
                "Forking session '%s' via runtime '%s'",
                session_id,
                self.runtime.runtime_name,
            )
            result = await self.runtime.fork(session_id, prompt, config=config)
        elif needs_guard:
            guard_text = policy.guard_text(blocked)
            if guard_text:
                new_system_prompt = (f"{config.system_prompt or ''}\n\n{guard_text}").strip()
                config = replace(config, system_prompt=new_system_prompt)

            async def tool_guard(tool_name: str, tool_input: dict[str, Any]) -> bool:
                return await evaluate(tool_name, tool_input, agent, policy)

            logger.info(
                "Delegating to agent '%s' via runtime '%s' with guardrails",
                agent.id,
                self.runtime.runtime_name,
            )
            result = await self.runtime.run_with_hooks(
                prompt,
                tool_guard=tool_guard,
                blocked_tools=blocked,
                config=config,
            )
        else:
            logger.info(
                "Delegating to agent '%s' via runtime '%s'",
                agent.id,
                self.runtime.runtime_name,
            )
            result = await self.runtime.run(prompt, config=config)

        result.metadata["selected_agent"] = agent.id
        unknown_baseline = result.metadata.get(COST_BASELINE_UNKNOWN)
        if unknown_baseline and unknown_baseline not in self._baseline_notices:
            # MAE-226: the record shows usage_partial; say why (once per turn:
            # a quota fallback may resume the same session again).
            self._baseline_notices.add(unknown_baseline)
            await self.event_bus.emit(
                "notice",
                {
                    "level": "warning",
                    "message": BASELINE_UNKNOWN_NOTICE.format(session_id=unknown_baseline),
                },
            )

        await self.event_bus.emit(
            "runtime.completed",
            {
                "runtime": self.runtime.runtime_name,
                "agent_id": agent.id,
                "session_id": result.session_id,
                "is_error": result.is_error,
                "duration_ms": result.duration_ms,
                # MAE-219: a cancelled turn's record sums these per-call rows.
                **call_usage(config.model, result),
            },
        )

        # Record measured throughput so future arbitration can prefer models
        # that have proven fast on this machine.
        if not result.is_error:
            record_result(
                config.model or "unknown",
                duration_ms=result.duration_ms,
                output_tokens=result.output_tokens,
            )

        return result, config

    async def _run_with_handoff(
        self,
        ctx: OrchestrationContext,
        profile: TaskProfile,
        resolved_model: str | None,
        *,
        prompt: str,
        allowed_tools: list[str] | None,
        blocked_tools: list[str] | None,
        permission_mode: str | None,
        deny_dangerous: bool,
        max_turns: int | None,
        mcp_servers: dict[str, Any] | None,
        session_id: str | None,
        resume: bool,
        fork: bool,
    ) -> tuple[AgentResult, AgentConfig]:
        """Run a read-only agent for analysis, then hand off to a writer."""
        read_only_agent = ctx.selected_agent
        assert read_only_agent is not None

        logger.info(
            "Handoff: running read-only agent '%s' before delegating write step",
            read_only_agent.id,
        )
        first_result, first_config = await self._execute_agent(
            ctx,
            profile,
            resolved_model,
            prompt=ctx.enriched_prompt,
            agent=read_only_agent,
            allowed_tools=allowed_tools,
            blocked_tools=blocked_tools,
            permission_mode=permission_mode,
            deny_dangerous=deny_dangerous,
            max_turns=max_turns,
            mcp_servers=mcp_servers,
            session_id=session_id,
            resume=resume,
            fork=fork,
            dry_run=False,
        )

        writer = self._select_writer_agent(ctx.original_prompt)
        if writer is None:
            logger.warning("No mutating agent available for handoff; returning analysis only")
            return first_result, first_config

        logger.info(
            "Handoff: delegating write step to agent '%s'",
            writer.id,
        )
        handoff_prompt = (
            f"Original request: {ctx.original_prompt}\n\n"
            f"The following analysis was produced by {read_only_agent.name}:\n\n"
            f"{first_result.text}\n\n"
            "Please complete the original request. If it asks you to write "
            "output to a file (e.g., a PRD, analysis, or report), use the "
            "analysis above and create the file(s) now."
        )

        ctx.selected_agent = writer
        ctx.enriched_prompt = handoff_prompt

        final_result, writer_config = await self._execute_agent(
            ctx,
            profile,
            resolved_model,
            prompt=handoff_prompt,
            agent=writer,
            allowed_tools=allowed_tools,
            blocked_tools=blocked_tools,
            permission_mode=permission_mode,
            deny_dangerous=deny_dangerous,
            max_turns=max_turns,
            mcp_servers=mcp_servers,
            session_id=session_id,
            resume=False,
            fork=False,
            dry_run=False,
        )

        # Preserve the handoff trail in metadata.
        final_result.metadata["handoff_from"] = read_only_agent.id
        final_result.metadata["handoff_analysis"] = first_result.text
        # MAE-225 (qa-003 D-19): both calls are paid; one steps[] row each.
        runtime_name = self.runtime.runtime_name
        analysis_row = step_record(
            1,
            pass_result(
                read_only_agent.id, read_only_agent, runtime_name, first_config.model, first_result
            ),
        )
        analysis_row["handoff"] = True
        writer_row = step_record(
            2, pass_result(writer.id, writer, runtime_name, writer_config.model, final_result)
        )
        # The conversation continues in the writer's session: context pressure
        # (the monitor) counts its call only, the record counts both.
        final_result.metadata[_SESSION_USAGE] = {
            "input": final_result.input_tokens,
            "output": final_result.output_tokens,
            "cost": final_result.cost_usd,
        }
        return apply_step_totals(final_result, [analysis_row, writer_row]), writer_config

    async def _run_critic_pass(
        self,
        ctx: OrchestrationContext,
        profile: TaskProfile,
        resolved_model: str | None,
        result: AgentResult,
        changes: list[tuple[str, int]],
        *,
        allowed_tools: list[str] | None,
        blocked_tools: list[str] | None,
        permission_mode: str | None,
        deny_dangerous: bool,
        max_turns: int | None,
        mcp_servers: dict[str, Any] | None,
    ) -> AgentResult:
        """Dispatch the code-critic agent to review this turn's source changes.

        The critic receives the original request as the spec and the changed
        file list as scope; its own agent definition enforces context isolation
        (no implementer rationale). BLOCK verdicts are surfaced loudly but never
        auto-revert code.
        """
        try:
            critic = self.registry.get("code-critic")
        except KeyError:
            logger.warning("Critic gate: 'code-critic' agent not in registry; skipping review pass")
            return result

        change_lines = "\n".join(f"- {path} ({lines} lines)" for path, lines in changes)
        critic_prompt = (
            "Review the implementation that was just completed. Judge the code in "
            "the repository against the original request only — do not look for "
            "commit messages or implementer rationale.\n\n"
            f"Original request:\n{ctx.original_prompt}\n\n"
            f"Files changed in this implementation:\n{change_lines}"
        )

        critic_result, _ = await self._execute_agent(
            ctx,
            profile,
            resolved_model,
            prompt=critic_prompt,
            agent=critic,
            allowed_tools=allowed_tools,
            blocked_tools=blocked_tools,
            permission_mode=permission_mode,
            deny_dangerous=deny_dangerous,
            max_turns=max_turns,
            mcp_servers=mcp_servers,
            session_id=None,
            resume=False,
            fork=False,
            dry_run=False,
        )
        # MAE-200 review round 2: this pass's usage is not folded into the
        # turn's totals, so the record must not present them as complete.
        result.metadata["usage_partial"] = True

        verdict = critic_mod.parse_verdict(critic_result.text)
        if verdict is None:
            verdict = "WARN"
        findings = critic_mod.extract_findings(critic_result.text)
        summary = f"\n\n---\nCode review (code-critic): {verdict}"
        if findings:
            summary += "\n" + "\n".join(findings)
        result.text += summary
        result.metadata["critic_agent"] = critic.id
        if critic_result.is_error:
            # A failed critic run reviewed nothing: no gate and no recorded
            # verdict (as chain and swarm); the terminal line is unchanged.
            logger.warning("Critic gate: critic pass failed: %s", critic_result.text)
            return result
        result.metadata["critic_verdict"] = verdict
        self.gate_counter.take()  # the run's gate numbering (R3); never pauses
        await self.event_bus.emit(
            CRITIC_GATE_EVENT,
            critic_mod.gate_event(
                verdict=verdict,
                scope="turn",
                step_agent=ctx.selected_agent.id,
                files=[path for path, _ in changes],
                review_text=critic_result.text,
            ),
        )
        logger.info("Critic gate: verdict=%s (%d finding lines)", verdict, len(findings))
        return result

    async def _run_artifact_critic_pass(
        self,
        ctx: OrchestrationContext,
        profile: TaskProfile,
        resolved_model: str | None,
        result: AgentResult,
        artifacts: list[str],
        *,
        allowed_tools: list[str] | None,
        blocked_tools: list[str] | None,
        permission_mode: str | None,
        deny_dangerous: bool,
        max_turns: int | None,
        mcp_servers: dict[str, Any] | None,
        scope: str = "turn",
        step_agent: str | None = None,
    ) -> AgentResult:
        """Dispatch the code-critic agent to adversarially review design artifacts.

        The critic reuses the code-critic agent but gets a citation-checking
        brief: every file:line citation in the artifact must be re-read against
        the repo and confirmed to prove its claim. BLOCK verdicts are surfaced
        loudly but never auto-revert the artifact. Emits one ``chain.critic_gate``
        (``critic: artifact-critic``, advisory, DN-e2-5). With ``scope="chain"``
        (DN-e2-16: once after a chain's final step) the pass is a counted
        ``chain.artifact-critic`` row of the chain's ``steps`` instead of
        marking the totals partial, and the gate's ``step_agent`` is the
        chain's last step (*step_agent*), not the router's first pick.
        """
        try:
            critic = self.registry.get("code-critic")
        except KeyError:
            logger.warning(
                "Critic gate: 'code-critic' agent not in registry; skipping artifact review pass"
            )
            return result

        artifact_lines = "\n".join(f"- {path}" for path in artifacts)
        critic_prompt = (
            "Review the design artifact that was just produced. Adversarially "
            "verify it against the repository — treat the artifact as a set of "
            "claims to be proven, not as a report to be skimmed.\n\n"
            f"Original request:\n{ctx.original_prompt}\n\n"
            f"Design artifact(s) produced in this run:\n{artifact_lines}\n\n"
            "Do all of the following:\n"
            "1. Extract every file:line citation in the artifact and re-read "
            "each one against the repository. Confirm it exists and actually "
            "proves the claim it is attached to; flag every citation that is "
            "wrong, stale, or doesn't support its claim.\n"
            "2. Check every UI-facing value (labels, copy, formats, defaults) "
            "against the highest-authority source in the repo.\n"
            "3. List every element the artifact claims reuses an existing "
            "pattern that is actually net-new (no such pattern exists in the "
            "repo).\n"
            "Output your findings as a table ordered P0/P1/P2 by severity, "
            "then finish with '## Verdict: APPROVE', '## Verdict: WARN', or "
            "'## Verdict: BLOCK'."
        )

        critic_result, critic_config = await self._execute_agent(
            ctx,
            profile,
            resolved_model,
            prompt=critic_prompt,
            agent=critic,
            allowed_tools=allowed_tools,
            blocked_tools=blocked_tools,
            permission_mode=permission_mode,
            deny_dangerous=deny_dangerous,
            max_turns=max_turns,
            mcp_servers=mcp_servers,
            session_id=None,
            resume=False,
            fork=False,
            dry_run=False,
        )
        verdict = critic_mod.parse_verdict(critic_result.text)
        if verdict is None:
            verdict = "WARN"
        if scope == "chain":
            # DN-e2-16: counted in the chain's usage rows (MAE-200); a failed
            # pass is a counted row with no verdict.
            if not critic_result.is_error:
                critic_result.metadata["critic_verdict"] = verdict
            row = pass_result(
                ARTIFACT_CRITIC_ROW,
                critic,
                self.runtime.runtime_name,
                critic_config.model,
                critic_result,
            )
            result = fold_passes(result, [row])
        else:
            # MAE-200 review round 2: this pass's usage is not folded into the
            # turn's totals, so the record must not present them as complete.
            result.metadata["usage_partial"] = True

        findings = critic_mod.extract_findings(critic_result.text)
        summary = f"\n\n---\nArtifact review (code-critic): {verdict}"
        if findings:
            summary += "\n" + "\n".join(findings)
        result.text += summary
        result.metadata["artifact_critic_verdict"] = verdict
        result.metadata["artifact_critic_agent"] = critic.id
        review_path = critic_mod.write_artifact_review(
            Path.cwd(),
            artifacts=artifacts,
            verdict=verdict,
            review_text=critic_result.text,
            original_prompt=ctx.original_prompt,
            agent_id=critic.id,
        )
        if review_path is not None:
            result.text += f"\nFull review written to {review_path}"
            result.metadata["artifact_critic_review_path"] = str(review_path)
        if critic_result.is_error:
            # A failed critic run reviewed nothing: no gate (as chain and swarm).
            logger.warning("Artifact critic gate: critic pass failed: %s", critic_result.text)
            return result
        self.gate_counter.take()  # the run's gate numbering (R3); never pauses
        await self.event_bus.emit(
            CRITIC_GATE_EVENT,
            critic_mod.gate_event(
                verdict=verdict,
                critic="artifact-critic",
                scope=scope,
                step_agent=step_agent or ctx.selected_agent.id,
                files=artifacts,
                review_text=critic_result.text,
                review_path=_project_relative(review_path),
            ),
        )
        logger.info(
            "Artifact critic gate: verdict=%s (%d finding lines)",
            verdict,
            len(findings),
        )
        return result

    async def _run_deep_review_pass(
        self,
        ctx: OrchestrationContext,
        result: AgentResult,
        targets: list[tuple[Path, str]],
        *,
        pin: tuple[str, str | None] | None = None,
        main_model: str | None = None,
    ) -> AgentResult:
        """Run the 3-persona deep review on *targets* and record the register.

        Each doc gets fresh isolated persona agents (they have not seen the
        author's reasoning) via ``review.blueprint.deep_review``, which also
        writes RESULT lines to the gate ledger — the same ledger the
        ``/complete`` milestone gate checks. Failures degrade to a note;
        they never fail the turn.

        *pin* (MAE-191) is the turn's pinned ``(runtime, model | None)``: the
        personas are seated only there. Every persona run becomes a
        ``review.<persona>`` row in ``metadata["steps"]`` (after a row for the
        turn's own agent on ``main_model``) so the totals count it.
        """
        from open_maestro.review.blueprint import deep_review

        usage_rows: list[tuple[str, dict[str, Any]]] = []
        for doc, reason in targets:
            logger.info("Deep review triggered on %s (%s)", doc, reason)
            try:
                review = await deep_review(doc, project_path=Path.cwd(), pin=pin)
            except Exception as exc:  # noqa: BLE001 — review must not crash the turn
                logger.warning("Deep review failed on %s: %s", doc, exc)
                result.text += f"\n\n---\nDeep review ({doc.name}): failed to run: {exc}"
                continue
            usage_rows.extend((f"review.{p}", u) for p, u in review.persona_usage.items())
            status = "PASS" if review.passed else "FAIL"
            result.text += (
                f"\n\n---\nDeep review ({doc.name}): {status} — {reason}\n{review.register_text()}"
            )
            result.metadata.setdefault("deep_reviews", []).append(
                {
                    "doc": str(doc),
                    "reason": reason,
                    "passed": review.passed,
                    "personas": {
                        persona: verdict
                        for persona, (verdict, _fails) in review.persona_verdicts.items()
                    },
                    "errors": review.errors,
                }
            )
            logger.info(
                "Deep review on %s: %s (%d personas, %d errored)",
                doc,
                status,
                len(review.persona_verdicts),
                len(review.errors),
            )
        return self._fold_review_usage(ctx, result, usage_rows, main_model)

    async def _emit_planner_usage(self, result: AgentResult | None, model: str | None) -> None:
        """Why: MAE-219: a chain cancelled after planning must still count the
        planner call (it is a full agent turn, qa-003 D-17).
        What: emits ``runtime.completed`` for the planner pass (``agent_id``
        ``planner``) with its usage; no-op when planning made no call.
        Test: tests/test_cancelled_usage.py test_planner_usage_is_reported.
        """
        if result is None:
            return
        await self.event_bus.emit(
            "runtime.completed",
            {
                "runtime": self.runtime.runtime_name,
                "agent_id": PLANNER_ROW,
                "is_error": result.is_error,
                **call_usage(model, result),
            },
        )

    def _fold_review_usage(
        self,
        ctx: OrchestrationContext,
        result: AgentResult,
        rows: list[tuple[str, dict[str, Any]]],
        main_model: str | None,
    ) -> AgentResult:
        """Why: MAE-191 review round 2: the auto deep review's personas are
        paid runs; a single-agent turn's record must count them.
        What: with *rows*, seeds ``metadata["steps"]`` with the turn's own agent
        (``partial`` when an uncounted critic pass ran) and appends one
        ``review.<persona>`` row each, then recomputes the totals. No-op
        without rows.
        Test: tests/test_pm.py TestDeepReviewPin.
        """
        if not rows:
            return result
        entries = list(result.metadata.get("steps") or [])
        if not entries:
            agent = ctx.selected_agent
            main = step_record(
                1, pass_result(agent.id, agent, self.runtime.runtime_name, main_model, result)
            )
            if result.metadata.get("usage_partial"):
                main["partial"] = True
            entries.append(main)
        for label, usage in rows:
            entries.append(usage_row(len(entries) + 1, label, usage))
        return apply_step_totals(result, entries)

    def _select_writer_agent(self, task_description: str = "") -> AgentDefinition | None:
        """Pick the best agent to receive a write-step handoff.

        Candidates are mutating, non-read-only agents. When the task text has
        usable keywords, rank candidates with the same scoring registry.select
        uses so the writer matches the task (previously the first engineer-role
        agent in load order won regardless of the task — which handed an
        architecture write-up to visual-basic-engineer). Falls back to the
        first engineer, then any mutating agent.
        """
        candidates = [
            a for a in self.registry.list() if _agent_can_mutate(a) and not _agent_is_read_only(a)
        ]
        if not candidates:
            return None
        if task_description:
            ranked = [a for a in self.registry.select(task_description) if a in candidates]
            if ranked:
                return ranked[0]
        # Prefer engineer, then any mutating agent.
        for agent in candidates:
            if agent.role.lower() == "engineer":
                return agent
        return candidates[0]
