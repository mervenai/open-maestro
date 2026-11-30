"""``GET /api/health`` and ``GET /api/project`` (MAE-117/MAE-120 reads; design §7.11).

Read-only: nothing here creates ``.open-maestro/`` or touches ``run.lock``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request

import open_maestro
from open_maestro.milestones.store import MilestoneStore
from open_maestro.turns.lock import LockHolder, RunLock, pid_alive

router = APIRouter(prefix="/api")


def read_lock_status(project_root: Path) -> dict[str, Any] | None:
    """Why: the console shows who holds the project's run slot without taking it
    (``RunLock`` only has ``acquire``; reclaiming a stale lock is the acquirer's job).
    What: None when there is no ``run.lock``; otherwise ``{held, pid, surface,
    run_id, started}`` where ``held`` is whether the holder's pid is alive. An
    unparsable lock reads as not held with null fields. Never writes or unlinks.
    Test: with RunLock(root).acquire("cli", "r1"): held is True; garbage file ->
    held False and the file still exists.
    """
    try:
        raw = RunLock(project_root).path.read_bytes()
    except FileNotFoundError:
        return None
    except OSError:
        raw = b""
    holder = LockHolder.from_json(raw)
    if holder is None:
        return {"held": False, "pid": None, "surface": None, "run_id": None, "started": None}
    return {
        "held": pid_alive(holder.pid),
        "pid": holder.pid,
        "surface": holder.surface,
        "run_id": holder.run_id,
        "started": holder.started,
    }


@router.get("/health")
def health() -> dict[str, str]:
    """Why: liveness probe for the launcher, the registry and tests; needs no auth.
    What: ``{"status": "ok", "version": <package version>}``.
    Test: GET /api/health without a cookie -> 200.
    """
    return {"status": "ok", "version": open_maestro.__version__}


@router.get("/project")
def project(request: Request) -> dict[str, Any]:
    """Why: the shell header and the Initialize prompt need the project identity.
    What: ``{name, path, initialized, version, lock}`` for the served project.
    Test: empty project -> initialized False, lock None, and no files created.
    """
    root: Path = request.app.state.project_root
    return {
        "name": root.name,
        "path": str(root),
        "initialized": MilestoneStore(root).exists(),
        "version": open_maestro.__version__,
        "lock": read_lock_status(root),
    }
