"""Console settings: the persisted default model (e3 S1, MAE-290, DN-e3.1).

- ``GET /api/console/settings`` -> ``ConsoleSettings`` and an ``ETag`` header.
- ``PATCH /api/console/settings`` ``{default_model, confirm_tracked?}`` with
  ``If-Match`` -> 200 ``ConsoleSettings``; the file is written through
  ``ui/safe_write.py`` and ``ctx.default_model`` is assigned in-process, so the
  next run uses it without a restart.

Refusals, checked in this order (each leaves the file and the context as they
were): ``409 pinned_by_flag`` (the console was started with ``--model``),
``428 precondition_required`` (no ``If-Match``), ``422 use_model_id`` /
``422 unknown_pin`` / ``422 model_not_on_runtime`` (not checked on the demo or
a scripted console), ``409 run_in_progress`` (a run holds the run slot,
OQ-e3-2), then the writer's ``409 drift`` / ``tracked_by_git`` /
``symlink_refused`` / ``state_not_ignored`` / ``locked`` and ``500 write_failed``.

Why one assignment is enough (critique #3): these handlers are sync, so they
run in the threadpool while runs start on the event loop. The PATCH changes
exactly one attribute, ``ctx.default_model`` (``default_runtime`` is never
written; ``source`` is derived from it), and a single attribute store is atomic
under the GIL, so a reader (``_shape``, a follow-up, an Inbox answer) sees
either the old pin or the new one, never a half-applied pair. A run that
starts between the ``run_in_progress`` check and the assignment keeps the pin
it read at its start.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Header, Request, Response
from fastapi.responses import JSONResponse

from open_maestro.runtime.factory import runtime_for_model
from open_maestro.ui.auth import error_response
from open_maestro.ui.bootstrap import ConsoleContext
from open_maestro.ui.console_settings import (
    CONSOLE_FILE_LABEL,
    PINNED_BY_FLAG,
    SOURCE_CLI,
    current_source,
    read_settings,
    save_default,
    settings_path,
    validate_default,
)
from open_maestro.ui.contract import REFUSAL_RESPONSES, ConsoleSettings, ConsoleSettingsBody
from open_maestro.ui.routes.runs import console_unavailable, in_progress_response
from open_maestro.ui.runs import RunInProgress, RunManager
from open_maestro.ui.safe_write import WriteRefusedError, require_if_match

router = APIRouter(prefix="/api")


def _view(ctx: ConsoleContext, etag: str) -> dict[str, Any]:
    """What: the ``ConsoleSettings`` body for the console's current default."""
    model = ctx.default_model
    return {
        "default_model": model,
        "derived_runtime": runtime_for_model(model) if model else None,
        "source": current_source(ctx.console_settings_source, model),
        "file": CONSOLE_FILE_LABEL,
        "etag": etag,
    }


def _answer(response: Response, body: dict[str, Any]) -> dict[str, Any]:
    response.headers["ETag"] = f'"{body["etag"]}"'
    return body


@router.get("/console/settings", response_model=ConsoleSettings)
def get_settings(request: Request, response: Response) -> dict[str, Any] | JSONResponse:
    """Why: Admin › Models shows the console's default model and where it came from.
    What: ``ConsoleSettings`` for the running console (``default_model`` is
    what the next run uses, which is the file's value unless ``--model`` won)
    and the file's etag (body and ``ETag`` header); 503 without turn support.
    Test: tests/test_ui_console_settings.py::test_get_reports_source_and_etag.
    """
    ctx: ConsoleContext | None = getattr(request.app.state, "console", None)
    if ctx is None:
        return console_unavailable()
    _saved, etag = read_settings(ctx.project_root)
    return _answer(response, _view(ctx, etag))


@router.patch(
    "/console/settings", response_model=ConsoleSettings, responses=REFUSAL_RESPONSES
)
def patch_settings(
    body: ConsoleSettingsBody,
    request: Request,
    response: Response,
    if_match: str | None = Header(default=None),
) -> dict[str, Any] | JSONResponse:
    """Why: MAE-290: set the console's default model without a restart or ``--model``.
    What: validates, writes ``console.yaml`` via ``safe_write`` and assigns
    ``ctx.default_model`` (only that); 200 ``ConsoleSettings`` with the new
    etag. Refusals: see the module docstring.
    Test: tests/test_ui_console_settings.py (one case per code).
    """
    ctx: ConsoleContext | None = getattr(request.app.state, "console", None)
    manager: RunManager | None = getattr(request.app.state, "runs", None)
    if ctx is None or manager is None:
        return console_unavailable()
    path = settings_path(ctx.project_root)
    if ctx.console_settings_source == SOURCE_CLI:
        return error_response(
            409,
            PINNED_BY_FLAG,
            "This console was started with --model, which wins over the saved default; "
            "restart without --model to change it here.",
            model=ctx.default_model,
        )
    try:
        etag = require_if_match(if_match, path)
    except WriteRefusedError as exc:
        return error_response(exc.http_status, exc.code, exc.detail)
    model = body.default_model
    refused = validate_default(model, ctx.default_runtime, demo=ctx.demo)
    if refused is not None:
        return error_response(422, refused.code, refused.detail, **refused.extra)
    holder = manager.holder()
    if holder is not None:
        return in_progress_response(RunInProgress(*holder))
    try:
        written = save_default(
            ctx.project_root, model, expected_etag=etag, confirm_tracked=body.confirm_tracked
        )
    except WriteRefusedError as exc:
        return error_response(exc.http_status, exc.code, exc.detail)
    ctx.default_model = model  # the one assignment (module docstring)
    return _answer(response, _view(ctx, written.etag))
