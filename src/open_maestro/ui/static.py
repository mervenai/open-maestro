"""Serve the built SPA, or a Python-rendered fallback page (MAE-131, DN-3, design §10).

The SPA is built into ``src/open_maestro/ui/static/`` by ``scripts/build_ui.sh``
and is not committed. When ``index.html`` is missing (a Python-only checkout or
a wheel built without Node), ``/`` answers an instructive page instead of a 500.
The build is looked up per request, so building the SPA needs no restart.
"""

from __future__ import annotations

import html
import logging
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, Response

import open_maestro
from open_maestro.ui.auth import error_response

logger = logging.getLogger(__name__)

#: Where the wheel (and a local ``scripts/build_ui.sh``) puts the SPA build.
DEFAULT_STATIC_DIR = Path(__file__).resolve().parent / "static"

_API_LINKS = ("/api/health", "/api/project", "/api/milestones")


def fallback_page(project_name: str) -> str:
    """Why: a missing SPA build must explain itself, not 500 or show a blank page.
    What: a small self-contained HTML page with the build hint and the API links.
    Test: contains 'not built' and href="/api/health".
    """
    links = "\n".join(f'    <li><a href="{link}">{link}</a></li>' for link in _API_LINKS)
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>Maestro console</title>
  <style>
    body {{ font: 15px/1.5 system-ui, sans-serif; max-width: 40rem; margin: 3rem auto;
           padding: 0 1rem; color: #1f2328; }}
    code {{ background: #f3f4f6; padding: 0.1rem 0.3rem; border-radius: 4px; }}
  </style>
</head>
<body>
  <h1>Maestro console</h1>
  <p>Project <strong>{html.escape(project_name)}</strong> &middot;
     open-maestro {html.escape(open_maestro.__version__)}</p>
  <p>The console web app is not built in this installation, so only the API is
     available. From a source checkout, run <code>scripts/build_ui.sh</code>
     (needs Node) and reload this page.</p>
  <p>API (sign in first by opening the URL that <code>maestro --ui</code> printed):</p>
  <ul>
{links}
  </ul>
</body>
</html>
"""


def _resolve_asset(static_dir: Path, rel_path: str) -> Path | None:
    """Why: the catch-all route must never serve files outside the build directory.
    What: the file for ``rel_path`` under ``static_dir``, or None if absent or outside.
    Test: _resolve_asset(d, "../secret.txt") is None.
    """
    root = static_dir.resolve()
    candidate = (root / rel_path).resolve()
    if candidate != root and candidate.is_relative_to(root) and candidate.is_file():
        return candidate
    return None


def mount_static(app: FastAPI, static_dir: Path) -> None:
    """Why: one place for the SPA history fallback and the no-build fallback page.
    What: registers a catch-all GET route (after the API routers): ``/api/*``
    -> JSON 404; an existing build file -> that file; any other path ->
    ``index.html`` when built, else the fallback page. Errors degrade to the
    fallback page rather than a 500.
    Test: no build -> "/" is 200 with the hint; with index.html -> "/runs/x" serves it.
    """

    @app.api_route("/{full_path:path}", methods=["GET", "HEAD"], include_in_schema=False)
    def spa(full_path: str, request: Request) -> Response:
        if full_path == "api" or full_path.startswith("api/"):
            return error_response(404, "not_found", f"No API endpoint /{full_path}")
        project_name = request.app.state.project_root.name
        try:
            asset = _resolve_asset(static_dir, full_path) if full_path else None
            if asset is not None:
                return FileResponse(asset)
            index = static_dir / "index.html"
            if index.is_file():
                return FileResponse(index, headers={"Cache-Control": "no-cache"})
        except OSError as exc:  # unreadable build: say so instead of failing
            logger.warning("Console static files unavailable: %s", exc)
        return HTMLResponse(fallback_page(project_name), headers={"Cache-Control": "no-cache"})
