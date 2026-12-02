"""``RunManager``: one console turn at a time (MAE-126, design §7.8).

- **Single flight.** One ``asyncio.Task`` per console process. ``start`` refuses
  (``RunInProgress``, HTTP 409) while this console has a run, or while another
  process holds ``.open-maestro/run.lock`` with a live pid. The check and the
  task creation have no ``await`` between them, so two POSTs cannot both win.
  ``TurnService.run`` still takes the lock itself (``surface="ui"``); a race
  with another process that slips past the pre-check ends as
  ``run.completed {status: "refused"}`` with no run record.
- **Session continuity.** One ``ConversationState`` for the process, as in the
  REPL: each turn resumes the previous backend session when the runtime matches.
  A chain/swarm turn leaves no session to resume, a resume the runtime rejects
  is retried once fresh (``TurnService``), and ``reset_session`` (``POST
  /api/session/reset``) starts over (MAE-203).
- **Events.** ``run.started {run_id, prompt_id, agent, model, runtime, surface}``
  is emitted inside the turn (after the run record opens), so the run's
  ``.ndjson`` sidecar and SSE both get it. ``run.completed {run_id, status,
  tokens, cost, awaiting, ...}`` is emitted when ``TurnService.run`` returns,
  from the finalised record, and appended to the sidecar too. A run that left
  awaiting-input questions is followed by ``awaiting.updated {count,
  source_run_id}`` (outside the run, for the Inbox badge).
- **Cancel** is ``task.cancel()``: the same as Esc Esc in the REPL; the
  claude-cli runtime kills its child on ``CancelledError``; the run record
  ends ``cancelled`` and the lock is released.
- **Follow-up queue (depth 1).** Rulings posted while their own source run is
  still finishing are queued behind it and start when it ends. A follow-up
  with no runtime is pinned, when it starts, to the runtime that owns the
  conversation's backend session (resume needs it).
- **Shutdown** drops the queue, cancels the active run and waits for its record
  to be finalised.

Scripted demo turns (DN-11): runtimes are built per turn, so the scripted
runtime is told which script turn to replay: the playbook ``prompt_id``, then
``rulings`` for a synthesized follow-up or ``ask`` for free-form text. A script
without matching ids replays its first turn every time (the runtime, and so its
sequential cursor, is new each turn).
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import logging
import os
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from open_maestro.awaiting_input import AwaitingInputBatch, marker_path
from open_maestro.events.context import run_id as run_id_var
from open_maestro.runtime.base import AgentConfig, AgentRuntime
from open_maestro.runtime.factory import create_runtime
from open_maestro.runtime.scripted import RUNTIME_NAME as SCRIPTED_RUNTIME
from open_maestro.runtime.scripted import (
    ScriptedRuntime,
    reset_cursors,
    script_supports_chain,
)
from open_maestro.turns.context import new_run_id
from open_maestro.turns.lock import RunLock
from open_maestro.turns.models import ConversationState, TurnOutcome, TurnRequest
from open_maestro.turns.records import RunRecord, RunRecordStore
from open_maestro.turns.service import TurnService
from open_maestro.ui.bootstrap import ConsoleContext
from open_maestro.ui.webio import WebIO

logger = logging.getLogger(__name__)

RUN_STARTED = "run.started"
RUN_COMPLETED = "run.completed"
#: The Inbox badge's live update (PR #51 contract): a run left questions.
AWAITING_UPDATED = "awaiting.updated"
SURFACE = "ui"
#: Status for a turn ``TurnService`` refused (lock taken by another process).
REFUSED = "refused"
SHUTDOWN_GRACE_SECONDS = 5.0
_OUTCOMES_KEPT = 50

RuntimeFactory = Callable[..., AgentRuntime]


class RunInProgress(Exception):  # noqa: N818 - reads as a status
    """Why: ``POST /api/runs`` answers 409 with who holds the run slot.
    What: ``run_id`` and ``holder`` ({pid, surface, started}) of the active run.
    Test: start() twice -> the second raises it with holder.surface == "ui".
    """

    def __init__(self, run_id: str | None, holder: dict[str, Any]) -> None:
        self.run_id = run_id
        self.holder = holder
        super().__init__(
            f"A Maestro run is active in this project (pid {holder.get('pid')}, "
            f"surface {holder.get('surface')}, started {holder.get('started')})."
        )


@dataclass
class ActiveRun:
    """Why/What: the run this console is executing (or about to). Test: n/a."""

    run_id: str
    request: TurnRequest
    started: str = field(default_factory=lambda: datetime.now(UTC).isoformat(timespec="seconds"))
    started_epoch: float = field(default_factory=time.time)
    task: asyncio.Task[None] | None = None
    #: True once the task body runs; a cancel before that is deferred to the
    #: moment the run record is open, so the run still ends as ``cancelled``.
    begun: bool = False
    cancel_requested: bool = False
    #: True once the outcome is final; a cancel then is too late (409) and
    #: must not interrupt the ``run.completed`` emission.
    finishing: bool = False


def scripted_turn_candidates(req: TurnRequest) -> list[str]:
    """Why: DN-11; a per-turn runtime must replay the script turn meant for it.
    What: ``[prompt_id]`` for a playbook prompt, ``["rulings"]`` for a
    synthesized follow-up, ``["ask"]`` for free-form text.
    Test: TurnRequest("x", synthesized=True) -> ["rulings"].
    """
    if req.prompt_id:
        return [req.prompt_id]
    return ["rulings"] if req.synthesized else ["ask"]


class RunManager:
    """Why: the console needs launch, cancel and follow-up semantics around
    ``TurnService`` without blocking the HTTP request (202, then SSE).
    What: see the module docstring.
    Test: tests/test_ui_runs.py, tests/test_ui_awaiting.py.
    """

    def __init__(
        self,
        ctx: ConsoleContext,
        io: WebIO,
        *,
        runtime_factory: RuntimeFactory = create_runtime,
    ) -> None:
        self.ctx = ctx
        self.io = io
        self.runtime_factory = runtime_factory
        self.state = ConversationState()
        self.records = RunRecordStore(ctx.project_root)
        self.outcomes: OrderedDict[str, TurnOutcome] = OrderedDict()
        self._active: ActiveRun | None = None
        self._queued: ActiveRun | None = None
        self._awaiting_sources: OrderedDict[str, str] = OrderedDict()
        self._closing = False

    # -- queries ---------------------------------------------------------------

    @property
    def active_run_id(self) -> str | None:
        """What: the running turn's id, or None. Test: None before any start()."""
        return self._active.run_id if self._active is not None else None

    def holder(self) -> tuple[str | None, dict[str, Any]] | None:
        """Why: one answer to "may a run start now?" for runs and rulings.
        What: (run_id, {pid, surface, started}) of this console's active run, or
        of another process's live ``run.lock``; None when the slot is free.
        Test: a live foreign lock -> its pid and surface.
        """
        if self._active is not None:
            return self._active.run_id, {
                "pid": os.getpid(),
                "surface": SURFACE,
                "started": self._active.started,
            }
        lock = RunLock(self.ctx.project_root).holder()
        if lock is None:
            return None
        return lock.run_id or None, {
            "pid": lock.pid,
            "surface": lock.surface,
            "started": lock.started,
        }

    def source_run_id(self, batch: AwaitingInputBatch) -> str | None:
        """Why: the Inbox shows which run asked, and rulings may queue behind it.
        What: the run whose outcome carried this batch; else the active run when
        the marker was written after it started; else the newest record with
        open questions. None when nothing matches.
        Test: after a scripted awaiting turn, equals that turn's run_id.
        """
        if batch.created_at in self._awaiting_sources:
            return self._awaiting_sources[batch.created_at]
        try:
            mtime = marker_path(self.ctx.project_root).stat().st_mtime
        except OSError:
            mtime = None
        active = self._active
        if active is not None and mtime is not None and mtime >= active.started_epoch - 1:
            return active.run_id
        for record in self.records.list_recent(limit=20):
            if record.awaiting:
                return record.id
        return None

    # -- commands --------------------------------------------------------------

    def start(
        self,
        req: TurnRequest,
        *,
        epic_id: str | None = None,
        milestone_id: str | None = None,
    ) -> str:
        """Why: ``POST /api/runs`` must answer 202 at once with the run id.
        What: refuses with :class:`RunInProgress` when the slot is taken;
        otherwise creates the run id and starts the turn task. ``epic_id`` and
        ``milestone_id`` (playbook prompts) feed prompt history and milestone
        advance, as ``/next`` does in the REPL.
        Test: start() -> 26-char id; record surface "ui" once the task ends.
        """
        if self._closing:
            raise RunInProgress(None, {"pid": os.getpid(), "surface": SURFACE, "started": None})
        taken = self.holder()
        if taken is not None:
            raise RunInProgress(*taken)
        run = ActiveRun(run_id=new_run_id(), request=req)
        self._launch(run, epic_id, milestone_id)
        return run.run_id

    def queue_follow_up(self, req: TurnRequest, *, behind: str) -> str:
        """Why: rulings answered while their source run is still finishing
        should not bounce with 409 (design §7.8 depth-1 queue).
        What: holds ``req`` until the active run ``behind`` ends, then starts it;
        refuses when another run is active or the queue is full.
        Test: queue behind the active run -> the follow-up starts after it.
        """
        active = self._active
        if active is None:
            return self.start(req)
        if active.run_id != behind or self._queued is not None or self._closing:
            raise RunInProgress(*self.holder())  # type: ignore[misc]
        self._queued = ActiveRun(run_id=new_run_id(), request=req)
        return self._queued.run_id

    def cancel(self, run_id: str) -> bool:
        """Why: ``POST /api/runs/{id}/cancel`` (Esc Esc in the REPL).
        What: cancels the active task (or drops the queued follow-up) with that
        id; False when no such run is pending.
        Test: cancel mid-run -> record ``cancelled`` and run.lock gone.
        """
        if self._queued is not None and self._queued.run_id == run_id:
            self._queued = None
            return True
        active = self._active
        if active is None or active.run_id != run_id or active.task is None:
            return False
        if active.task.done() or active.cancel_requested or active.finishing:
            return False
        active.cancel_requested = True
        if active.begun:
            active.task.cancel()
        return True

    async def reset_session(self) -> str | None:
        """Why: a poisoned backend session must be recoverable from the browser,
        not only by restarting the console (MAE-203, REPL ``/reset``).
        What: refuses (:class:`RunInProgress`) while this console runs a turn,
        which owns the state; otherwise starts a fresh ``ConversationState``
        (no session, transcript or handoff tail; the milestone context is
        kept), emits an info ``notice`` and
        returns the dropped session id (None when there was none).
        Test: tests/test_ui_session.py.
        """
        if self._active is not None or self._queued is not None:
            raise RunInProgress(*self.holder())  # type: ignore[misc]
        previous = self.state.session_id
        self.state = ConversationState(
            current_epic_id=self.state.current_epic_id,
            current_milestone_id=self.state.current_milestone_id,
        )
        await self.io.notify("info", "Session reset; the next turn starts a new session.")
        return previous

    async def wait_idle(self, timeout: float | None = None) -> None:
        """Why/What: tests and shutdown wait for the active (and queued) run to end.
        Test: start(); await wait_idle(); active_run_id is None."""

        async def _idle() -> None:
            while self._active is not None:
                task = self._active.task
                if task is not None and not task.done():
                    # asyncio.wait never raises for the awaited task, so only a
                    # cancellation of this waiter (the timeout) ends it early.
                    await asyncio.wait({task})
                else:
                    await asyncio.sleep(0)

        await asyncio.wait_for(_idle(), timeout)

    async def shutdown(self) -> None:
        """Why: Ctrl+C must not leave a ``running`` record or a held lock (§7.8).
        What: drops the queue, cancels the active run, waits up to 5 s for its
        record to be finalised, and releases any pending interactions.
        Test: shutdown during a run -> record ``cancelled``, lock released.
        """
        self._closing = True
        self._queued = None
        self.io.cancel_all()
        active = self._active
        if active is not None:
            self.cancel(active.run_id)
        with contextlib.suppress(TimeoutError):
            await self.wait_idle(timeout=SHUTDOWN_GRACE_SECONDS)

    # -- internals -------------------------------------------------------------

    def _launch(self, run: ActiveRun, epic_id: str | None, milestone_id: str | None) -> None:
        self._active = run
        run.task = asyncio.create_task(
            self._drive(run, epic_id, milestone_id), name=f"maestro-run-{run.run_id}"
        )
        run.task.add_done_callback(lambda _task: self._settle(run))

    def _settle(self, run: ActiveRun) -> None:
        """Why: a task that dies outside ``_drive``'s try (it should not) must
        not wedge the single-flight slot. What: frees the slot if still ``run``.
        Test: covered indirectly; normal runs clear the slot in ``_drive``."""
        if self._active is run:
            self._active = None

    def _service(self, req: TurnRequest) -> TurnService:
        """Why: a fresh TurnService per turn lets the runtime factory see the request.
        What: the console's collaborators, ``WebIO`` and a scripted-aware factory.
        Test: a scripted runtime built here has turn_id == [prompt_id]."""
        candidates = scripted_turn_candidates(req)

        def factory(name: str, config: AgentConfig | None = None) -> AgentRuntime:
            runtime = self.runtime_factory(name, config=config)
            if isinstance(runtime, ScriptedRuntime) and runtime.turn_id is None:
                runtime.turn_id = candidates
            return runtime

        ctx = self.ctx
        return TurnService(
            ctx.project_root,
            ctx.settings,
            ctx.registry,
            ctx.memory,
            ctx.session_store,
            ctx.search,
            ctx.budget,
            ctx.bus,
            self.io,
            runtime_factory=factory,
        )

    async def _drive(self, run: ActiveRun, epic_id: str | None, milestone_id: str | None) -> None:
        """Why/What: the task body: run the turn, map any escape to an outcome,
        emit ``run.completed``, then start the queued follow-up (if any).
        Test: see RunManager."""
        run.begun = True
        if run.request.synthesized and run.request.runtime is None:
            # A follow-up resumes the backend session, which needs the runtime
            # the previous turn ended on: known only now for a queued one.
            run.request = dataclasses.replace(
                run.request, runtime=self.state.session_runtime or self.ctx.default_runtime
            )
        if self.ctx.demo:
            # Demo mode (MAE-130): whatever the body pinned, replay the script;
            # chain and swarm would build further runtimes and critics, so
            # chain stays off unless the script answers those calls itself
            # (``supports_chain``, e2 B1.4a; the packaged demo script does not).
            run.request = dataclasses.replace(
                run.request,
                runtime=SCRIPTED_RUNTIME,
                chain=run.request.chain and script_supports_chain(),
                swarm=False,
            )
        req = run.request
        if req.runtime == SCRIPTED_RUNTIME:
            # e2 B1.4a: a chain-aware script's shared cursor spans the calls of
            # one turn (planner, steps, critic passes); each launch replays the
            # script from the start, as a fresh legacy runtime does.
            reset_cursors()
        if req.prompt_id is not None:
            self.state.current_epic_id = epic_id
            self.state.current_milestone_id = milestone_id

        async def started(rid: str) -> None:
            if run.cancel_requested:  # cancelled before the task first ran
                raise asyncio.CancelledError
            await self.ctx.bus.emit(
                RUN_STARTED,
                {
                    "run_id": rid,
                    "prompt_id": req.prompt_id,
                    "agent": req.agent_id,
                    "model": req.model,
                    "runtime": req.runtime,
                    "surface": req.surface,
                },
            )

        try:
            outcome = await self._service(req).run(
                req, self.state, run_id=run.run_id, on_started=started
            )
        except asyncio.CancelledError:
            task = asyncio.current_task()
            if task is not None:
                task.uncancel()
            outcome = TurnOutcome(run_id=run.run_id, cancelled=True, executed=True)
        except Exception as exc:  # TurnService maps turn errors; this is a bug guard
            logger.exception("Console run %s failed", run.run_id)
            outcome = TurnOutcome(run_id=run.run_id, error=f"{type(exc).__name__}: {exc}")
        run.finishing = True
        try:
            self._remember(outcome)
            await self._emit_completed(run.run_id, outcome)
        finally:
            self._active = None
            queued, self._queued = self._queued, None
            if queued is not None and not self._closing:
                self._launch(queued, None, None)

    def _remember(self, outcome: TurnOutcome) -> None:
        self.outcomes[outcome.run_id] = outcome
        while len(self.outcomes) > _OUTCOMES_KEPT:
            self.outcomes.popitem(last=False)
        if outcome.awaiting is not None and outcome.awaiting.created_at:
            self._awaiting_sources[outcome.awaiting.created_at] = outcome.run_id
            while len(self._awaiting_sources) > _OUTCOMES_KEPT:
                self._awaiting_sources.popitem(last=False)

    def _completed_payload(self, rid: str, outcome: TurnOutcome) -> dict[str, Any]:
        """Why: the UI updates its lists from this one event (design Appendix A).
        What: status/tokens/cost/awaiting from the finalised run record; a turn
        refused before its record opened reports ``refused`` with the error.
        Test: a scripted awaiting turn -> status "awaiting_input", awaiting 1.
        """
        record: RunRecord | None = self.records.get(rid)
        if record is None:
            status = "cancelled" if outcome.cancelled else REFUSED if outcome.error else "failed"
            return {
                "run_id": rid,
                "status": status,
                "tokens": None,
                "cost": None,
                "awaiting": 0,
                "error": outcome.error,
            }
        return {
            "run_id": rid,
            "status": str(record.status),
            "tokens": record.tokens.model_dump() if record.tokens else None,
            "cost": record.cost,
            "awaiting": record.awaiting,
            "critic_verdict": record.critic_verdict,
            "session_id": record.session_id,
            "dry_run": record.dry_run,
            "error": record.error,
            # MAE-200: what actually ran (a chained run lists every step).
            "runtime": record.runtime,
            "model": record.model,
            "runtime_mismatch": record.runtime_mismatch,
            "mixed_runtimes": record.mixed_runtimes,
            "model_swapped": record.model_swapped,
            "usage_partial": record.usage_partial,
            "step_count": len(record.steps),
            # e2 B1.2: how many critic gates the record holds (rows in GET /api/runs/{id}).
            "critic_gate_count": len(record.critic_gates),
        }

    async def _emit_completed(self, rid: str, outcome: TurnOutcome) -> None:
        payload = self._completed_payload(rid, outcome)
        token = run_id_var.set(rid)
        try:
            await self.ctx.bus.emit(RUN_COMPLETED, payload)
        finally:
            run_id_var.reset(token)
        if self.records.get(rid) is not None:
            try:
                self.records.append_event(rid, RUN_COMPLETED, payload)
            except Exception as exc:
                logger.warning("Could not log run.completed for %s: %s", rid, exc)
        if payload.get("awaiting"):
            await self.ctx.bus.emit(
                AWAITING_UPDATED, {"count": payload["awaiting"], "source_run_id": rid}
            )
