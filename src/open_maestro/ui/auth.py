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
  cookie (401 ``unauthorized``) **and** the per-session secret that
  ``POST /api/auth`` returns in its body, sent as ``X-Maestro-Session`` (401
  ``session_mismatch``; MAE-179, e1 scan CS-01). Cookies ignore ports, so the
  browser also sends the cookie to every other 127.0.0.1 service; the secret
  lives only in this origin's ``sessionStorage`` and is never sent elsewhere,
  so a replayed cookie alone opens nothing. ``EventSource`` cannot set headers:
  ``GET /api/events`` accepts instead a ``?ticket=`` from
  ``POST /api/events/ticket``, single-use, bound to the session and valid for
  :data:`TICKET_TTL_SECONDS` (uvicorn's access log is off, so it is never logged).
- Every request needs a ``Host`` of ``127.0.0.1:<port>`` or
  ``localhost:<port>`` (403; blocks DNS rebinding). State-changing requests whose
  ``Origin`` is present and is not this console are refused (403; blocks CSRF).
  A demo console behind the hosted front door also accepts its one public
  origin (``--ui-public-origin``, h1 DN-h1.2): that exact Host and https
  Origin, and the session cookie gets ``Secure``. ``X-Forwarded-*`` is never read.
- Each request the guard lets through to a non-public ``/api/*`` path other
  than the SSE stream and its ticket stamps the idle clock that
  ``--ui-idle-exit`` reads (h1 DN-h1.4).
- No CORS headers are ever sent. Every response carries ``SECURITY_HEADERS``
  (no framing, nosniff, no referrer, a same-origin CSP), and a mutation body
  over 64 KiB (or without a length) is refused with 413 (e1 scan CS-04/CS-05).

The guard is a pure ASGI middleware (not ``BaseHTTPMiddleware``) so it does not
buffer the streaming responses that the SSE feed adds later.
"""

from __future__ import annotations

import json
import secrets
import time
from collections import OrderedDict
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from starlette.datastructures import Headers
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import get_route_path
from starlette.types import ASGIApp, Message, Receive, Scope, Send

AUTH_PATH = "/api/auth"
HEALTH_PATH = "/api/health"
EVENTS_PATH = "/api/events"
TICKET_PATH = "/api/events/ticket"
#: The request header carrying the per-session secret (MAE-179).
SESSION_HEADER = "X-Maestro-Session"
#: Lifetime of an SSE ticket: long enough for the SPA to open the stream.
TICKET_TTL_SECONDS = 30
_MAX_TICKETS = 256
_PUBLIC_API_PATHS = frozenset({AUTH_PATH, HEALTH_PATH})
#: Requests that do not count as activity for ``--ui-idle-exit`` (h1 DN-h1.4):
#: an open stream and its reconnect tickets keep no abandoned tab alive.
_IDLE_EXEMPT_PATHS = _PUBLIC_API_PATHS | {EVENTS_PATH, TICKET_PATH}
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
    SESSION_MISMATCH = "session_mismatch"


def cookie_name(port: int) -> str:
    """Why: browsers scope cookies by host, not port; two consoles must not collide.
    What: the session cookie name for the console on ``port``.
    Test: cookie_name(8765) == "om_session_8765".
    """
    return f"om_session_{port}"


def is_api_path(path: str) -> bool:
    """What: True for ``/api`` and anything under ``/api/``. Test: is_api_path("/apix") is False."""
    return path == "/api" or path.startswith("/api/")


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
    Each session (cookie value) has its own secret (MAE-179); both live only in
    this object, so a secret from another console instance or port never matches.
    ``public_origin`` is the canonical ``https://<host>[:<port>]`` from
    ``launch.parse_public_origin`` (demo only, h1 DN-h1.2), else None.
    Test: AuthState("t", 1).check("GET", "/api/project", "127.0.0.1:1", None, None)
    == (401, "unauthorized").
    """

    token: str
    port: int
    clock: Callable[[], float] = time.monotonic
    public_origin: str | None = None
    _sessions: OrderedDict[str, str] = field(default_factory=OrderedDict)
    _tickets: OrderedDict[str, tuple[str, float]] = field(default_factory=OrderedDict)
    _token_spent: bool = False
    _last_activity: float = field(init=False)

    def __post_init__(self) -> None:
        self._last_activity = self.clock()

    @property
    def _loopback_hosts(self) -> frozenset[str]:
        return frozenset({f"127.0.0.1:{self.port}", f"localhost:{self.port}"})

    @property
    def allowed_hosts(self) -> frozenset[str]:
        """What: the Host header values this console answers: loopback plus the
        public origin's host. Test: contains localhost:<port>."""
        public = {self.public_origin.removeprefix("https://")} if self.public_origin else set()
        return self._loopback_hosts | public

    @property
    def allowed_origins(self) -> frozenset[str]:
        """What: the Origin values accepted on mutations: ``http://`` loopback plus
        the https public origin. Test: contains http://127.0.0.1:<port>."""
        public = {self.public_origin} if self.public_origin else set()
        return frozenset(f"http://{host}" for host in self._loopback_hosts) | public

    def note_activity(self, path: str) -> None:
        """Why: ``--ui-idle-exit`` needs one definition of activity (h1 DN-h1.4).
        What: stamps the idle clock for a non-public ``/api/*`` path other than
        ``GET /api/events`` and ``POST /api/events/ticket``; the guard calls it
        only for requests it lets through.
        Test: tests/test_ui_idle_exit.py (stream and ticket do not count).
        """
        if is_api_path(path) and path not in _IDLE_EXEMPT_PATHS:
            self._last_activity = self.clock()

    def idle_seconds(self) -> float:
        """What: seconds since the last activity (or since start-up).
        Test: with a fake clock advanced by 60 after a request, 60."""
        return self.clock() - self._last_activity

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

    def new_session(self) -> tuple[str, str]:
        """Why: the cookie must not be the token (it would then leak via cookies),
        and the cookie alone must not authorise (MAE-179).
        What: issues and remembers a random session id and its own random
        secret; keeps the newest 64. Returns ``(session, secret)``.
        Test: s, k = new_session(); is_session(s) and secret_matches(s, k).
        """
        session, secret = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        self._sessions[session] = secret
        while len(self._sessions) > _MAX_SESSIONS:
            self._sessions.popitem(last=False)
        return session, secret

    def is_session(self, value: str | None) -> bool:
        """What: True when ``value`` is a session issued by this process.
        Test: is_session("forged") is False."""
        return value is not None and value in self._sessions

    def secret_matches(self, session: str | None, candidate: str | None) -> bool:
        """Why: the secret proves the request came from this console's own page.
        What: constant-time compare of ``candidate`` with ``session``'s secret.
        Test: secret_matches(s, k) is True; secret_matches(s, "x") is False.
        """
        expected = self._sessions.get(session) if session is not None else None
        if expected is None or candidate is None:
            return False
        return secrets.compare_digest(candidate.encode(), expected.encode())

    def issue_ticket(self, session: str) -> str:
        """Why: ``EventSource`` cannot send ``X-Maestro-Session`` (MAE-179).
        What: a random single-use ticket for ``session``, valid for
        :data:`TICKET_TTL_SECONDS`; expired ones are dropped, at most 256 kept.
        Test: redeem_ticket(issue_ticket(s), s) is True, the second time False.
        """
        now = self.clock()
        for stale in [t for t, (_, exp) in self._tickets.items() if exp <= now]:
            del self._tickets[stale]
        ticket = secrets.token_urlsafe(32)
        self._tickets[ticket] = (session, now + TICKET_TTL_SECONDS)
        while len(self._tickets) > _MAX_TICKETS:
            self._tickets.popitem(last=False)
        return ticket

    def redeem_ticket(self, ticket: str | None, session: str | None) -> bool:
        """What: True (and the ticket is spent) when ``ticket`` was issued to
        ``session`` and has not expired; any presented ticket is spent.
        Test: a ticket used with another session, or after 30 s, is False.
        """
        entry = self._tickets.pop(ticket, None) if ticket is not None else None
        return entry is not None and entry[0] == session and self.clock() < entry[1]

    def check(
        self,
        method: str,
        path: str,
        host: str | None,
        origin: str | None,
        session: str | None,
        secret: str | None = None,
        tickets: Sequence[str] = (),
    ) -> tuple[int, str] | None:
        """Why: one ordered decision for every request (Host, Origin, cookie, secret).
        What: (status, error code) to refuse with, or None to let it through.
        ``GET /api/events`` without the secret header may present one ``ticket``
        instead; every ticket presented is spent here, and more than one opens
        nothing (critique L-3). An ``/api/*`` mutation therefore never passes
        without the header, ``Origin`` or not (MAE-179 AC).
        Test: foreign host -> (403, forbidden_host); POST with Origin evil -> 403
        forbidden_origin; /api/project without session -> (401, unauthorized);
        with the cookie but no secret -> (401, session_mismatch).
        """
        if host is None or host.lower() not in self.allowed_hosts:
            return 403, ErrorCode.FORBIDDEN_HOST
        if method.upper() not in _SAFE_METHODS and origin is not None:
            if origin.lower() not in self.allowed_origins:
                return 403, ErrorCode.FORBIDDEN_ORIGIN
        if not is_api_path(path) or path in _PUBLIC_API_PATHS:
            return None
        if not self.is_session(session):
            return 401, ErrorCode.UNAUTHORIZED
        # Any ticket presented to the stream is spent here, whatever else the
        # request carries, so none outlives its first use.
        redeemed = [self.redeem_ticket(t, session) for t in tickets] if path == EVENTS_PATH else []
        ticket_ok = redeemed == [True]
        if self.secret_matches(session, secret):
            return None
        if ticket_ok and secret is None and method.upper() == "GET":
            return None
        return 401, ErrorCode.SESSION_MISMATCH


_DETAILS = {
    ErrorCode.FORBIDDEN_HOST: "Host header is not this console's address.",
    ErrorCode.FORBIDDEN_ORIGIN: "Origin does not match this console.",
    ErrorCode.PAYLOAD_TOO_LARGE: f"Request body over {MAX_BODY_BYTES} bytes or without a length.",
    ErrorCode.UNAUTHORIZED: (
        "No console session. The URL printed by `maestro --ui` works once; "
        "relaunch `maestro --ui` to get a new one."
    ),
    ErrorCode.SESSION_MISMATCH: (
        f"The session cookie alone does not authorise: send the {SESSION_HEADER} "
        "secret from POST /api/auth (or an SSE ticket on GET /api/events)."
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
        path = get_route_path(scope)  # the path the router matches (root_path stripped)
        refusal = self.auth.check(
            method,
            path,
            headers.get("host"),
            headers.get("origin"),
            request.cookies.get(self.auth.cookie_name),
            headers.get(SESSION_HEADER),
            request.query_params.getlist("ticket"),
        )
        if refusal is None and body_too_large(method, headers):
            refusal = 413, ErrorCode.PAYLOAD_TOO_LARGE

        async def send_secured(message: Message) -> None:
            if message["type"] == "http.response.start":
                message["headers"] = [*message.get("headers", []), *SECURITY_HEADERS]
            await send(message)

        if refusal is None:
            self.auth.note_activity(path)
            await self.app(scope, receive, send_secured)
            return
        status, code = refusal
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        await error_response(status, code, _DETAILS[code])(scope, receive, send_secured)


async def exchange_token(request: Request) -> Response:
    """Why: turns the single-use URL token into an HttpOnly cookie the SPA cannot read.
    MAE-179: the body carries the per-session secret the SPA sends back.
    What: ``POST /api/auth {"token": ...}`` -> 200 ``{"session_secret": ...}`` +
    Set-Cookie the first time; a wrong or already-spent token -> 401 bad_token
    (existing sessions stay valid).
    Test: wrong token -> 401 without Set-Cookie; right token -> 200 and later 200s
    with the header; the same token again -> 401.
    """
    auth: AuthState = request.app.state.auth
    try:
        payload = json.loads(await request.body())
    except (ValueError, UnicodeDecodeError):
        payload = None
    candidate = payload.get("token") if isinstance(payload, dict) else None
    if not auth.redeem_token(candidate):
        return error_response(401, ErrorCode.BAD_TOKEN, _BAD_TOKEN_DETAIL)
    session, secret = auth.new_session()
    response = JSONResponse({"session_secret": secret}, headers={"Cache-Control": "no-store"})
    response.set_cookie(
        auth.cookie_name,
        session,
        httponly=True,
        samesite="strict",
        secure=auth.public_origin is not None,  # served over https by the front door
        path="/",
    )
    return response


async def issue_event_ticket(request: Request) -> Response:
    """Why: ``EventSource`` cannot send the secret header (MAE-179).
    What: ``POST /api/events/ticket`` (the guard already checked cookie and
    secret) -> 200 ``{"ticket", "expires_in"}`` for ``GET /api/events?ticket=``.
    Test: tests/test_ui_session_secret.py (single use, expiry, other session).
    """
    auth: AuthState = request.app.state.auth
    ticket = auth.issue_ticket(request.cookies[auth.cookie_name])
    return JSONResponse(
        {"ticket": ticket, "expires_in": TICKET_TTL_SECONDS},
        headers={"Cache-Control": "no-store"},
    )
