"""The Run detail follow-up box (e2.1 S3, MAE-213).

``POST /api/runs/{id}/follow-up {text}`` continues a finished run: a new turn
in that run's backend session (``TurnRequest.resume``), or, when the run left
no session this console can resume, a fresh turn seeded from its result
excerpt and artifact paths and labelled so (OQ-e2.1-5). See
``RunManager.start_follow_up``.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from open_maestro.turns.records import RunNotFound
from open_maestro.ui.auth import error_response
from open_maestro.ui.contract import FollowUpAccepted, FollowUpBody
from open_maestro.ui.routes.runs import (
    UNKNOWN_RUN,
    console_unavailable,
    in_progress_response,
)
from open_maestro.ui.runs import RunInProgress, RunManager

router = APIRouter(prefix="/api")


@router.post("/runs/{run_id}/follow-up", status_code=202, response_model=FollowUpAccepted)
async def follow_up(
    run_id: str, body: FollowUpBody, request: Request
) -> dict[str, Any] | JSONResponse:
    """Why: MAE-213: ask a finished run to save or fix its output from Run detail.
    What: 202 ``{run_id, seeded}``; 404 ``unknown_run`` (missing, unreadable
    or invalid id); 409 ``run_in_progress`` while any run holds the slot or
    the source has not ended; 422 for a blank ``text``; 503 without a console.
    Test: tests/test_ui_followup.py.
    """
    manager: RunManager | None = getattr(request.app.state, "runs", None)
    if manager is None:
        return console_unavailable()
    try:
        new_id, seeded = manager.start_follow_up(run_id, body.text.strip())
    except (RunNotFound, ValueError):
        return error_response(404, UNKNOWN_RUN, f"No run {run_id!r}.")
    except RunInProgress as exc:
        return in_progress_response(exc)
    return {"run_id": new_id, "seeded": seeded}
