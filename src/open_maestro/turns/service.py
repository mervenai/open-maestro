"""TurnService: one Maestro turn, callable without a terminal (MAE-110, design §7.4).

Holds the per-turn sequence that used to be inline in ``run_interactive`` in
the same order: playbook inputs, agent hint, repo clarification, task profile
and source load, runtime/model selection (with escalation confirm),
continuity/resume, handoff, ``ProjectManager.handle``, session-id
normalisation, prompt history, milestone advance, awaiting-input detection and
turn memory. It never asks awaiting-input questions: the batch is returned on
``TurnOutcome.awaiting`` for the caller to resolve.

Every operator interaction goes through ``io`` (``HeadlessPrompts`` by
default; the REPL passes ``interactive.TerminalPrompts``). MAE-111 replaces
that seam with the ``OperatorIO`` protocol.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import Callable, Coroutine
from pathlib import Path
from typing import Any

from open_maestro.agents.registry import AgentRegistry
from open_maestro.awaiting_input import load as load_awaiting_input
from open_maestro.config.capabilities import CostLevel, TaskProfile
from open_maestro.context.budget import ContextBudget
from open_maestro.events.bus import EventBus
from open_maestro.memory import MemoryClient
from open_maestro.milestones import (
    PromptHistoryStore,
    advance_milestone_on_prompt,
    apply_input_answers,
)
from open_maestro.orchestrator.load import apply_source_load, estimate_source_load
from open_maestro.orchestrator.pm import ProjectManager
from open_maestro.orchestrator.router import LLMTaskRouter
from open_maestro.runtime import quota as quota_mod
from open_maestro.runtime.base import AgentConfig, AgentResult, AgentRuntime
from open_maestro.runtime.factory import (
    create_runtime,
    runtime_for_model,
    select_runtime_for_task,
)
from open_maestro.search.vector_client import VectorSearchClient
from open_maestro.session.store import SessionStore
from open_maestro.turns.context import new_run_id
from open_maestro.turns.context import run_id as run_id_var
from open_maestro.turns.models import (
    ConversationState,
    TUICancelled,
    TurnOutcome,
    TurnRequest,
    TurnSettings,
)
from open_maestro.turns.prompting import (
    _HANDOFF_EXCERPT_CAP,
    _assemble_prompt,
    _build_task_profile,
    _handoff_excerpt,
    _is_execution_follow_up,
    _playbook_agent_hint,
    _playbook_template,
    _store_turn_memory,
    _turn_includes_history,
    _warn_if_artifact_missing,
)
from open_maestro.turns.records import RunRecorder

logger = logging.getLogger(__name__)

RuntimeFactory = Callable[..., AgentRuntime]
TurnCall = Callable[[], Coroutine[Any, Any, AgentResult]]

_SESSION_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.IGNORECASE
)
_NO_BACKEND_HINT = (
    "Check that a backend is installed and configured "
    "(kimi, claude, openai SDK, or a local endpoint via OPENAI_BASE_URL)."
)
_NO_LOCAL_HINT = (
    "No local models are available. Start Ollama or set "
    "OPENAI_BASE_URL to a local OpenAI-compatible endpoint "
    "(e.g., http://localhost:11434/v1)."
)


class HeadlessPrompts:
    """Why: the turn has four operator touch-points (playbook inputs, repo
    clarification, escalation confirm, executing ``pm.handle`` under a
    progress UI) plus notices; a headless caller must not block on a terminal.
    What: non-interactive defaults: inputs and prompts pass through unchanged,
    escalation is declined, notices go to the log, execution is a plain await.
    ``interactive.TerminalPrompts`` overrides each with the questionary
    helpers. Raising ``TUICancelled`` from any method means "operator cancelled".
    Test: TurnService with ``io=None`` and a prefer-local miss returns an
    ``error`` outcome without prompting.
    """

    async def ask_playbook_inputs(self, prompt_id: str, prompt_text: str) -> str:
        """Why/What: headless has no one to ask; returns the text unchanged.
        Test: ask_playbook_inputs("p", "x {a}") == "x {a}"."""
        return prompt_text

    async def maybe_clarify_repo_path(
        self,
        prompt: str,
        history: list[dict[str, str]],
        memory: MemoryClient | None,
        from_playbook: bool = False,
    ) -> tuple[str, Path | None]:
        """Why/What: no clarification headless; returns (prompt, None).
        Test: maybe_clarify_repo_path("x", [], None) == ("x", None)."""
        return prompt, None

    async def confirm_escalation(self, runtime: str, model: str) -> bool:
        """Why/What: never escalate to a frontier model without a human; False.
        Test: confirm_escalation("claude-cli", "opus") is False."""
        return False

    def notify(self, message: str, *, error: bool = False) -> None:
        """Why/What: user-facing notice mid-turn; headless logs it (warning if error).
        Test: caplog shows the message at WARNING when error=True."""
        logger.log(logging.WARNING if error else logging.INFO, "%s", message)

    async def execute(self, turn: TurnCall, *, turn_number: int) -> AgentResult:
        """Why/What: run ``turn()`` (the ``pm.handle`` call); logs and re-raises
        failures. Test: a raising runtime gives an error outcome and logs
        "Task handling failed"."""
        try:
            return await turn()
        except Exception:
            logger.exception("Task handling failed")
            raise

    async def present(self, outcome: TurnOutcome, state: ConversationState) -> None:
        """Why: the REPL shows the result and asks awaiting-input questions
        before the turn's memory write, as it always has; headless callers read
        the returned ``TurnOutcome`` instead.
        What: called once per completed turn, after the awaiting-input check and
        before the history append and memory write. No-op here.
        Test: StubPrompts.present sees outcome.result and history still empty."""


def _normalize_session_id(sid: str) -> str:
    """Why: some runtimes return ``session_<uuid>``; resume needs the bare uuid.
    What: strips the ``session_`` prefix only when the remainder is a uuid.
    Test: "session_<uuid>" -> "<uuid>"; "session_abc" and "golden-1" unchanged.
    """
    if sid.startswith("session_") and _SESSION_UUID_RE.match(sid[8:]):
        return sid[8:]
    return sid


class TurnService:
    """Why: the REPL and a future web API must drive the same turn pipeline.
    What: ``run(req, state)`` executes one turn against injected collaborators,
    mutates ``state`` exactly as the REPL did, and returns a ``TurnOutcome``.
    Test: tests/test_turn_service.py (hint routing, escalation, awaiting batch,
    prompt history, milestone advance, run_id, cancellation).
    """

    def __init__(
        self,
        project_root: Path,
        settings: TurnSettings,
        registry: AgentRegistry,
        memory: MemoryClient | None,
        session_store: SessionStore,
        search: VectorSearchClient | None,
        budget: ContextBudget,
        bus: EventBus,
        io: HeadlessPrompts | None = None,
        *,
        runtime_factory: RuntimeFactory = create_runtime,
    ) -> None:
        """Why/What: constructor injection of every collaborator a turn touches.
        Test: TurnService(tmp, TurnSettings(), registry, None, store, None,
        ContextBudget(), EventBus()) runs a turn with the fake runtime factory."""
        self.project_root = project_root
        self.settings = settings
        self.registry = registry
        self.memory = memory
        self.session_store = session_store
        self.search = search
        self.budget = budget
        self.bus = bus
        self.io = io or HeadlessPrompts()
        self.runtime_factory = runtime_factory

    async def run(self, req: TurnRequest, state: ConversationState) -> TurnOutcome:
        """Why: one entry point per turn, with a run id later stories can tag.
        What: sets the ``run_id`` contextvar for the duration and runs the turn.
        Test: the fake runtime sees run_id.get() == outcome.run_id; None after.
        """
        rid = new_run_id()
        token = run_id_var.set(rid)
        try:
            # MAE-113: runs/<id>.yaml (+ .ndjson event log, .md result).
            with RunRecorder.for_turn(self.project_root, self.bus, rid, req, state) as record:
                record.outcome = await self._run(req, state, rid)
                return record.outcome
        finally:
            run_id_var.reset(token)

    def _abort(self, rid: str, *messages: str) -> TurnOutcome:
        """Why/What: early stop before ``pm.handle``: notify each line on stderr
        and return an error outcome. Test: error == first message."""
        for message in messages:
            self.io.notify(message, error=True)
        return TurnOutcome(run_id=rid, error=messages[0])

    async def _resolve_input(
        self, req: TurnRequest, state: ConversationState
    ) -> tuple[str, str | None]:
        """Why: playbook inputs, the agent hint and repo clarification all
        rewrite the task before profiling.
        What: returns (user_input, agent_id) for the turn.
        Test: a prompt whose template has agent_hint "analyst" returns "analyst".
        """
        user_input = req.text
        # Honor the playbook's agent_hint for a selected prompt: the author
        # already chose the agent, so skip the LLM router for this turn. A
        # hint naming an unknown agent falls through to routing as before.
        turn_agent_id = req.agent_id
        if req.prompt_id is not None:
            if req.input_answers is None:
                user_input = await self.io.ask_playbook_inputs(req.prompt_id, user_input)
            else:
                template = _playbook_template(req.prompt_id)
                if template is not None and template.inputs:
                    user_input = apply_input_answers(user_input, template.inputs, req.input_answers)
            hint = _playbook_agent_hint(req.prompt_id)
            if hint:
                try:
                    self.registry.get(hint)
                    turn_agent_id = hint
                except KeyError:
                    self.io.notify(
                        f"→ Playbook agent hint '{hint}' not in registry; routing normally"
                    )

        # Ask for repo location when an analysis task's target is ambiguous.
        # Playbook prompts queued by /next are already scoped to the current
        # project, so skip the clarification unless they contain an explicit URL
        # or filesystem path. Synthesized awaiting-input rulings are lead prose
        # that routinely names project files — never clarify those.
        if not req.synthesized:
            user_input, _ = await self.io.maybe_clarify_repo_path(
                user_input, state.history, self.memory, from_playbook=req.from_playbook
            )
        return user_input, turn_agent_id

    async def _select_runtime(
        self, req: TurnRequest, profile: TaskProfile, rid: str
    ) -> tuple[str, str | None] | TurnOutcome:
        """Why: pick the cheapest backend that can handle this task profile,
        unless the user pinned a runtime/model; prefer-local misses ask before
        escalating to a frontier model.
        What: returns (runtime, model) or an aborted ``TurnOutcome``.
        Test: prefer_local + no local model + confirm True -> the frontier pair.
        """
        s = self.settings
        turn_runtime, turn_model = req.runtime, req.model
        if turn_runtime is None and turn_model is not None:
            # A pinned model implies its runtime: without this the router
            # picked any runtime and the alias resolved against the wrong
            # backend (or failed there). Unknown pins fall through to the
            # router unchanged.
            turn_runtime = runtime_for_model(turn_model)
        if turn_runtime is not None:
            return turn_runtime, turn_model
        max_cost_level = CostLevel(s.max_cost_level) if s.max_cost_level else None
        try:
            selected_runtime, selected_model = select_runtime_for_task(
                profile,
                latency_tolerance=s.latency_tolerance,
                max_cost_level=max_cost_level,
                # No cost floor: capability scoring already enforces
                # minimum reasoning/coding bars, so cheap capable models
                # (e.g. DeepSeek-Flash) take routine tasks and premium
                # tiers keep deep-reasoning work.
                min_cost_level=CostLevel.LOW,
                prefer_local=req.prefer_local or s.prefer_local,
                # Skip models whose quota died earlier this session.
                exclude=quota_mod.exhausted(),
            )
        except RuntimeError as exc:
            if not req.prefer_local:
                hint = _NO_LOCAL_HINT if s.prefer_local else _NO_BACKEND_HINT
                return self._abort(rid, f"Error: {exc}", hint)
            # Ask permission before escalating to a frontier (cloud) model.
            try:
                frontier_runtime, frontier_model = select_runtime_for_task(
                    profile,
                    latency_tolerance=s.latency_tolerance,
                    max_cost_level=max_cost_level,
                    prefer_local=False,
                    exclude=quota_mod.exhausted(),
                )
            except RuntimeError:
                return self._abort(
                    rid, f"Error: {exc}", "No local or frontier model can handle this task."
                )
            try:
                approved = await self.io.confirm_escalation(frontier_runtime, frontier_model)
            except TUICancelled:
                return self._abort(rid, "Escalation cancelled.")
            if not approved:
                return self._abort(rid, "Escalation declined. Keeping the previous state.")
            selected_runtime, selected_model = frontier_runtime, frontier_model
            if turn_model is None:
                turn_model = selected_model
            self.io.notify(f"Escalating to {selected_runtime}/{turn_model}.")
        return selected_runtime, selected_model if turn_model is None else turn_model

    async def _run(self, req: TurnRequest, state: ConversationState, rid: str) -> TurnOutcome:
        """Why/What: the turn body (see module docstring for the sequence).
        Test: see TurnService."""
        s = self.settings
        state.turn += 1
        user_input, turn_agent_id = await self._resolve_input(req, state)

        profile = _build_task_profile(user_input, req, s)
        # Measure source load (artifacts/repos touched) and raise the
        # profile's requirements before runtime selection, so heavy turns
        # are excluded from cheap light-reasoning models by the hard bars.
        load = estimate_source_load(user_input, self.project_root)
        profile = apply_source_load(
            profile, load, reasoning_overridden=bool(req.reasoning or s.reasoning)
        )

        selected = await self._select_runtime(req, profile, rid)
        if isinstance(selected, TurnOutcome):
            return selected
        turn_runtime, turn_model = selected

        # Continuity strategy for this turn: a native session resume carries
        # the conversation in the backend, so the prompt is current-task-only;
        # a fresh session needs the transcript injected for continuity.
        # (`_turn_includes_history` is False exactly when a healthy same-
        # runtime session exists and will be resumed.)
        include_history = _turn_includes_history(state, turn_runtime)
        effective_session_id = None if include_history else state.session_id
        dry_run = req.dry_run or req.show_plan or s.dry_run or s.show_plan

        # MSTRO-113: execution-style follow-ups ("ok, proceed with the
        # recommended next steps") get the prior turn's output injected
        # explicitly.  Native resume carries the conversation but models can
        # lose anchoring in a long resumed thread and produce adjacent work
        # instead of executing the stated recommendations.
        handoff_input = user_input
        if not dry_run and state.prior_turn_output and _is_execution_follow_up(user_input):
            handoff_input = (
                f"{user_input}\n\n[Previous turn's output — act on this]\n"
                f"{_handoff_excerpt(state.prior_turn_output)}"
            )

        prompt = _assemble_prompt(handoff_input, state.history if include_history else [])
        logger.debug(
            "Assembled prompt: %s bytes, history turns=%d, resume=%s",
            len(prompt.encode()),
            len(state.history) if include_history else 0,
            bool(effective_session_id),
        )

        runtime_config = AgentConfig(extra={"api_key": s.api_key, "base_url": s.base_url})
        runtime = self.runtime_factory(turn_runtime, config=runtime_config)
        # Wire the orchestration event bus into runtimes that can emit events.
        # Without this, tool.call/runtime.working events from the openai-sdk
        # backend are lost to a separate default event bus.
        if hasattr(runtime, "_event_bus"):
            runtime._event_bus = self.bus

        if not runtime.is_available() and not (req.dry_run or req.show_plan):
            return self._abort(rid, f"Runtime '{runtime.runtime_name}' is not available")

        router = (
            None
            if s.no_llm_route or dry_run
            else LLMTaskRouter(runtime=runtime, model=turn_model or "fast")
        )
        pm = ProjectManager(
            runtime=runtime,
            registry=self.registry,
            memory=self.memory if not s.no_memory else None,
            search=self.search,
            router=router,
            session_store=self.session_store,
            context_budget=self.budget,
            event_bus=self.bus,
        )

        outcome = TurnOutcome(run_id=rid, runtime=turn_runtime, model=turn_model, executed=True)

        def handle() -> Coroutine[Any, Any, AgentResult]:
            return pm.handle(
                prompt,
                agent_id=turn_agent_id,
                task_profile=profile,
                model=turn_model,
                allowed_tools=s.allowed_tools,
                blocked_tools=s.block_tools,
                read_only=req.read_only,
                permission_mode=req.permission_mode or s.permission_mode,
                deny_dangerous=s.deny_dangerous,
                max_turns=s.max_turns,
                mcp_servers=s.mcp_servers,
                session_id=effective_session_id,
                resume=effective_session_id is not None,
                dry_run=dry_run,
                chain=req.chain,
                swarm=req.swarm,
                runtime_config=runtime_config,
                prefer_local=req.prefer_local,
            )

        turn_started = time.time()
        try:
            result = await self.io.execute(handle, turn_number=state.turn)
        except TUICancelled:
            outcome.cancelled = True
            return outcome
        except asyncio.CancelledError:
            task = asyncio.current_task()
            if task is not None and task.cancelling():
                raise  # the caller is being cancelled, not just this turn
            outcome.cancelled = True
            return outcome
        except Exception as exc:
            outcome.error = str(exc)
            return outcome

        outcome.result = result
        outcome.artifact_warning = _warn_if_artifact_missing(prompt, result.text, self.project_root)

        if not dry_run and result.session_id:
            state.session_id = _normalize_session_id(result.session_id)
            # Record the runtime that actually owns the returned session — the
            # orchestrator may have fallen back to a different runtime than the
            # one selected for the turn, and resume eligibility depends on this.
            state.session_runtime = pm.runtime.runtime_name
            outcome.session_id = state.session_id

        # MSTRO-113: keep the tail of this turn's output for handoff to an
        # execution-style follow-up, even if the session id was not returned.
        if not dry_run and result.text:
            state.prior_turn_output = result.text[-_HANDOFF_EXCERPT_CAP:]

        # Record that a suggested playbook prompt was executed and advance the
        # milestone status if appropriate.
        if not dry_run and req.prompt_id and state.current_epic_id and state.current_milestone_id:
            try:
                PromptHistoryStore(self.project_root).record(
                    epic_id=state.current_epic_id,
                    milestone_id=state.current_milestone_id,
                    prompt_id=req.prompt_id,
                    prompt_title=req.prompt_title or req.prompt_id,
                    edited=req.edited,
                )
            except Exception as exc:
                logger.warning("Failed to record prompt run history: %s", exc)
            try:
                outcome.milestone_update = advance_milestone_on_prompt(
                    self.project_root, state.current_epic_id, state.current_milestone_id
                )
            except Exception as exc:
                logger.debug("Failed to advance milestone status: %s", exc)

        # Awaiting-input handshake: an agent that ended its turn with
        # questions wrote a marker. Only markers written during this turn
        # count; the service never asks them (``io.present`` or the caller does).
        if not dry_run:
            try:
                outcome.awaiting = load_awaiting_input(self.project_root, since=turn_started)
            except Exception as exc:  # never break the turn on a bad marker
                logger.warning("awaiting-input check failed: %s", exc)

        await self.io.present(outcome, state)

        state.history.append({"role": "user", "content": user_input})
        state.history.append({"role": "assistant", "content": result.text})

        if not dry_run and self.memory is not None:
            await _store_turn_memory(state, result, self.memory)
        return outcome
