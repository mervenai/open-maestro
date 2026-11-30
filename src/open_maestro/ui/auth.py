"""Loopback token auth for the console (MAE-118, design §7.10).

- At start-up the launcher creates a launch token (``secrets.token_urlsafe(32)``)
  and puts it only in the URL fragment, which browsers never send to the server.
- The SPA posts it to ``POST /api/auth`` and receives a random session id in an
  ``HttpOnly; SameSite=Strict; Path=/`` cookie named per port (cookies ignore
  ports, so two consoles must not share a name). The token is never the cookie.
- The token is single-use: the first successful exchange spends it, so a copy
  that leaks later (shell history, a screen share) opens nothing. Reloading the
  page keeps the session (the cookie); a browser without the cookie needs a
  relaunch of ``maestro --ui`` for a new URL.
- Every ``/api/*`` request except ``/api/auth`` and ``/api/health`` needs that
  cookie (401). Every request needs a ``Host`` of ``127.0.0.1:<port>`` or
  ``localhost:<port>`` (403; blocks DNS rebinding). State-changing requests whose
  ``Origin`` is present and is not this console are refused (403; blocks CSRF).
- No CORS headers are ever sent. Every response carries ``SECURITY_HEADERS``
  (no framing, nosniff, no referrer, a same-origin CSP), and a mutation body
  over 64 KiB (or without a length) is refused with 413 (e1 scan CS-04/CS-05).

The guard is a pure ASGI middleware (not ``BaseHTTPMiddleware``) so it does not
buffer the streaming responses that the SSE feed adds later.
"""

from __future__ import annotations

import json
import secrets
from collections import OrderedDict
from dataclasses import dataclass, field

from starlette.datastructures import Headers
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import get_route_path
from starlette.types import ASGIApp, Message, Receive, Scope, Send

AUTH_PATH = "/api/auth"
HEALTH_PATH = "/api/health"
_PUBLIC_API_PATHS = frozenset({AUTH_PATH, HEALTH_PATH})
_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_MAX_SESSIONS = 64
#: Request bodies above this are refused with 413 (e1 scan CS-05); the largest
#: legitimate body (an edited prompt) is a few KB.
MAX_BODY_BYTES = 64 * 1024
#: Sent on every response (e1 scan CS-04): no framing (clickjacking from another
#: loopback origin, which is same-site), no sniffing, no referrer, same-origin only.
SECURITY_HEADERS = [
    (b"x-frame-options", b"DENY"),
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"no-referrer"),
    (
        b"content-security-policy",
        b"default-src 'self'; img-src 'self' data:; font-src 'self' data:; "
        b"style-src 'self' 'unsafe-inline'; object-src 'none'; base-uri 'none'; "
        b"form-action 'self'; frame-ancestors 'none'",
    ),
]


class ErrorCode:
    """Why/What: the JSON ``error`` codes the guard and auth route return.
    Test: the 401/403 tests in tests/test_ui_app.py assert these values."""

    UNAUTHORIZED = "unauthorized"
    BAD_TOKEN = "bad_token"
    FORBIDDEN_HOST = "forbidden_host"
    FORBIDDEN_ORIGIN = "forbidden_origin"
    PAYLOAD_TOO_LARGE = "payload_too_large"


def cookie_name(port: int) -> str:
    """Why: browsers scope cookies by host, not port; two consoles must not collide.
    What: the session cookie name for the console on ``port``.
    Test: cookie_name(8765) == "om_session_8765".
    """
    return f"om_session_{port}"


def error_response(status: int, error: str, detail: str, **extra: object) -> JSONResponse:
    """Why: one error shape for the whole API (build plan §4.2).
    What: ``{"error": error, "detail": detail, **extra}`` with ``status``.
    Test: error_response(401, "x", "y").status_code == 401.
    """
    return JSONResponse({"error": error, "detail": detail, **extra}, status_code=status)


