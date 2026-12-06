"""TurnService: one Maestro turn, callable without a terminal (MAE-110, design §7.4).

Holds the per-turn sequence that used to be inline in ``run_interactive`` in
the same order: playbook inputs, agent hint, repo clarification, task profile
and source load, runtime/model selection (with escalation confirm),
continuity/resume, handoff, ``ProjectManager.handle``, session-id
normalisation, prompt history, milestone advance, awaiting-input detection and
turn memory. The awaiting-input batch is returned on ``TurnOutcome.awaiting``
and offered once through ``io.rulings`` after the result is shown; ``HeadlessIO``
postpones (``None``), so headless callers resolve the returned batch themselves.

Every operator interaction goes through ``io`` (an ``OperatorIO``; MAE-111):
``HeadlessIO`` by default, ``TerminalIO`` in the REPL. Running ``pm.handle``
under a progress UI and showing the result are not interactions; they go
through ``renderer`` (a ``TurnRenderer``). Esc (``None`` or
``OperatorCancelled``) cancels the turn cleanly: ``TurnOutcome(cancelled=True)``.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import Awaitable, Callable, Coroutine
from pathlib import Path
from typing import Any, Protocol

from open_maestro.agents.registry import AgentRegistry
from open_maestro.awaiting_input import load as load_awaiting_input
from open_maestro.config.capabilities import (
    CapabilityRegistry,
    ConfigError,
    CostLevel,
    TaskProfile,
    project_capabilities_path,
)
from open_maestro.context.budget import ContextBudget
from open_maestro.events.bus import EventBus
from open_maestro.memory import MemoryClient
from open_maestro.milestones import (
    PromptHistoryStore,
    advance_milestone_on_prompt,
    apply_input_answers,
)
from open_maestro.orchestrator.critic import snapshot_head
from open_maestro.orchestrator.gate_hook import CRITIC_REJECTED, CriticGateHook
from open_maestro.orchestrator.load import apply_source_load, estimate_source_load
from open_maestro.orchestrator.pm import ProjectManager
from open_maestro.orchestrator.router import LLMTaskRouter
from open_maestro.runtime import quota as quota_mod
from open_maestro.runtime.base import (
    SESSION_NOT_FOUND,
    AgentConfig,
    AgentResult,
    AgentRuntime,
)
from open_maestro.runtime.factory import (
    create_runtime,
    runtime_for_model,
    select_runtime_for_task,
)
from open_maestro.search.vector_client import VectorSearchClient
from open_maestro.session.store import SessionStore
from open_maestro.turns.blocking import resolve_gate_hook
from open_maestro.turns.context import bound_run_id, new_run_id
from open_maestro.turns.flows import ask_playbook_inputs, collect_rulings
from open_maestro.turns.io import (
    ESCALATION_CONFIRM,
    HeadlessIO,
    OperatorCancelled,
    OperatorIO,
    esc_as_none,
)
from open_maestro.turns.lock import RunLock, RunLockHeld
from open_maestro.turns.models import (
    ConversationState,
    TurnOutcome,
    TurnRequest,
    TurnSettings,
)
from open_maestro.turns.prompting import (
    _HANDOFF_EXCERPT_CAP,
    _assemble_prompt,
    _build_task_profile,
    _chain_transcript,
    _handoff_excerpt,
    _is_execution_follow_up,
    _playbook_agent_hint,
    _playbook_template,
    _store_turn_memory,
    _turn_includes_history,
    _warn_if_artifact_missing,
    expected_artifact,
    missing_artifact_notice,
)
from open_maestro.turns.records import RunRecorder
from open_maestro.turns.repo_clarify import clarify_repo_path
from open_maestro.turns.usage_meter import UsageMeter

logger = logging.getLogger(__name__)

# Surfaces that always ask the repository question; the console and headless
# turns answer it themselves when the project root is the only option (MAE-212).
_ASKS_REPO_SURFACES = frozenset({"repl", "cli"})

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
CANCELLED = "Cancelled."


def config_error_notice(error: ConfigError) -> str:
    """Why: e3 S2 (DN-e3.3): a corrupt capability file used to abort an
    unpinned turn with a misleading "no backend" hint; routing now falls back
    to the packaged catalogue and says so.
    What: "capability file <file> is invalid; ..." naming the file only (the
    parser message stays in Admin > Models).
    Test: tests/test_ui_admin_models.py::test_unpinned_dry_run_launch_degrades.
    """
    return (
        f"capability file {error.file} is invalid; routing used the packaged "
        "catalogue. Fix it in Admin > Models."
    )


#: The notice (on the run record) when a Run detail follow-up's resumed
#: session is rejected and ``TurnRequest.resume_fallback`` runs instead.
RESUME_FALLBACK_NOTICE = "session could not be resumed; continued from a seeded prompt"


class TurnRenderer(Protocol):
    """Why: running ``pm.handle`` under a progress UI and showing the result
    are presentation, not operator interactions, so they stay out of OperatorIO.
    What: ``execute`` awaits ``turn()`` (the ``pm.handle`` call; raising
    ``TUICancelled`` means Esc Esc); ``present`` shows a completed turn, after
    the awaiting-input check and before the rulings, history and memory write.
    Test: StubRenderer.present sees outcome.result and history still empty.
    """

    async def execute(self, turn: TurnCall, *, turn_number: int) -> AgentResult: ...

    async def present(self, outcome: TurnOutcome, state: ConversationState) -> None: ...


class HeadlessRenderer:
    """Why/What: headless turns: a plain await (failures logged and re-raised)
    and no presentation; callers read the returned ``TurnOutcome``.
    Test: a raising runtime gives an error outcome and logs "Task handling failed".
    """

    async def execute(self, turn: TurnCall, *, turn_number: int) -> AgentResult:
        try:
            return await turn()
        except Exception:
            logger.exception("Task handling failed")
            raise

    async def present(self, outcome: TurnOutcome, state: ConversationState) -> None:
        return None


def _is_orchestrated(result: AgentResult) -> bool:
    """Why: chain and swarm results are syntheses of several runtime sessions,
    none of which is this conversation's (MAE-203).
    What: True when the result came from the chain or swarm executor.
    Test: AgentResult("x", metadata={"chain": True}) -> True; plain -> False.
    """
    return bool(result.metadata.get("chain") or result.metadata.get("swarm"))


def _resumable_chain(result: AgentResult, runtime_name: str) -> bool:
    """Why: MAE-191 + MAE-203: with the pin enforced, a chain that ran every
    step on the turn's runtime returns a session that runtime can resume, so
    discarding it would needlessly drop native continuity.
    What: True for a chain (not a swarm: its last session is one parallel
    worker's) with a session id whose every ``steps[]`` row ran on
    ``runtime_name``.
    Test: chain steps all on "fake" with runtime "fake" -> True; one on
    "kimi-cli" -> False; a swarm -> False.
    """
    if not result.metadata.get("chain") or result.metadata.get("swarm"):
        return False
    steps = result.metadata.get("steps") or []
    return (
        bool(result.session_id)
        and bool(steps)
        and all(isinstance(s, dict) and s.get("runtime") == runtime_name for s in steps)
    )


def _unresumable_session(result: AgentResult, session_id: str | None) -> str | None:
    """Why: a resume the runtime rejected as an unknown session is recoverable
    by starting fresh; any other error is not (MAE-203).
    What: the session id when this turn resumed ``session_id`` and the runtime
    flagged the result ``SESSION_NOT_FOUND``; else None.
    Test: an is_error result with metadata {SESSION_NOT_FOUND: "s"} and
    session_id "s" -> "s"; session_id None -> None.
    """
    if session_id is None or not result.is_error:
        return None
    return session_id if result.metadata.get(SESSION_NOT_FOUND) else None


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
        io: OperatorIO | None = None,
        *,
        renderer: TurnRenderer | None = None,
        runtime_factory: RuntimeFactory = create_runtime,
        critic_gate_hook: CriticGateHook | None = None,
    ) -> None:
        """Why/What: constructor injection of every collaborator a turn touches;
        ``io`` defaults to ``HeadlessIO()``, ``renderer`` to ``HeadlessRenderer()``.
        ``critic_gate_hook`` (e2 B1.4, DN-e2-3) answers a chain paused on a
        critic BLOCK; precedence explicit > io-derived (only with
        ``settings.critic_blocking`` and an IO that answers without the
        terminal, never ``TerminalIO``) > None.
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
        self.io: OperatorIO = io or HeadlessIO()
        self.renderer: TurnRenderer = renderer or HeadlessRenderer()
        self.runtime_factory = runtime_factory
        self.critic_gate_hook: CriticGateHook | None = resolve_gate_hook(
            critic_gate_hook, blocking=settings.critic_blocking, io=self.io
        )

    async def run(
        self,
        req: TurnRequest,
        state: ConversationState,
        *,
        run_id: str | None = None,
        on_started: Callable[[str], Awaitable[None]] | None = None,
    ) -> TurnOutcome:
        """Why: one entry point per turn, with a run id later stories can tag.
        What: sets the ``run_id`` contextvar for the duration (``run_id`` given,
        else a new ULID: the console answers 202 with it before the turn runs),
        takes the project run lock (a held lock: warning notify +
        ``executed=False`` error outcome, no run record) and runs the turn.
        ``on_started(run_id)`` is awaited once the lock is held and the run
        record is open (so its events reach the ``.ndjson`` sidecar), before
        the turn body; the REPL passes neither argument. A ``UsageMeter``
        publishes ``run.usage`` while the turn runs (e2.1 S2).
        Test: the fake runtime sees run_id.get() == outcome.run_id; None after;
        run(..., run_id="X") records X.
        """
        rid = run_id or new_run_id()
        with bound_run_id(rid):
            # MAE-116: one run per project across surfaces; refuse, never wait.
            try:
                lock = RunLock(self.project_root).acquire(req.surface, rid)
            except RunLockHeld as held:
                await self.io.notify("warning", held.message)
                return TurnOutcome(run_id=rid, error=held.message)
            # MAE-113: runs/<id>.yaml (+ .ndjson event log, .md result). The
            # lock is released on any exit, CancelledError included.
            recorder = RunRecorder.for_turn(
                self.project_root, self.bus, rid, req, state, dry_run=self._dry_run(req)
            )
            # e2.1 S2: live run.usage frames, inside the record so they reach .ndjson.
            with lock, recorder as record, UsageMeter(self.bus, rid) as meter:
                # DN-e2-6: HEAD at open, the artifact diff base. Read off the
                # loop, after the record is open (the console has answered 202
                # and the SPA is already fetching it), then written at once, so
                # a killed run keeps its base and "Diff since this run" works
                # mid-run. Best-effort: the run goes on without it.
                try:
                    record.record.git_head = await asyncio.to_thread(
                        snapshot_head, self.project_root
                    )
                    recorder.store.open(record.record)
                except Exception as exc:
                    logger.warning("Run %s: could not record git_head: %s", rid, exc)
                if on_started is not None:
                    await on_started(rid)
                record.outcome = await self._run(req, state, rid)
                await meter.finish(record.outcome.result)
                return record.outcome

    def _dry_run(self, req: TurnRequest) -> bool:
        """Why: a dry run may be asked per turn (``/dry``, ``/plan``) or for the
        whole process (``--dry-run``, ``--show-plan``); both skip the model call.
        What: True when any of the four flags is set.
        Test: _dry_run(TurnRequest("x", show_plan=True)) is True.
        """
        s = self.settings
        return req.dry_run or req.show_plan or s.dry_run or s.show_plan

    async def _config_notice(self, notice: str | None) -> None:
        """Why: e3 S2 (DN-e3.3): a turn routed or pinned while a capability file
        is invalid says so once on its record (QA F-5, critique L7).
        What: emits ``notice`` as a warning ``notice`` event; nothing when None.
        Test: tests/test_ui_admin_models.py::test_unpinned_dry_run_launch_degrades.
        """
        if notice is not None:
            await self.bus.emit("notice", {"level": "warning", "message": notice})

    async def _abort(self, rid: str, *messages: str) -> TurnOutcome:
        """Why/What: early stop before ``pm.handle``: notify each line as an
        error and return an error outcome. Test: error == first message."""
        for message in messages:
            await self.io.notify("error", message)
        return TurnOutcome(run_id=rid, error=messages[0])

    async def _artifact_warning(
        self, prompt: str, task: str, result: AgentResult, *, dry_run: bool
    ) -> str | None:
        """Why: MAE-239 (D-29): a chain whose writer never wrote completed
        silently; the console showed ``completed`` and nothing else.
        What: a completed (not dry-run) chain/swarm whose current *task* names
        an artifact that does not exist gets "WARNING: expected artifact <t>
        not written"; any other turn keeps the no-write-handoff check on the
        assembled *prompt*. Either warning also emits a warning ``notice`` on
        the run, so the console shows single-agent handoffs too.
        Test: tests/test_chain_writer_assignment.py
        test_chain_turn_without_artifact_gets_warning_and_notice,
        test_single_agent_handoff_warning_emits_notice.
        """
        if dry_run or not _is_orchestrated(result):
            warning = _warn_if_artifact_missing(prompt, result.text, self.project_root)
            target = expected_artifact(prompt)
        else:
            warning = _warn_if_artifact_missing(
                task, result.text, self.project_root, expect_written=True
            )
            target = expected_artifact(task)
        if warning is not None and target is not None:
            await self.bus.emit(
                "notice", {"level": "warning", "message": missing_artifact_notice(target)}
            )
        return warning

    async def _record_notice(self, message: str) -> None:
        """Why: an answer the operator did not give must show in the run record.
        What: emits ``notice {level: info, message}`` on the turn bus (the run id
        is stamped from the contextvar, so ``RunRecorder`` keeps it).
        Test: a ui turn auto-answering repo.clarify has the notice in record.notices."""
        await self.bus.emit("notice", {"level": "info", "message": message})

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
        root = self.project_root
        if req.prompt_id is not None:
            template = _playbook_template(req.prompt_id, root)
            if req.input_answers is None:
                user_input = await ask_playbook_inputs(
                    self.io, root, req.prompt_id, template, user_input
                )
            elif template is not None and template.inputs:
                user_input = apply_input_answers(user_input, template.inputs, req.input_answers)
            hint = _playbook_agent_hint(req.prompt_id, root)
            if hint:
                try:
                    self.registry.get(hint)
                    turn_agent_id = hint
                except KeyError:
                    await self.io.notify(
                        "info", f"→ Playbook agent hint '{hint}' not in registry; routing normally"
                    )

        # Ask for repo location when an analysis task's target is ambiguous.
        # Playbook prompts queued by /next are already scoped to the current
        # project, so skip the clarification unless they contain an explicit URL
        # or filesystem path. Synthesized awaiting-input rulings are lead prose
        # that routinely names project files — never clarify those. The
        # console and headless turns serve one project: when its root is the
        # only sensible answer they skip the question and record a notice
        # (MAE-212, F-1), docs-only playbook prompts included (MAE-240); a URL
        # or several paths still ask (Inbox card).
        if not req.synthesized:
            auto = None if req.surface in _ASKS_REPO_SURFACES else self._record_notice
            user_input, _ = await clarify_repo_path(
                self.io,
                user_input,
                state.history,
                self.memory,
                root,
                from_playbook=req.from_playbook,
                on_auto_answer=auto,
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
        config_error = CapabilityRegistry.load_checked(
            project_path=project_capabilities_path(self.project_root)
        )[1]
        notice = config_error_notice(config_error) if config_error is not None else None
        if turn_runtime is not None:
            await self._config_notice(notice)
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
                # Both causes, the file first, and the notice only once (F-5, L7).
                return await self._abort(
                    rid, f"Error: {exc}", f"{notice} {hint}" if notice else hint
                )
            await self._config_notice(notice)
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
                return await self._abort(
                    rid, f"Error: {exc}", "No local or frontier model can handle this task."
                )
            # default=True: Enter escalates, as the REPL's confirm always did.
            approved = await esc_as_none(
                self.io.confirm(
                    ESCALATION_CONFIRM,
                    "No capable local model found. "
                    f"Escalate to {frontier_runtime}/{frontier_model}?",
                    default=True,
                )
            )
            if approved is None:
                await self.io.notify("error", "Escalation cancelled.")
                return TurnOutcome(run_id=rid, cancelled=True)
            if not approved:
                return await self._abort(rid, "Escalation declined. Keeping the previous state.")
            selected_runtime, selected_model = frontier_runtime, frontier_model
            if turn_model is None:
                turn_model = selected_model
            await self.io.notify("info", f"Escalating to {selected_runtime}/{turn_model}.")
        else:
            await self._config_notice(notice)
        return selected_runtime, selected_model if turn_model is None else turn_model

    async def _run(self, req: TurnRequest, state: ConversationState, rid: str) -> TurnOutcome:
        """Why/What: the turn body (see module docstring for the sequence).
        Test: see TurnService."""
        s = self.settings
        state.turn += 1
        # Only the pre-execution dialogues may cancel this way: once pm.handle
        # has run, the session and history are already advanced.
        try:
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
        except OperatorCancelled:  # Esc in a dialogue that has no message of its own
            await self.io.notify("info", CANCELLED)
            return TurnOutcome(run_id=rid, cancelled=True)
        if isinstance(selected, TurnOutcome):
            return selected
        turn_runtime, turn_model = selected

        # Continuity strategy for this turn: a native session resume carries
        # the conversation in the backend, so the prompt is current-task-only;
        # a fresh session needs the transcript injected for continuity.
        # (`_turn_includes_history` is False exactly when a healthy same-
        # runtime session exists and will be resumed.)
        # MAE-227 (qa-003 D-21): a console turn with chain on plans a chain
        # instead of resuming; its steps run in fresh sessions, so a capped
        # transcript (``_chain_transcript``) carries the conversation
        # (pm.handle only chains when not resuming). The REPL and the CLI keep
        # native resume, as does a session with no transcript to carry; then
        # pm.handle records that the chain was skipped.
        chain_fresh = req.chain and req.surface == "ui" and bool(state.history)
        include_history = chain_fresh or _turn_includes_history(state, turn_runtime)
        effective_session_id = None if include_history else state.session_id
        history = (
            _chain_transcript(state.history, s.chain_transcript_turns)
            if chain_fresh
            else state.history
            if include_history
            else []
        )
        if req.resume is not None:
            # e2.1 S3 (H-2): a Run detail follow-up resumes its source run's
            # session, not the conversation's; the backend holds the context.
            effective_session_id, history = req.resume[0], []
        dry_run = self._dry_run(req)

        # MSTRO-113: execution-style follow-ups ("ok, proceed with the
        # recommended next steps") get the prior turn's output injected
        # explicitly.  Native resume carries the conversation but models can
        # lose anchoring in a long resumed thread and produce adjacent work
        # instead of executing the stated recommendations.
        handoff_input = user_input
        # Not for a resumed earlier run (e2.1 S3): its session holds its own
        # output; the conversation's last output may be another run's.
        if (
            not dry_run
            and req.resume is None
            and state.prior_turn_output
            and _is_execution_follow_up(user_input)
        ):
            handoff_input = (
                f"{user_input}\n\n[Previous turn's output — act on this]\n"
                f"{_handoff_excerpt(state.prior_turn_output)}"
            )

        prompt = _assemble_prompt(handoff_input, history)
        if req.resume is None and req.resume_fallback:  # seeded follow-up: no session to resume
            prompt = req.resume_fallback
        logger.debug(
            "Assembled prompt: %s bytes, history turns=%d, resume=%s",
            len(prompt.encode()),
            len(history),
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
            return await self._abort(rid, f"Runtime '{runtime.runtime_name}' is not available")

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
            critic_gate_hook=self.critic_gate_hook,
        )

        outcome = TurnOutcome(run_id=rid, runtime=turn_runtime, model=turn_model, executed=True)

        def handle_with(turn_prompt: str, session_id: str | None) -> TurnCall:
            """The ``pm.handle`` call for one attempt (a retry passes no session)."""

            def handle() -> Coroutine[Any, Any, AgentResult]:
                return pm.handle(
                    turn_prompt,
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
                    session_id=session_id,
                    resume=session_id is not None,
                    dry_run=dry_run,
                    chain=req.chain,
                    swarm=req.swarm,
                    runtime_config=runtime_config,
                    prefer_local=req.prefer_local,
                    # MAE-191: an explicit runtime/model pin binds every chain
                    # step, critic pass and swarm worker, not just the first
                    # agent; the SESSION_NOT_FOUND retry keeps it too.
                    pin_runtime=req.runtime is not None or req.model is not None,
                )

            return handle

        turn_started = time.time()
        try:
            result = await self.renderer.execute(
                handle_with(prompt, effective_session_id), turn_number=state.turn
            )
            dead_session = _unresumable_session(result, effective_session_id)
            if dead_session is not None:
                # MAE-203: the backend does not know the session (a chain's
                # step session, another project's, an expired one). Drop it and
                # retry once as a fresh session; the transcript carries the
                # conversation instead of the native resume.
                await self.io.notify(
                    "warning",
                    RESUME_FALLBACK_NOTICE
                    if req.resume_fallback
                    else f"session {dead_session} could not be resumed; started a new session",
                )
                state.session_id = state.session_runtime = None
                prompt = req.resume_fallback or _assemble_prompt(handoff_input, state.history)
                result = await self.renderer.execute(
                    handle_with(prompt, None), turn_number=state.turn
                )
        except OperatorCancelled:  # Esc Esc (TUICancelled); the renderer said so
            outcome.cancelled = True
            return outcome
        except asyncio.CancelledError:
            task = asyncio.current_task()
            if task is not None and task.cancelling():
                raise  # the caller is being cancelled, not just this turn
            # An inner cancellation nobody announced: say so once (#23 review).
            await self.io.notify("info", CANCELLED)
            outcome.cancelled = True
            return outcome
        except Exception as exc:
            outcome.error = str(exc)
            return outcome

        outcome.result = result
        # MAE-191/200: report what actually ran. A quota fallback may swap the
        # model (on the pinned runtime only, for a pinned turn) or, unpinned,
        # the runtime too; the record must not keep the pre-fallback values.
        fallback = result.metadata.get("model_fallback")
        if isinstance(fallback, dict):
            outcome.runtime = fallback.get("runtime") or pm.runtime.runtime_name
            outcome.model = fallback.get("model") or outcome.model
        outcome.artifact_warning = await self._artifact_warning(
            prompt, user_input, result, dry_run=dry_run
        )

        if (
            not dry_run
            and _is_orchestrated(result)
            and not _resumable_chain(result, pm.runtime.runtime_name)
        ):
            # MAE-203: a chain/swarm result carries its last step's session id,
            # owned by that step's runtime and agent, not by this conversation;
            # resuming it later fails ("No conversation found"). The earlier
            # session no longer holds the latest turn either, so the next turn
            # starts fresh with the transcript.
            state.session_id = state.session_runtime = None
        elif not dry_run and result.session_id:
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
        # milestone status if appropriate. A chain stopped at a rejected critic
        # gate did not run the prompt (e2 B1.4, DN-e2-2): neither happens.
        rejected = result.metadata.get("error") == CRITIC_REJECTED
        if (
            not dry_run
            and not rejected
            and req.prompt_id
            and state.current_epic_id
            and state.current_milestone_id
        ):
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
                    self.project_root,
                    state.current_epic_id,
                    state.current_milestone_id,
                    # MAE-205: the console never generates epics as a side effect.
                    auto_populate=req.surface != "ui",
                )
            except Exception as exc:
                logger.debug("Failed to advance milestone status: %s", exc)

        # Awaiting-input handshake: an agent that ended its turn with
        # questions wrote a marker. Only markers written during this turn
        # count; they are asked through ``io.rulings`` after the result is shown.
        if not dry_run:
            try:
                outcome.awaiting = load_awaiting_input(self.project_root, since=turn_started)
            except Exception as exc:  # never break the turn on a bad marker
                logger.warning("awaiting-input check failed: %s", exc)

        await self.renderer.present(outcome, state)
        if outcome.awaiting is not None:
            await collect_rulings(self.io, self.project_root, outcome.awaiting, state)

        state.history.append({"role": "user", "content": user_input})
        state.history.append({"role": "assistant", "content": result.text})

        if not dry_run and self.memory is not None:
            await _store_turn_memory(state, result, self.memory)
        return outcome
