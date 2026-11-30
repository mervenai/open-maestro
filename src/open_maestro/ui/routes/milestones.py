"""``GET /api/milestones`` (MAE-120 read; design §7.3, §7.11).

Uses ``load(create_if_missing=False)`` so a GET never writes the default plan:
an uninitialised project answers ``404 not_initialized`` instead.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from open_maestro.milestones.store import MilestoneNotInitialized, MilestoneStore
from open_maestro.ui.auth import error_response

router = APIRouter(prefix="/api")

NOT_INITIALIZED = "not_initialized"
PLAN_UNREADABLE = "plan_unreadable"


@router.get("/milestones", response_model=None)
def milestones(request: Request) -> dict[str, Any] | JSONResponse:
    """Why: the Dashboard KPIs and the board read the plan and its summary.
    What: the ``MilestonePlan`` as JSON (``summary`` included); 404
    ``not_initialized`` with the expected ``path`` when there is no plan; 500
    ``plan_unreadable`` for an old-schema or corrupt file.
    Test: empty project -> 404 and the directory stays empty; initialised ->
    body["summary"]["overall_completion"] equals the store's value.
    """
    root: Path = request.app.state.project_root
    store = MilestoneStore(root)
    try:
        plan = store.load(create_if_missing=False)
    except MilestoneNotInitialized:
        return error_response(
            404,
            NOT_INITIALIZED,
            "No milestone plan yet; initialise the project first.",
            code=NOT_INITIALIZED,
            path=str(store.file_path),
        )
    except (RuntimeError, ValidationError) as exc:
        return error_response(500, PLAN_UNREADABLE, str(exc), path=str(store.file_path))
    return plan.model_dump(mode="json")
