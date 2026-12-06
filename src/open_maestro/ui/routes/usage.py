"""Usage rollups per milestone, agent, model and runtime (e3 S4, MAE-296, DN-e3.6).

Registered empty by S0 (MAE-288) so S4 adds routes here without editing
``ui/app.py``. Owner: S4 (``GET /api/usage``).

- ``GET /api/usage?group_by=milestone|agent|model|runtime&since=<iso>``:
  ``UsageRollup`` over the run records on disk (``turns/usage_rollup.py``),
  with its coverage stated. 422 ``invalid_group_by`` / ``invalid_usage_since``
  (not ``invalid_since``: the SSE feed's code, ``ui/routes/runs.py``).
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from open_maestro.timeutil import parse_stored
from open_maestro.turns.records import RunRecordStore
from open_maestro.turns.usage_rollup import GROUP_BYS, ROLLUPS
from open_maestro.ui.auth import error_response
from open_maestro.ui.contract import REFUSAL_RESPONSES, UsageRollup

router = APIRouter(prefix="/api")

INVALID_GROUP_BY = "invalid_group_by"
INVALID_USAGE_SINCE = "invalid_usage_since"


@router.get("/usage", response_model=UsageRollup, responses=REFUSAL_RESPONSES)
def get_usage(
    request: Request, group_by: str = "milestone", since: str | None = None
) -> dict[str, Any] | JSONResponse:
    """Why: MAE-136 AC3 / MAE-296: spend per milestone (and per agent, model,
    runtime) with how complete the numbers are.
    What: the memoised rollup of ``.open-maestro/runs/`` grouped by
    ``group_by`` (default milestone), counting runs started at or after
    ``since`` (ISO-8601 date or datetime; naive is UTC; an offset is
    ``Z`` or URL-encoded ``%2B05:00``, an unescaped ``+`` is tolerated). 422
    ``invalid_group_by`` for another grouping, 422 ``invalid_usage_since``
    for a ``since`` that is not an ISO date.
    Test: tests/test_ui_usage.py.
    """
    if group_by not in GROUP_BYS:
        return error_response(
            422, INVALID_GROUP_BY, f"'group_by' must be one of: {', '.join(GROUP_BYS)}."
        )
    start = None
    if since is not None:
        # An unescaped ``+05:00`` arrives as `` 05:00`` (``+`` decodes to a
        # space); send ``%2B05:00`` or ``Z``, but read the space as ``+`` too.
        start = parse_stored(since.replace(" ", "+"), "utc")
        if start is None:
            return error_response(
                422, INVALID_USAGE_SINCE, "'since' must be an ISO-8601 date or date-time."
            )
    runs_dir = RunRecordStore(request.app.state.project_root).runs_dir
    return ROLLUPS.rollup(runs_dir, group_by, start)
