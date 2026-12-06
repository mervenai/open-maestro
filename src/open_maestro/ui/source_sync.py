"""Source sync from the console and the in-process agents reload (e3 S3,
MAE-294, DN-e3.7).

S0 (MAE-288) creates this module and calls :func:`make_reload_agents` from
``ui/bootstrap.py``, so S3 never edits the bootstrap. :class:`SourceSyncer`
runs one Sync now at a time:

- the git work runs in a worker thread (off the event loop) under one
  :class:`~open_maestro.sources.sync.SyncControl`: a single monotonic deadline
  (:data:`DEFAULT_DEADLINE_SECONDS`, or ``OPEN_MAESTRO_SYNC_DEADLINE_SECONDS``)
  shared by every git call, process-group kill and cleanup on expiry;
- on success ``~/.open-maestro/sources.yaml`` is saved atomically (it already
  holds ``last_sync``/``last_remote_head``; the last result of each Sync now is
  kept in memory here) and the agents registry is rebuilt in the worker;
- the rebuilt registry replaces ``ctx.registry`` on the event loop only when
  this console has no active run: the check and the assignment run with no
  ``await`` between them, and a launch validates its agent and starts its
  ``TurnService`` (``ui/runs.py`` builds it from ``ctx.registry``) in one
  synchronous step, so a run sees either the old registry or the new one,
  never a swap mid-launch;
- ``admin.sources.synced`` is emitted when the job starts and when it ends;
  every message passes :func:`open_maestro.ui.masking.mask_text`;
- when the console stops mid-sync, asyncio cancels the job task, which sets
  the cancel flag so git is killed within the grace and shutdown is not held
  for the whole deadline.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from typing import TYPE_CHECKING, Any

from open_maestro.agents.registry import AgentRegistry
from open_maestro.sources.config import SourceRegistry
from open_maestro.sources.sync import TERM_GRACE_SECONDS, SyncAborted, SyncControl, sync_source
from open_maestro.timeutil import iso_z, utc_now
from open_maestro.ui.masking import mask_text

if TYPE_CHECKING:
    from open_maestro.ui.bootstrap import ConsoleContext
    from open_maestro.ui.runs import RunManager

logger = logging.getLogger(__name__)

#: Rebuilds the console's agent registry without a source sync.
ReloadAgents = Callable[[], AgentRegistry]

SYNC_EVENT = "admin.sources.synced"
#: One overall bound for a whole sync, all git calls together (DN-e3.7).
DEFAULT_DEADLINE_SECONDS = 60.0
DEADLINE_ENV = "OPEN_MAESTRO_SYNC_DEADLINE_SECONDS"

# The fixed message vocabulary (DN-e3.10); only a git error adds masked detail.
MSG_RUNNING = "Syncing."
MSG_OK_RELOADED = "Synced; agents reloaded."
MSG_OK_UNCHANGED = "Synced; this console's agents are fixed, so nothing was reloaded."
MSG_TIMEOUT = "Stopped at the {deadline:g} s deadline; git was stopped and partial files removed."
MSG_CANCELLED = "Cancelled; git was stopped and partial files removed."
MSG_GONE = "The source is no longer configured."
MSG_FAILED = "Sync failed: {detail}"


def make_reload_agents(args: argparse.Namespace, injected: AgentRegistry | None) -> ReloadAgents:
    """Why: after Sync now, ``ctx.registry`` must be rebuilt so the next run
    (``TurnService`` is built per run from it) sees new agents without a restart.
    What: a callable returning a fresh registry from the console's original
    ``--agents-dir``/``--skills-dir`` with ``skip_sync`` forced on; when the
    registry was injected (tests), the callable returns that same registry
    (reload is a no-op).
    Test: tests/test_ui_admin_shell.py::test_reload_agents_*.
    """
    if injected is not None:
        return lambda: injected
    frozen = argparse.Namespace(**{**vars(args), "skip_sync": True})

    def reload() -> AgentRegistry:
        from open_maestro.ui.bootstrap import load_agent_registry

        return load_agent_registry(frozen)

    return reload


def deadline_from_env() -> float:
    """Why: QA and slow links may need another bound than 60 s (plan DN-e3.7).
    What: ``OPEN_MAESTRO_SYNC_DEADLINE_SECONDS`` when it is a positive number,
    else :data:`DEFAULT_DEADLINE_SECONDS` (a bad value is logged).
    Test: "5" -> 5.0; "x" and "-1" -> 60.0."""
    raw = os.environ.get(DEADLINE_ENV)
    try:
        value = float(raw) if raw else DEFAULT_DEADLINE_SECONDS
    except ValueError:
        value = -1.0
    if value > 0:
        return value
    logger.warning("Ignoring %s=%r; using %g s", DEADLINE_ENV, raw, DEFAULT_DEADLINE_SECONDS)
    return DEFAULT_DEADLINE_SECONDS


class _SourceGoneError(Exception):
    """Why/What: the source was removed from ``sources.yaml`` between the
    request and the job. Test: maps to ``failed`` with MSG_GONE."""


@dataclass
class SyncStatus:
    """Why/What: the last Sync now of one source (``AdminSyncStatus`` on the wire).
    Test: SyncStatus().state == "idle"."""

    state: str = "idle"
    job_id: str | None = None
    started_at: str | None = None
    finished_at: str | None = None
    message: str | None = None
    agents_reloaded: bool = False


@dataclass
class SourceSyncer:
    """Why: Sync now must not hang the console, must not run twice at once and
    must make new agents usable without a restart (MAE-294).
    What: per-source :class:`SyncStatus`, one job at a time (:meth:`start`),
    the job itself (:meth:`_run`); see the module docstring.
    Test: tests/test_ui_admin_sync.py.
    """

    ctx: ConsoleContext
    runs: RunManager
    deadline: float = field(default_factory=deadline_from_env)
    grace: float = TERM_GRACE_SECONDS
    _status: dict[tuple[str, str], SyncStatus] = field(default_factory=dict)
    _task: asyncio.Task[None] | None = None

    @property
    def busy(self) -> bool:
        """What: True while a job runs (including its wait to swap the registry)."""
        return self._task is not None and not self._task.done()

    def status(self, kind: str, name: str) -> SyncStatus:
        """What: the source's last job status, ``idle`` when it never ran here."""
        return self._status.get((kind, name), SyncStatus())

    def start(self, kind: str, name: str) -> SyncStatus:
        """Why: ``POST .../sync`` answers 202 at once.
        What: records a ``running`` status and starts the job task; the caller
        has already refused the demo, unknown sources, active runs and a busy
        syncer (``routes/admin_registry.py``).
        Test: start() -> status running; the job ends ok/failed/timeout."""
        if self.busy:
            raise RuntimeError("a sync is already running")
        status = SyncStatus("running", uuid.uuid4().hex[:12], iso_z(utc_now()), None, MSG_RUNNING)
        self._status[(kind, name)] = status
        self._task = asyncio.create_task(self._run(kind, name, status), name=f"sync-{name}")
        return status

    async def wait(self) -> None:
        """Why/What: tests await the current job's end. Test: helper."""
        if self._task is not None:
            await asyncio.shield(self._task)

    async def _run(self, kind: str, name: str, status: SyncStatus) -> None:
        """Why: the job body, off the request (MAE-294 AC1, AC3, AC4).
        What: emits ``running``; runs :meth:`_work` in a thread under one
        :class:`SyncControl`; maps the outcome to ``ok`` (after :meth:`_swap`),
        ``timeout``, ``cancelled`` or ``failed`` with a fixed, masked message;
        emits the result. A cancellation at any point (console shutdown) sets
        the cancel flag, so git is killed within the grace, and reads
        ``cancelled``. Test: tests/test_ui_admin_sync.py."""
        control = SyncControl.after(self.deadline, grace=self.grace)
        try:
            await self._emit(kind, name, status)
            await self._outcome(kind, name, status, control)
        except asyncio.CancelledError:
            control.cancel.set()
            status.state, status.message = "cancelled", MSG_CANCELLED
            raise
        finally:
            status.finished_at = iso_z(utc_now())
        await self._emit(kind, name, status)

    async def _outcome(
        self, kind: str, name: str, status: SyncStatus, control: SyncControl
    ) -> None:
        """What: runs :meth:`_work` off the loop and records its outcome on ``status``."""
        try:
            fresh = await asyncio.to_thread(self._work, kind, name, control)
        except SyncAborted as exc:
            status.state = exc.reason
            status.message = MSG_TIMEOUT.format(deadline=self.deadline)
            if exc.reason != "timeout":
                status.message = MSG_CANCELLED
        except _SourceGoneError:
            status.state, status.message = "failed", MSG_GONE
        except Exception as exc:
            logger.info("Sync of %s source %r failed", kind, name, exc_info=True)
            status.state, status.message = "failed", MSG_FAILED.format(detail=mask_text(str(exc)))
        else:
            await self._swap(fresh, status)

    def _work(self, kind: str, name: str, control: SyncControl) -> AgentRegistry | None:
        """What (worker thread): sync the source under ``control``, save the
        registry file atomically, then rebuild the agents (None when the
        console has no reload callable). Raises :class:`_SourceGoneError` for a
        source removed since the request. Test: tests/test_ui_admin_sync.py."""
        registry = SourceRegistry.load()
        source = registry.get(name, kind)
        if source is None:
            raise _SourceGoneError(name)
        sync_source(source, force=True, control=control)
        registry.save()
        return self.ctx.reload_agents() if self.ctx.reload_agents is not None else None

    async def _swap(self, fresh: AgentRegistry | None, status: SyncStatus) -> None:
        """Why: a run must never see its registry swapped mid-launch (DN-e3.7).
        What: waits until this console has no active run, then assigns
        ``ctx.registry`` with no ``await`` between that check and the
        assignment; an injected registry (same object back) is a no-op.
        Test: tests/test_ui_admin_sync.py::test_the_swap_waits_for_the_active_run."""
        while self.runs.active_run_id is not None:
            await self.runs.wait_idle()
        reloaded = fresh is not None and fresh is not self.ctx.registry
        if reloaded and fresh is not None:
            self.ctx.registry = fresh
        status.state, status.agents_reloaded = "ok", reloaded
        status.message = MSG_OK_RELOADED if reloaded else MSG_OK_UNCHANGED

    async def _emit(self, kind: str, name: str, status: SyncStatus) -> None:
        """What: ``admin.sources.synced`` with ``AdminSourcesSyncedEvent``'s fields.
        Test: the running/ok frames in tests/test_ui_admin_sync.py."""
        payload: dict[str, Any] = {"kind": kind, "name": name, **asdict(status)}
        for key in ("started_at", "finished_at"):
            payload.pop(key)
        await self.ctx.bus.emit(SYNC_EVENT, payload)
