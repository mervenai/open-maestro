"""Cookie-routed reverse proxy to one visitor's console, SSE included (DN-h1.3/4/7).

Rules (each is tested):

- ``Host`` and ``Origin`` go upstream **unchanged**: the console's own guard
  (``--ui-public-origin``) decides; nothing is rewritten.
- Hop-by-hop headers, ``Forwarded``, ``X-Real-IP`` and every ``X-Forwarded-*``
  are stripped. ``Cookie`` is rebuilt to hold **only** ``om_session_<port>`` of
  the target console (never ``__Host-demo_sid`` or another console's cookie).
- Request bodies are read whole (over ``MAX_BODY_BYTES`` -> 413) and re-sent
  with ``Content-Length``, because the console refuses chunked mutations.
- ``GET /api/events`` is read with no read timeout (the console's heartbeat is
  15 s; httpx's 5 s default would cut it); every other path has 60 s.
- Responses stream with ``aiter_raw()`` (bytes as sent, ``Content-Encoding``
  and ``Content-Length`` intact). A browser disconnect is watched concurrently,
  so even a silent stream closes its upstream at once; the upstream is always
  closed in ``finally``.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Callable, Iterable

import httpx
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.types import Receive, Scope, Send

from open_maestro.ui.auth import (
    AUTH_PATH,
    EVENTS_PATH,
    HEALTH_PATH,
    MAX_BODY_BYTES,
    TICKET_PATH,
    cookie_name,
)

HOP_BY_HOP = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "proxy-connection",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
    }
)
_DROP_REQUEST = HOP_BY_HOP | {"content-length", "cookie", "forwarded", "x-real-ip"}
_DROP_RESPONSE = HOP_BY_HOP | {"server", "date"}  # the launcher's uvicorn sets its own date
STREAM_TIMEOUT = httpx.Timeout(connect=5.0, read=None, write=10.0, pool=5.0)
DEFAULT_TIMEOUT = httpx.Timeout(connect=5.0, read=60.0, write=10.0, pool=5.0)


def counts_as_activity(method: str, path: str, status: int) -> bool:
    """Why: one idle definition for the launcher and the console (DN-h1.4, critique 14).
    What: True for a non-public ``/api/*`` request other than the event stream and its
    ticket, whose upstream status is not 401/403 (a spent tab never keeps a console up).
    Test: GET /api/project 200 -> True; GET /api/events, POST /api/events/ticket,
    /api/health, /api/auth, any 401/403 and GET / -> False.
    """
    if not path.startswith("/api/") or path in (AUTH_PATH, HEALTH_PATH):
        return False
    if (method, path) in (("GET", EVENTS_PATH), ("POST", TICKET_PATH)):
        return False
    return status not in (401, 403)


def only_cookie(header_values: Iterable[str], keep: str) -> str | None:
    """Why: consoles share one public host, so the browser sends every console's cookie
    and the launcher's own; the target must see only its own (DN-h1.3).
    What: the ``Cookie`` value reduced to the ``keep`` pairs, or None.
    Test: "__Host-demo_sid=a; om_session_1=b; om_session_2=c", keep om_session_2
    -> "om_session_2=c".
    """
    kept = []
    for value in header_values:
        for item in value.split(";"):
            name, sep, _ = item.strip().partition("=")
            if sep and name == keep:
                kept.append(item.strip())
    return "; ".join(kept) or None


def _without(
    raw: Iterable[tuple[bytes, bytes]], drop: frozenset[str] | set[str]
) -> list[tuple[bytes, bytes]]:
    """Why: RFC 9110 §7.6.1: headers named in ``Connection`` are hop-by-hop too.
    What: ``raw`` minus ``drop``, ``X-Forwarded-*`` and every header ``Connection`` names.
    Test: "Connection: x-secret" drops an X-Secret header."""
    raw = list(raw)
    named = {
        token.strip().lower()
        for name, value in raw
        if name.lower() == b"connection"
        for token in value.decode("latin-1").split(",")
    }
    return [
        (name, value)
        for name, value in raw
        if (key := name.decode("latin-1").lower()) not in drop
        and key not in named
        and not key.startswith("x-forwarded-")
    ]


def upstream_headers(request: Request, port: int) -> list[tuple[bytes, bytes]]:
    """Why/What: the request headers sent to the console per the module rules.
    Test: X-Forwarded-For and Transfer-Encoding dropped; Host and Origin verbatim."""
    headers = _without(request.headers.raw, _DROP_REQUEST)
    cookie = only_cookie(request.headers.getlist("cookie"), cookie_name(port))
    if cookie:
        headers.append((b"cookie", cookie.encode("latin-1")))
    return headers


class BodyTooLargeError(Exception):
    """Why/What: a request body over MAX_BODY_BYTES (or with a bad length) -> 413.
    Test: a 64 KiB + 1 body through the proxy -> 413."""


async def read_body(request: Request, limit: int = MAX_BODY_BYTES) -> bytes:
    """Why: the console refuses chunked mutations and bodies over 64 KiB (auth.py).
    What: the whole body, refusing early on a declared or actual size over ``limit``.
    Test: Content-Length 70000 -> BodyTooLargeError before reading."""
    declared = request.headers.get("content-length")
    if declared is not None and (not declared.isdigit() or int(declared) > limit):
        raise BodyTooLargeError
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > limit:
            raise BodyTooLargeError
    return bytes(body)


class StreamedResponse(Response):
    """An upstream response relayed byte for byte.

    Why: Starlette's StreamingResponse (ASGI 2.4) notices a disconnect only on the
    next write, which on a silent SSE stream is up to 15 s away, and does not close
    the upstream when it does (DN-h1.7: "upstream closed in finally").
    What: sends status and headers, pumps ``aiter_raw()`` while watching ``receive``
    for ``http.disconnect``, and closes the upstream in ``finally``.
    Test: close the browser side of a stream -> the fake console records the close.
    """

    def __init__(self, upstream: httpx.Response) -> None:
        super().__init__(status_code=upstream.status_code)
        self.upstream = upstream
        self.on_close: Callable[[], None] | None = None
        self.raw_headers = [
            (name.lower(), value) for name, value in _without(upstream.headers.raw, _DROP_RESPONSE)
        ]

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        async def pump() -> None:
            await send(
                {
                    "type": "http.response.start",
                    "status": self.status_code,
                    "headers": self.raw_headers,
                }
            )
            async for chunk in self.upstream.aiter_raw():
                await send({"type": "http.response.body", "body": chunk, "more_body": True})
            await send({"type": "http.response.body", "body": b"", "more_body": False})

        async def watch() -> None:
            while (await receive())["type"] != "http.disconnect":
                pass

        tasks = [asyncio.ensure_future(pump()), asyncio.ensure_future(watch())]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in tasks:
                task.cancel()
            for task in tasks:
                with contextlib.suppress(asyncio.CancelledError, OSError, httpx.HTTPError):
                    await task
            await self.upstream.aclose()
            if self.on_close is not None:
                self.on_close()


class Proxy:
    """Forwards one request to ``127.0.0.1:<port>``.

    Why: the SPA calls absolute ``/api/...`` paths, so routing is by cookie, not path.
    What: ``forward`` returns a :class:`StreamedResponse`, 413 or 502.
    Test: tests/test_demo_launcher.py proxy cases against the fake console.
    """

    def __init__(self, max_connections: int) -> None:
        """Why: the pool must hold every visitor's per-sid cap at once, so no visitor
        can queue another behind the pool timeout (critique F3).
        What: one client to 127.0.0.1 with ``max_connections`` connections.
        Test: Proxy(32).max_connections == 32."""
        self.max_connections = max_connections
        self.client = httpx.AsyncClient(
            timeout=DEFAULT_TIMEOUT,
            trust_env=False,
            limits=httpx.Limits(max_connections=max_connections),
        )

    async def forward(self, request: Request, port: int) -> Response:
        """Why/What: see the class. Errors before a response -> 502 JSON (no detail).
        Test: a closed port -> 502."""
        try:
            body = await read_body(request)
        except BodyTooLargeError:
            return JSONResponse({"error": "payload_too_large"}, status_code=413)
        raw_path = request.scope.get("raw_path") or request.url.path.encode()
        query = request.scope.get("query_string", b"")
        method, path = request.method, request.url.path
        upstream_request = self.client.build_request(
            method,
            httpx.URL(
                f"http://127.0.0.1:{port}", raw_path=raw_path + (b"?" + query if query else b"")
            ),
            headers=upstream_headers(request, port),
            content=body if body or method not in ("GET", "HEAD") else None,
            timeout=STREAM_TIMEOUT if (method, path) == ("GET", EVENTS_PATH) else DEFAULT_TIMEOUT,
        )
        try:
            upstream = await self.client.send(upstream_request, stream=True)
        except httpx.HTTPError:
            return JSONResponse({"error": "console_unavailable"}, status_code=502)
        return StreamedResponse(upstream)

    async def aclose(self) -> None:
        """Why/What: close the pooled client at shutdown. Test: lifespan exit."""
        await self.client.aclose()
