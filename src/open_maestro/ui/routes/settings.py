"""Console settings: the persisted default model (e3 S1, MAE-290, DN-e3.1).

- ``GET /api/console/settings`` -> ``ConsoleSettings`` and an ``ETag`` header.
- ``PATCH /api/console/settings`` ``{default_model, confirm_tracked?,
  confirm_overwrite?, confirm_replace?}`` with ``If-Match`` -> 200
  ``ConsoleSettings``; the file is written through ``ui/safe_write.py`` and
  ``ctx.default_model`` is assigned in-process, so the next run uses it
  without a restart.

``default_model`` is in-memory state; the file can be hand-edited while the
console runs. GET therefore also reports ``file_default`` (the file's value as
start-up would accept it) and ``stale`` (it differs from the running default,
critique HIGH-2), and ``file_state`` (``ok``/``invalid``/``missing``).

Refusals, checked in this order (each leaves the file and the context as they
were): ``409 pinned_by_flag`` (the console was started with ``--model``),
``428 precondition_required`` (no ``If-Match``), ``422 use_model_id`` /
``unknown_pin`` / ``model_not_on_runtime`` (not checked on the demo or a
scripted console) / ``config_error`` (``capabilities.yaml`` cannot be loaded;
the file is named, never quoted), the reader's ``422 not_a_file`` /
``too_large`` / ``409 symlink_refused``, ``409 drift``, ``409 stale_file``
(the file holds another default than the console runs; ``confirm_overwrite``),
``409 invalid_file`` (the file is not a YAML mapping; ``confirm_replace``),
``409 run_in_progress`` (OQ-e3-2), then the writer's ``409 drift`` /
``tracked_by_git`` / ``symlink_refused`` / ``state_not_ignored`` / ``locked``
and ``500 write_failed``. A save that would not change the file (clearing
with no file, re-selecting the saved id) writes nothing (critique #10).

Why a run cannot start mid-save (critique #3): the handler is async; the
``run_in_progress`` check and :meth:`RunManager.start_gate` happen in one
synchronous step on the event loop, where every run starts, and the gate stays
closed while the write runs in the threadpool and until ``ctx.default_model``
is assigned. ``default_runtime`` is never written; ``source`` is derived.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Header, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from open_maestro.ui.auth import error_response
from open_maestro.ui.bootstrap import ConsoleContext
from open_maestro.ui.console_settings import (
    CONFIG_ERROR,
    CONSOLE_FILE_LABEL,
    FILE_INVALID,
    FILE_OK,
    INVALID_FILE,
    PINNED_BY_FLAG,
    SOURCE_CLI,
    STALE_FILE,
    CatalogueError,
    FileState,
    current_source,
    derived_runtime,
    load_registry,
    read_settings,
    save_default,
    settings_path,
    validate_default,
    validated_default,
)
from open_maestro.ui.contract import REFUSAL_RESPONSES, ConsoleSettings, ConsoleSettingsBody
from open_maestro.ui.routes.runs import console_unavailable, in_progress_response
from open_maestro.ui.runs import RunInProgress, RunManager
from open_maestro.ui.safe_write import DriftError, WriteRefusedError, require_if_match

router = APIRouter(prefix="/api")


def _view(
    ctx: ConsoleContext, etag: str, state: FileState, file_default: str | None, *, known: bool
) -> dict[str, Any]:
    """What: the ``ConsoleSettings`` body; ``stale`` only when the file's
    validated default is ``known`` (the catalogue loaded) and differs."""
    model = ctx.default_model
    source = current_source(ctx.console_settings_source, model)
    return {
        "default_model": model,
        "derived_runtime": derived_runtime(model),
        "source": source,
        "file": CONSOLE_FILE_LABEL,
        "etag": etag,
        "file_default": file_default,
        "file_state": state,
        "stale": known and source != SOURCE_CLI and file_default != model,
    }


def _answer(response: Response, body: dict[str, Any]) -> dict[str, Any]:
    response.headers["ETag"] = f'"{body["etag"]}"'
    return body


def _refused(exc: WriteRefusedError) -> JSONResponse:
    return error_response(exc.http_status, exc.code, exc.detail)


def _config_error(exc: CatalogueError) -> JSONResponse:
    return error_response(
        422,
        CONFIG_ERROR,
        "The model catalogue could not be loaded; fix the file and try again.",
        file=exc.file,
    )


@router.get("/console/settings", response_model=ConsoleSettings)
def get_settings(request: Request, response: Response) -> dict[str, Any] | JSONResponse:
    """Why: Admin › Models shows the console's default model, where it came
    from, and whether ``console.yaml`` now says something else.
    What: ``ConsoleSettings`` for the running console plus the file's etag
    (body and ``ETag`` header); 422 ``not_a_file``/``too_large`` or 409
    ``symlink_refused`` for an unreadable path (never a 500 or a hang); 503
    without turn support. A catalogue that cannot be loaded leaves
    ``file_default`` null and ``stale`` false.
    Test: tests/test_ui_console_settings.py::test_get_reports_source_and_etag.
    """
    ctx: ConsoleContext | None = getattr(request.app.state, "console", None)
    if ctx is None:
        return console_unavailable()
    try:
        current = read_settings(ctx.project_root)
    except WriteRefusedError as exc:
        return _refused(exc)
    try:
        file_default = validated_default(
            current.saved,
            ctx.default_runtime,
            demo=ctx.demo,
            registry=load_registry(ctx.project_root),
        )
    except CatalogueError:
        return _answer(response, _view(ctx, current.etag, current.state, None, known=False))
    return _answer(response, _view(ctx, current.etag, current.state, file_default, known=True))


@router.patch("/console/settings", response_model=ConsoleSettings, responses=REFUSAL_RESPONSES)
async def patch_settings(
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
    model = body.default_model
    try:
        etag = require_if_match(if_match, path)
        registry = load_registry(ctx.project_root)  # e3 S2: the project file (M5)
        refused = validate_default(model, ctx.default_runtime, demo=ctx.demo, registry=registry)
        current = read_settings(ctx.project_root)
        file_default = validated_default(
            current.saved, ctx.default_runtime, demo=ctx.demo, registry=registry
        )
    except WriteRefusedError as exc:
        return _refused(exc)
    except CatalogueError as exc:
        return _config_error(exc)
    if refused is not None:
        return error_response(422, refused.code, refused.detail, **refused.extra)
    if etag != current.etag:
        return _refused(DriftError(path))
    if file_default != ctx.default_model and not body.confirm_overwrite:
        return error_response(
            409,
            STALE_FILE,
            "console.yaml was changed on disk and differs from this console's default; "
            "restart to apply it, or confirm to overwrite it.",
        )
    if current.state == FILE_INVALID and not body.confirm_replace:
        return error_response(
            409,
            INVALID_FILE,
            "console.yaml is not a valid YAML mapping; confirm to replace it (a .bak is kept).",
        )
    holder = manager.holder()
    if holder is not None:
        return in_progress_response(RunInProgress(*holder))
    if current.state != FILE_INVALID and current.saved == model:
        ctx.default_model = model  # nothing to write (critique #10); apply the file's value
        return _answer(response, _view(ctx, current.etag, current.state, model, known=True))
    with manager.start_gate():  # no run starts until the assignment below
        try:
            written = await run_in_threadpool(
                save_default,
                ctx.project_root,
                model,
                expected_etag=etag,
                confirm_tracked=body.confirm_tracked,
            )
        except WriteRefusedError as exc:
            return _refused(exc)
        ctx.default_model = model  # the one assignment (module docstring)
    return _answer(response, _view(ctx, written.etag, FILE_OK, model, known=True))
