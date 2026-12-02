"""Project memory notes over the console API (e2 B3.2, MAE-135/AC3; DN-e2-8; design §7.11).

Basic Memory only, through the console's own client (``ConsoleContext.memory``,
built at start-up). Absence is the common case (demo, CI, many installs), so it
is a state, not an error: ``GET /api/memory/status`` says why memory is off
(no ``bm``, ``MAESTRO_MEMORY_BACKEND=none``, ``--no-memory``, demo mode, or the
legacy kuzu backend) and search and notes answer ``503 memory_unavailable``,
never 500. Each call has its own short budget (search 10 s, write 15 s, else
``504 memory_timeout``); none of this ever runs on a run or milestone path
(R-7), and the blocking ``is_initialized()`` is never called here.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
from typing import Any

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse

from open_maestro.events.redact import redact_text
from open_maestro.memory import BasicMemoryClient, KuzuMemoryClient, MemoryTimeoutError
from open_maestro.ui.auth import error_response
from open_maestro.ui.contract import (
    REFUSAL_RESPONSES,
    MemoryNote,
    MemoryNoteCreate,
    MemorySearchResults,
    MemoryStatus,
)

router = APIRouter(prefix="/api")
logger = logging.getLogger(__name__)

MEMORY_UNAVAILABLE = "memory_unavailable"
MEMORY_TIMEOUT = "memory_timeout"
EMPTY_NOTE = "empty_note"
SECRET_DETECTED = "secret_detected"

#: How much of a failed ``bm`` call's (redacted) error text a 503 carries.
_ERROR_CHARS = 300

#: Seconds a console memory call may take in total (DN-e2-8).
SEARCH_TIMEOUT = 10.0
WRITE_TIMEOUT = 15.0

#: High-confidence secret shapes a note is refused for, each with the class the
#: 422 names (B3 review, PM decision). Deliberately narrower than the event-log
#: redactor: prose such as ``password: must be 12 chars`` is a normal note.
SECRET_SHAPES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("an AWS access key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("an API key (sk-…)", re.compile(r"\bsk-[A-Za-z0-9_-]{20,}")),
    ("a GitHub token", re.compile(r"\b(?:ghp_|gho_|ghs_|github_pat_)[A-Za-z0-9_]{20,}")),
    ("a Slack token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}")),
    ("a JSON Web Token", re.compile(r"\beyJ[A-Za-z0-9_-]+\.eyJ[A-Za-z0-9_-]+\.")),
    ("a private key (PEM block)", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")),
    (
        "a credential (a long value after api_key, secret, token or password)",
        re.compile(
            r"(?i)(?:api[_-]?key|secret|token|password)\s*[:=]\s*['\"]?[A-Za-z0-9+/_-]{24,}"
        ),
    ),
)

BACKEND_BASIC = "basic-memory"
BACKEND_KUZU = "kuzu"
INSTALL_HINT = "Install Basic Memory (`uv tool install basic-memory`) and restart the console."


def memory_status(request: Request) -> dict[str, Any]:
    """Why: the screen must explain an absent memory calmly, with the reason.
    What: ``{available, backend, project, reason}``; available only for a
    Basic Memory client on a non-demo console. Never runs ``bm``.
    Test: tests/test_ui_memory.py::test_status_reasons.
    """
    console = getattr(request.app.state, "console", None)
    memory = getattr(console, "memory", None)
    if console is None:
        return _off(None, "This console was started without turn support, so memory is off.")
    if console.demo:
        return _off(None, "Demo mode: project memory is off.")
    if isinstance(memory, KuzuMemoryClient):
        return _off(
            BACKEND_KUZU,
            f"The legacy kuzu-memory backend is not supported here. {INSTALL_HINT}",
        )
    if isinstance(memory, BasicMemoryClient):
        return {
            "available": True,
            "backend": BACKEND_BASIC,
            "project": memory.project_name,
            "reason": None,
        }
    if os.environ.get("MAESTRO_MEMORY_BACKEND", "").strip().lower() == "none":
        return _off(None, "Memory is disabled (MAESTRO_MEMORY_BACKEND=none).")
    if not shutil.which("bm"):
        return _off(None, f"Basic Memory is not installed (no `bm` on PATH). {INSTALL_HINT}")
    return _off(None, "Memory is off for this console (started with --no-memory).")


def _off(backend: str | None, reason: str) -> dict[str, Any]:
    return {"available": False, "backend": backend, "project": None, "reason": reason}


def _client(request: Request) -> BasicMemoryClient | None:
    """What: the console's Basic Memory client when status says available, else None."""
    if not memory_status(request)["available"]:
        return None
    return request.app.state.console.memory  # type: ignore[no-any-return]


def _unavailable(request: Request) -> JSONResponse:
    reason = memory_status(request)["reason"] or "Project memory is not available."
    return error_response(503, MEMORY_UNAVAILABLE, reason)