@dataclass
class AuthState:
    """Why: the token, the live sessions and the allowed Host/Origin values
    belong to one console process and are checked on every request.
    What: token comparison, session issue/lookup, and ``check()`` which returns
    the refusal (status, code) for a request or None when it may proceed.
    Test: AuthState("t", 1).check("GET", "/api/project", "127.0.0.1:1", None, None)
    == (401, "unauthorized").
    """

    token: str
    port: int
    _sessions: OrderedDict[str, None] = field(default_factory=OrderedDict)
    _token_spent: bool = False

    @property
    def allowed_hosts(self) -> frozenset[str]:
        """What: the Host header values this console answers. Test: contains localhost:<port>."""
        return frozenset({f"127.0.0.1:{self.port}", f"localhost:{self.port}"})

    @property
    def allowed_origins(self) -> frozenset[str]:
        """What: the Origin values accepted on mutations. Test: contains http://127.0.0.1:<port>."""
        return frozenset(f"http://{host}" for host in self.allowed_hosts)

    @property
    def cookie_name(self) -> str:
        """What: this console's session cookie name (see :func:`cookie_name`)."""
        return cookie_name(self.port)

    def token_matches(self, candidate: object) -> bool:
        """Why: constant-time compare so the token cannot be guessed by timing.
        What: True when ``candidate`` is a string equal to the token.
        Test: token_matches("t") is True; token_matches(None) is False.
        """
        if not isinstance(candidate, str):
            return False
        return secrets.compare_digest(candidate.encode(), self.token.encode())

    def redeem_token(self, candidate: object) -> bool:
        """Why: design §7.10 makes the launch token one-time; a replayed URL must
        not mint a second session.
        What: True (and the token is spent) only for the first matching
        candidate; a wrong candidate leaves the token unspent. No await between
        check and spend, so two concurrent exchanges cannot both win.
        Test: redeem_token("t") is True, then redeem_token("t") is False.
        """
        if self._token_spent or not self.token_matches(candidate):
            return False
        self._token_spent = True
        return True

    def new_session(self) -> str:
        """Why: the cookie must not be the token (it would then leak via cookies).
        What: issues and remembers a random session id; keeps the newest 64.
        Test: is_session(new_session()) is True.
        """
        session = secrets.token_urlsafe(32)
        self._sessions[session] = None
        while len(self._sessions) > _MAX_SESSIONS:
            self._sessions.popitem(last=False)
        return session

    def is_session(self, value: str | None) -> bool:
        """What: True when ``value`` is a session issued by this process.
        Test: is_session("forged") is False."""
        return value is not None and value in self._sessions

    def check(
        self,
        method: str,
        path: str,
        host: str | None,
        origin: str | None,
        session: str | None,
    ) -> tuple[int, str] | None:
        """Why: one ordered decision for every request (Host, then Origin, then cookie).
        What: (status, error code) to refuse with, or None to let it through.
        Test: foreign host -> (403, forbidden_host); POST with Origin evil -> 403
        forbidden_origin; /api/project without session -> (401, unauthorized).
        """
        if host is None or host.lower() not in self.allowed_hosts:
            return 403, ErrorCode.FORBIDDEN_HOST
        if method.upper() not in _SAFE_METHODS and origin is not None:
            if origin.lower() not in self.allowed_origins:
                return 403, ErrorCode.FORBIDDEN_ORIGIN
        is_api = path == "/api" or path.startswith("/api/")
        if is_api and path not in _PUBLIC_API_PATHS and not self.is_session(session):
            return 401, ErrorCode.UNAUTHORIZED
        return None


_DETAILS = {
    ErrorCode.FORBIDDEN_HOST: "Host header is not this console's loopback address.",
    ErrorCode.FORBIDDEN_ORIGIN: "Origin does not match this console.",
    ErrorCode.PAYLOAD_TOO_LARGE: f"Request body over {MAX_BODY_BYTES} bytes or without a length.",
    ErrorCode.UNAUTHORIZED: (
        "No console session. The URL printed by `maestro --ui` works once; "
        "relaunch `maestro --ui` to get a new one."
    ),
}

_BAD_TOKEN_DETAIL = (
    "Token does not match this console or was already used; "
    "relaunch `maestro --ui` to get a new URL."
)


def body_too_large(method: str, headers: Headers) -> bool:
    """Why: uvicorn reads any body size into memory (e1 scan CS-05).
    What: True for a mutation whose Content-Length is missing (chunked; browsers
    always send one), malformed or over :data:`MAX_BODY_BYTES`.
    Test: tests/test_ui_hardening.py (413 cases)."""
    if method.upper() in _SAFE_METHODS:
        return False
    length = headers.get("content-length")
    if length is None:
        return "transfer-encoding" in headers
    return not (length.isdigit() and len(length) <= 12 and int(length) <= MAX_BODY_BYTES)


class GuardMiddleware:
    """Why: enforce :meth:`AuthState.check` before any route or static file runs.
    What: pure ASGI middleware; refuses with a JSON error, otherwise passes through.
    Test: tests/test_ui_app.py (401, 403 host, 403 origin cases).
    """

    def __init__(self, app: ASGIApp, auth: AuthState) -> None:
        self.app = app
        self.auth = auth

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)  # lifespan
            return
        headers = Headers(scope=scope)
        request = Request(scope)
        method = scope.get("method", "GET")
        refusal = self.auth.check(
            method,
            get_route_path(scope),  # the path the router matches (root_path stripped)
            headers.get("host"),
            headers.get("origin"),
            request.cookies.get(self.auth.cookie_name),
        )
        if refusal is None and body_too_large(method, headers):
            refusal = 413, ErrorCode.PAYLOAD_TOO_LARGE

        async def send_secured(message: Message) -> None:
            if message["type"] == "http.response.start":
                message["headers"] = [*message.get("headers", []), *SECURITY_HEADERS]
            await send(message)

        if refusal is None:
            await self.app(scope, receive, send_secured)
            return
        status, code = refusal
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        await error_response(status, code, _DETAILS[code])(scope, receive, send_secured)


async def exchange_token(request: Request) -> Response:
    """Why: turns the single-use URL token into an HttpOnly cookie the SPA cannot read.
    What: ``POST /api/auth {"token": ...}`` -> 204 + Set-Cookie the first time;
    a wrong or already-spent token -> 401 bad_token (existing sessions stay valid).
    Test: wrong token -> 401 without Set-Cookie; right token -> 204 and later 200s;
    the same token again -> 401.
    """
    auth: AuthState = request.app.state.auth
    try:
        payload = json.loads(await request.body())
    except (ValueError, UnicodeDecodeError):
        payload = None
    candidate = payload.get("token") if isinstance(payload, dict) else None
    if not auth.redeem_token(candidate):
        return error_response(401, ErrorCode.BAD_TOKEN, _BAD_TOKEN_DETAIL)
    response = Response(status_code=204)
    response.set_cookie(
        auth.cookie_name,
        auth.new_session(),
        httponly=True,
        samesite="strict",
        path="/",
    )
    return response
