"""Console conversation session (MAE-203, design §7.11).

``POST /api/session/reset`` drops this console's backend session id, transcript
and handoff tail, like ``/reset`` in the REPL. The next turn starts a new
session. It is the browser's way out of a session the runtime can no longer
resume, which used to need a console restart from a terminal (UAT qa-003, D-3).
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from open_maestro.ui.contract import SessionReset
from open_maestro.ui.routes.runs import console_unavailable, in_progress_response
from open_maestro.ui.runs import RunInProgress, RunManager

router = APIRouter(prefix="/api")


@router.post("/session/reset", response_model=SessionReset)
async def reset_session(request: Request) -> dict[str, Any] | JSONResponse:
    """Why: recover from an unresumable session without a terminal.
    What: 200 ``{reset: true, session_id: <dropped id or null>}``; 409
    ``run_in_progress`` while this console runs a turn; 503 without turn support.
    Test: tests/test_ui_session.py.
    """
    manager: RunManager | None = getattr(request.app.state, "runs", None)
    if manager is None:
        return console_unavailable()
    try:
        previous = await manager.reset_session()
    except RunInProgress as exc:
        return in_progress_response(exc)
    return {"reset": True, "session_id": previous}
