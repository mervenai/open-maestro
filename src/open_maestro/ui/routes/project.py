"""``GET /api/health``, ``GET /api/project`` and ``POST /api/project/init``
(MAE-117, MAE-120; design §7.11).

The GETs are read-only: they never create ``.open-maestro/`` or touch ``run.lock``.
``POST /api/project/init`` is the console's first write into a project (it creates
the plan and the self-ignoring ``.open-maestro/.gitignore``, MAE-168).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError

import open_maestro
from open_maestro.config.capabilities import CapabilityRegistry, project_capabilities_path
from open_maestro.milestones.store import MilestoneStore
from open_maestro.turns.critic_gates import critic_blocking_from_env, critic_mode
from open_maestro.turns.lock import LockHolder, RunLock, pid_alive
from open_maestro.ui.auth import error_response
from open_maestro.ui.contract import Health, ProjectInfo, ProjectInitResult
from open_maestro.ui.data_handling import data_handling
from open_maestro.ui.demo import DEMO_PROJECT_NAME
from open_maestro.ui.init import initialize_project
from open_maestro.ui.registry import project_id_for
from open_maestro.ui.routes.milestones import PLAN_UNREADABLE

router = APIRouter(prefix="/api")

PROJECT_MISSING = "project_missing"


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


@router.get("/health", response_model=Health)
def health() -> dict[str, str]:
    """Why: liveness probe for the launcher, the registry and tests; needs no auth.
    What: ``{"status": "ok", "version": <package version>}``.
    Test: GET /api/health without a cookie -> 200.
    """
    return {"status": "ok", "version": open_maestro.__version__}


@router.get("/project", response_model=ProjectInfo)
def project(request: Request) -> dict[str, Any]:
    """Why: the shell header and the Initialize prompt need the project identity.
    What: ``{name, path, registry_id, initialized, version, lock, demo}`` for the
    served project; ``registry_id`` is its id in the project registry (MAE-119);
    ``demo`` is true under ``--ui --demo`` (MAE-130: Demo banner), and then
    ``name`` is the fixture's display name. ``data_handling`` (MAE-207) is
    ``{runtime_kind: local|paid, providers}`` for the header trust note; a
    server without turn support runs nothing, so it reads local.
    ``critic_mode`` (e2 B1.4) is ``off|advisory|blocking`` from
    ``MAESTRO_CRITIC_GATE`` and the console's ``--critic-blocking`` (the
    environment's ``MAESTRO_CRITIC_BLOCKING`` without a console).
    ``config_error`` (e3 S2, QA F-1): as on ``GET /api/models``, the invalid
    capability file ``{file, line, message}``, else null.
    Test: empty project -> initialized False, lock None, demo False, no files created.
    """
    root: Path = request.app.state.project_root
    config_error = CapabilityRegistry.load_checked(project_path=project_capabilities_path(root))[1]
    console = getattr(request.app.state, "console", None)
    demo = bool(console is not None and console.demo)
    return {
        "name": DEMO_PROJECT_NAME if demo else root.name,
        "path": str(root),
        "registry_id": project_id_for(root),
        "initialized": MilestoneStore(root).exists(),
        "version": open_maestro.__version__,
        "lock": read_lock_status(root),
        "demo": demo,
        "data_handling": data_handling(
            console.default_runtime if console else None,
            console.default_model if console else None,
            demo=demo or console is None,
        ),
        "critic_mode": critic_mode(
            console.settings.critic_blocking if console else critic_blocking_from_env()
        ),
        "config_error": config_error.as_dict() if config_error is not None else None,
    }


@router.post(
    "/project/init",
    status_code=201,
    response_model=ProjectInitResult,
    responses={200: {"model": ProjectInitResult, "description": "Already initialised."}},
)
def init_project(request: Request) -> JSONResponse:
    """Why: the Initialize project button starts the milestone lifecycle (MAE-120).
    What: :func:`initialize_project` on the served project (default 8-milestone plan,
    ``.open-maestro/.gitignore``, registry entry), then ``{initialized: true,
    already_initialized, project_id, epics, milestones, overall_completion,
    suggestions}`` where ``epics``/``milestones`` are counts: 201 when created, 200
    when a plan already existed (nothing written). 409 ``project_missing`` if the
    directory is gone; 500 ``plan_unreadable`` for a corrupt existing plan.
    Test: empty project -> 201 and GET /api/milestones 200; again -> 200.
    """
    root: Path = request.app.state.project_root
    try:
        result = initialize_project(root)
        plan = MilestoneStore(root).load(create_if_missing=False)
    except NotADirectoryError:
        return error_response(409, PROJECT_MISSING, f"{root} no longer exists.", path=str(root))
    except (RuntimeError, ValidationError) as exc:
        path = str(MilestoneStore(root).file_path)
        return error_response(500, PLAN_UNREADABLE, str(exc), path=path)
    body = {
        "initialized": True,
        "already_initialized": result.already_initialized,
        "project_id": result.project_id,
        "epics": len(plan.epics),
        "milestones": sum(len(epic.milestones) for epic in plan.epics),
        "overall_completion": result.overall_completion,
        "suggestions": result.suggestions,
    }
    return JSONResponse(body, status_code=200 if result.already_initialized else 201)