def _failed(what: str, exc: Exception) -> JSONResponse:
    """Why: "never 500" (MAE-135/AC3) also covers a ``bm`` that fails or answers
    an unexpected shape; its own error text may hold config secrets.
    What: ``503 memory_unavailable`` with the error redacted and cut short.
    Test: tests/test_ui_memory.py::test_odd_bm_output_is_503_and_errors_are_redacted."""
    logger.warning("console memory %s failed: %s", what, redact_text(str(exc)))
    detail = redact_text(str(exc), max_bytes=None)[:_ERROR_CHARS]
    return error_response(503, MEMORY_UNAVAILABLE, f"Basic Memory {what} failed: {detail}")


def _timed_out(seconds: float) -> JSONResponse:
    return error_response(
        504, MEMORY_TIMEOUT, f"Basic Memory did not answer within {seconds:.0f} s; try again."
    )


@router.get("/memory/status", response_model=MemoryStatus)
async def get_memory_status(request: Request) -> dict[str, Any]:
    """Why: DN-e2-8: the notes panel shows search and "Remember" only when memory is on.
    What: :func:`memory_status`. Test: tests/test_ui_memory.py status cases."""
    return memory_status(request)


@router.get("/memory/search", response_model=MemorySearchResults)
async def search_memory(
    request: Request,
    q: str = Query(..., min_length=1, max_length=200, pattern=r"\S"),
    limit: int = Query(10, ge=1, le=25),
) -> JSONResponse:
    """Why: MAE-135/AC3: a note saved from the console is found by its search.
    What: ``{"results": [{title, permalink, snippet}]}`` from
    ``BasicMemoryClient.search``; ``503 memory_unavailable`` (also when ``bm``
    fails), ``504 memory_timeout``, ``422`` for ``q``/``limit`` out of range.
    Test: tests/test_ui_memory.py::test_search_maps_fake_bm_hits.
    """
    client = _client(request)
    if client is None:
        return _unavailable(request)
    try:
        async with asyncio.timeout(SEARCH_TIMEOUT):
            hits = await client.search(q.strip(), limit, timeout=SEARCH_TIMEOUT)
    except (TimeoutError, MemoryTimeoutError):
        return _timed_out(SEARCH_TIMEOUT)
    except Exception as exc:
        return _failed("search", exc)
    return JSONResponse(
        {
            "results": [
                {"title": h.title, "permalink": h.permalink, "snippet": h.snippet} for h in hits
            ]
        }
    )


@router.post(
    "/memory/notes",
    status_code=201,
    response_model=MemoryNote,
    responses={
        **REFUSAL_RESPONSES,
        200: {"model": MemoryNote, "description": "Identical content was already stored."},
    },
)
async def create_memory_note(request: Request, body: MemoryNoteCreate) -> JSONResponse:
    """Why: MAE-135/AC3: "Remember" from the console, stored via Basic Memory.
    What: ``201 {title, permalink, path, duplicate: false}`` for a new note in
    ``memory/``; ``200`` with ``duplicate: true`` and the existing note when the
    same content is already stored; ``422 empty_note`` / ``secret_detected``
    (a :data:`SECRET_SHAPES` match, named in ``detail``; checked before memory,
    so nothing secret reaches ``bm``); ``503``/``504``
    as search.
    Test: tests/test_ui_memory.py::test_remember_stores_in_memory_dir.
    """
    content = body.content.strip()
    if not content:
        return error_response(422, EMPTY_NOTE, "A note needs some text.")
    shape = secret_shape(content)
    if shape is not None:
        return error_response(
            422,
            SECRET_DETECTED,
            f"The note looks like {shape}; remove it and try again. Nothing was stored.",
        )
    client = _client(request)
    if client is None:
        return _unavailable(request)
    try:
        async with asyncio.timeout(WRITE_TIMEOUT):
            note = await client.store_note(
                content, body.note_type, {"source": "console"}, timeout=WRITE_TIMEOUT
            )
    except (TimeoutError, MemoryTimeoutError):
        return _timed_out(WRITE_TIMEOUT)
    except Exception as exc:
        return _failed("write", exc)
    if note is None:
        return error_response(
            503, MEMORY_UNAVAILABLE, "No Basic Memory project resolves for this directory."
        )
    payload = {
        "title": note.title,
        "permalink": note.permalink,
        "path": note.path,
        "duplicate": note.duplicate,
    }
    return JSONResponse(payload, status_code=200 if note.duplicate else 201)


def secret_shape(content: str) -> str | None:
    """Why: "Remember" must not store a live credential in a committable note, but
    ordinary prose about passwords and tokens is a normal note (B3 review).
    What: the class of the first :data:`SECRET_SHAPES` pattern ``content``
    matches (e.g. ``"an AWS access key"``), else None.
    Test: tests/test_ui_memory.py::test_secret_gate_refuses_secret_shapes and
    ::test_secret_gate_accepts_prose_about_secrets."""
    return next((label for label, pattern in SECRET_SHAPES if pattern.search(content)), None)
