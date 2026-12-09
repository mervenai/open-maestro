"""Console ASGI app factory (MAE-117, MAE-118; design §7.1).

FastAPI is imported inside :func:`create_app`, so importing this module (and
``open_maestro.cli``, which imports nothing from ``open_maestro.ui`` at load)
works without the ``[ui]`` extra.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from fastapi import FastAPI

    from open_maestro.ui.bootstrap import ConsoleContext

logger = logging.getLogger(__name__)
#: How often the ``--ui-idle-exit`` watcher looks at the idle clock (h1 DN-h1.4).
IDLE_CHECK_SECONDS = 15.0


def _attach_console(app: Any, console: ConsoleContext) -> None:
    """Why: the run routes, the SSE feed and the interactions route share one
    WebIO, one RunManager and one EventFeed per console process (Slice B).
    What: sets ``app.state.console``, ``feed``, ``webio`` and ``runs``; the feed
    subscribes to the bus now, so events are buffered from the first request.
    Test: create_app(..., console=ctx).state.runs.ctx is ctx.
    """
    from open_maestro.ui.runs import RunManager
    from open_maestro.ui.sse import EventFeed
    from open_maestro.ui.webio import WebIO

    app.state.console = console
    app.state.feed = EventFeed(console.bus)
    app.state.webio = WebIO(console.bus)
    app.state.runs = RunManager(console, app.state.webio)


async def close_console(app: Any) -> None:
    """Why: shutdown must finalise the active run and leave the singleton bus clean.
    What: cancels and awaits the active run (RunManager.shutdown), then closes
    the SSE feed; a no-op for an app without a console; idempotent.
    Test: after close_console, an emitted event is not buffered by the feed.
    """
    runs = getattr(app.state, "runs", None)
    if runs is not None:
        await runs.shutdown()
    feed = getattr(app.state, "feed", None)
    if feed is not None:
        feed.close()


async def watch_idle(
    app: Any,
    limit_seconds: float,
    on_idle: Callable[[], None],
    *,
    interval: float = IDLE_CHECK_SECONDS,
    sleep: Callable[[float], Awaitable[object]] = asyncio.sleep,
) -> None:
    """Why: an abandoned console must free its memory and temp copy even when
    the front door dies (MAE-308, h1 DN-h1.4).
    What: every ``interval`` seconds, once ``app.state.auth`` has been idle for
    ``limit_seconds`` and no run holds the slot (``runs.holder()``; a running
    run defers the exit), logs one warning, calls ``on_idle`` once and returns.
    A failing ``holder()`` (an unreadable ``run.lock``) is logged once and
    counts as busy, so the watch goes on (critique F4). The deferral is not
    bounded here: a scripted run waiting on a question holds the slot up to
    ``INTERACTION_TIMEOUT_SECONDS`` per interaction; the front door's hard cap
    is the guarantee (DN-h1.4, critique F5).
    Test: tests/test_ui_idle_exit.py (fake clock and sleep).
    """
    auth = app.state.auth
    holder_failed = False
    while True:
        await sleep(interval)
        if auth.idle_seconds() < limit_seconds:
            continue
        runs = getattr(app.state, "runs", None)
        try:
            busy = runs is not None and runs.holder() is not None
        except Exception:
            if not holder_failed:
                logger.exception("Idle check could not read the run slot; will retry.")
            holder_failed = True
            continue
        if busy:
            continue
        logger.warning(
            "Console idle for %d s (--ui-idle-exit); shutting down.", int(auth.idle_seconds())
        )
        on_idle()
        return


def _drop_422_without_input(app: Any) -> None:
    """Why: the routers document the 422 envelope on every route, but an
    operation with no parameter and no body (``GET /api/health``,
    ``POST /api/session/reset``...) cannot answer 422, so the contract should
    not say it may. (FastAPI includes routers lazily, so this edits the
    generated document rather than the routes.)
    What: wraps ``app.openapi`` to remove 422 from those operations.
    Test: tests/test_api_contract_e2.py::test_422_documents_the_envelopes_each_route_can_send.
    """
    generate = app.openapi

    def openapi() -> dict[str, Any]:
        if app.openapi_schema is None:
            schema: dict[str, Any] = generate()
            for item in schema.get("paths", {}).values():
                for operation in item.values():
                    if not operation.get("parameters") and "requestBody" not in operation:
                        operation.get("responses", {}).pop("422", None)
            _add_event_payloads(schema)
            _add_session_security(schema)
        return app.openapi_schema  # type: ignore[no-any-return]

    app.openapi = openapi


def _add_session_security(schema: dict[str, Any]) -> None:
    """Why: every guarded ``/api`` call needs ``X-Maestro-Session`` (MAE-179),
    but the guard is middleware, so FastAPI cannot see it (critique L-5).
    What: declares the ``MaestroSession`` apiKey header scheme, applies it
    globally, and opts out health, auth and the SSE stream (``?ticket=``).
    Test: tests/test_api_contract_e2.py::test_the_session_header_is_a_global_security_scheme.
    """
    from open_maestro.ui.auth import (
        AUTH_PATH,
        EVENTS_PATH,
        HEALTH_PATH,
        SESSION_HEADER,
        TICKET_PATH,
    )

    schema.setdefault("components", {})["securitySchemes"] = {
        "MaestroSession": {
            "type": "apiKey",
            "in": "header",
            "name": SESSION_HEADER,
            "description": (
                "Per-session secret from POST /api/auth. Without it a valid cookie "
                "answers 401 session_mismatch; GET /api/events may send a single-use "
                f"ticket from POST {TICKET_PATH} instead."
            ),
        }
    }
    schema["security"] = [{"MaestroSession": []}]
    for path in (AUTH_PATH, HEALTH_PATH, EVENTS_PATH):
        for operation in schema.get("paths", {}).get(path, {}).values():
            operation["security"] = []


def _add_event_payloads(schema: dict[str, Any]) -> None:
    """Why: event payloads are contract models from B1.2 (DN-e2-10), but no route
    returns them, so FastAPI leaves them out of the document and ``schema.d.ts``.
    What: adds every ``contract.event_payloads()`` model (and the models it
    references) to ``components.schemas``, in serialization mode like the
    responses; a component FastAPI already wrote is kept as is.
    Test: tests/test_api_contract_e2.py::test_event_payload_models_are_in_the_document.
    """
    from pydantic.json_schema import models_json_schema

    from open_maestro.ui.contract import event_payloads

    models = [(model, "serialization") for model in event_payloads().values()]
    _, defs = models_json_schema(models, ref_template="#/components/schemas/{model}")  # type: ignore[arg-type]
    components = schema.setdefault("components", {}).setdefault("schemas", {})
    for name, definition in defs.get("$defs", {}).items():
        components.setdefault(name, definition)


def create_app(
    project_root: Path,
    *,
    token: str,
    port: int,
    static_dir: Path | None = None,
    console: ConsoleContext | None = None,
    public_origin: str | None = None,
    idle_exit_seconds: float | None = None,
    on_idle: Callable[[], None] | None = None,
) -> FastAPI:
    """Why: one factory for the launcher and the tests, serving one project per process.
    What: a FastAPI app with the Host/Origin/cookie guard, ``POST /api/auth``,
    the routers (health, project + init, milestones, projects, prompts, runs +
    events, critic-gate decisions + the gates view, the reviews listing,
    awaiting-input, interactions, models/agents, session reset, and the e3
    Admin routers: console settings, admin models, admin registry, usage), a JSON error shape for
    HTTP and validation errors, and the SPA/fallback catch-all. ``port`` is the
    real bound port (it defines the allowed Host and Origin values and the cookie
    name); ``static_dir`` defaults to the packaged SPA build directory.
    ``console`` (built by ``ui.bootstrap``) enables turns; without it the run,
    event, interaction and agent routes answer 503 ``console_unavailable``.
    ``public_origin`` (demo only, h1 DN-h1.2) joins the guard's allowlists and
    makes the session cookie ``Secure``. With ``idle_exit_seconds`` and
    ``on_idle`` the lifespan runs :func:`watch_idle` (MAE-308).
    The lifespan shutdown calls :func:`close_console`. FastAPI's native
    telemetry is disabled (no spans, metrics, logs or OTLP auto-configuration).
    Test: tests/test_ui_app.py drives it through httpx.ASGITransport;
    tests/test_ui_telemetry.py checks telemetry stays off.
    """
    from fastapi import FastAPI
    from fastapi.exceptions import RequestValidationError
    from starlette.exceptions import HTTPException as StarletteHTTPException
    from starlette.requests import Request
    from starlette.responses import JSONResponse

    import open_maestro
    from open_maestro.ui.auth import (
        AUTH_PATH,
        TICKET_PATH,
        AuthState,
        GuardMiddleware,
        exchange_token,
        issue_event_ticket,
    )
    from open_maestro.ui.contract import (
        ERROR_RESPONSES,
        VALIDATION_RESPONSES,
        AuthSession,
        EventTicket,
    )
    from open_maestro.ui.routes import (
        admin_models,
        admin_registry,
        artifacts,
        awaiting,
        catalog,
        followups,
        gates,
        interactions,
        memory,
        milestones,
        project,
        projects,
        prompts,
        reviews,
        runs,
        session,
        settings,
        todos,
        usage,
    )
    from open_maestro.ui.static import DEFAULT_STATIC_DIR, mount_static

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        watcher = None
        if idle_exit_seconds is not None and on_idle is not None:
            watcher = asyncio.create_task(
                watch_idle(app, idle_exit_seconds, on_idle, interval=IDLE_CHECK_SECONDS)
            )
        yield
        if watcher is not None:
            watcher.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await watcher
        await close_console(app)

    app = FastAPI(
        title="Maestro console",
        version=open_maestro.__version__,
        docs_url=None,
        redoc_url=None,
        openapi_url="/api/openapi.json",
        lifespan=lifespan,
        # FastAPI >= 0.142 traces requests into any configured global OpenTelemetry
        # provider and exports over OTLP when FASTAPI_OTEL_AUTO_CONFIGURE=true. The
        # console sends nothing off-machine (design §7.10): all of it is off (MAE-271).
        # Older FastAPI only stores the unknown key in ``app.extra``.
        telemetry={"tracing": False, "metrics": False, "logs": False, "auto_configure": False},
    )
    app.state.project_root = Path(project_root).resolve()
    app.state.auth = AuthState(token=token, port=port, public_origin=public_origin)
    app.state.projects_open_lock = asyncio.Lock()  # one spawn at a time (routes.projects)
    if console is not None:
        _attach_console(app, console)

    @app.exception_handler(RequestValidationError)
    async def _invalid(_request: Request, exc: RequestValidationError) -> JSONResponse:
        errors = [
            {"loc": list(err.get("loc", ())), "msg": err.get("msg", "")} for err in exc.errors()
        ]
        return JSONResponse(
            {"error": "invalid_request", "detail": "Invalid request.", "errors": errors},
            status_code=422,
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(_request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = "not_found" if exc.status_code == 404 else f"http_{exc.status_code}"
        return JSONResponse(
            {"error": code, "detail": str(exc.detail)},
            status_code=exc.status_code,
            headers=getattr(exc, "headers", None),
        )

    app.add_api_route(
        AUTH_PATH,
        exchange_token,
        methods=["POST"],
        response_model=AuthSession,
        responses={**ERROR_RESPONSES, **VALIDATION_RESPONSES},
    )
    app.add_api_route(  # MAE-179: EventSource cannot send the secret header
        TICKET_PATH,
        issue_event_ticket,
        methods=["POST"],
        response_model=EventTicket,
        responses=ERROR_RESPONSES,
    )
    for module in (
        project,
        milestones,
        projects,
        prompts,
        reviews,
        runs,
        followups,
        awaiting,
        interactions,
        catalog,
        gates,
        artifacts,
        session,
        todos,
        memory,
        # e3 Admin: S0 registers them empty; S1-S4 own their bodies (plan §3.2).
        settings,
        admin_models,
        admin_registry,
        usage,
    ):
        app.include_router(module.router, responses={**ERROR_RESPONSES, **VALIDATION_RESPONSES})
    _drop_422_without_input(app)
    mount_static(app, static_dir if static_dir is not None else DEFAULT_STATIC_DIR)
    app.add_middleware(GuardMiddleware, auth=app.state.auth)
    return app
