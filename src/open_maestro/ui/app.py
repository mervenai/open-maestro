"""Console ASGI app factory (MAE-117, MAE-118; design §7.1).

FastAPI is imported inside :func:`create_app`, so importing this module (and
``open_maestro.cli``, which imports nothing from ``open_maestro.ui`` at load)
works without the ``[ui]`` extra.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from fastapi import FastAPI


def create_app(
    project_root: Path,
    *,
    token: str,
    port: int,
    static_dir: Path | None = None,
) -> FastAPI:
    """Why: one factory for the launcher and the tests, serving one project per process.
    What: a FastAPI app with the Host/Origin/cookie guard, ``POST /api/auth``,
    the routers (health, project + init, milestones, projects), a JSON error shape for
    HTTP errors, and the SPA/fallback catch-all. ``port`` is the real bound port
    (it defines the allowed Host and Origin values and the cookie name);
    ``static_dir`` defaults to the packaged SPA build directory.
    Test: tests/test_ui_app.py drives it through httpx.ASGITransport.
    """
    from fastapi import FastAPI
    from starlette.exceptions import HTTPException as StarletteHTTPException
    from starlette.requests import Request
    from starlette.responses import JSONResponse

    import open_maestro
    from open_maestro.ui.auth import AUTH_PATH, AuthState, GuardMiddleware, exchange_token
    from open_maestro.ui.routes import milestones, project, projects
    from open_maestro.ui.static import DEFAULT_STATIC_DIR, mount_static

    app = FastAPI(
        title="Maestro console",
        version=open_maestro.__version__,
        docs_url=None,
        redoc_url=None,
        openapi_url="/api/openapi.json",
    )
    app.state.project_root = Path(project_root).resolve()
    app.state.auth = AuthState(token=token, port=port)
    app.state.projects_open_lock = asyncio.Lock()  # one spawn at a time (routes.projects)

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(_request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = "not_found" if exc.status_code == 404 else f"http_{exc.status_code}"
        return JSONResponse(
            {"error": code, "detail": str(exc.detail)},
            status_code=exc.status_code,
            headers=getattr(exc, "headers", None),
        )

    app.add_api_route(AUTH_PATH, exchange_token, methods=["POST"], status_code=204)
    app.include_router(project.router)
    app.include_router(milestones.router)
    app.include_router(projects.router)
    mount_static(app, static_dir if static_dir is not None else DEFAULT_STATIC_DIR)
    app.add_middleware(GuardMiddleware, auth=app.state.auth)
    return app
