"""Front-door routes, request guard and the uvicorn factory (MAE-310; DN-h1.3/6/8/11).

Routes (everything else is proxied to the visitor's console by sid):

- ``GET /_demo/``        password page, or "Continue your demo" with a live sid
- ``POST /_demo/start``  password -> reserve a slot -> spawn -> 303 ``/_demo/wait``;
  with a live sid it is a resume and nothing is hashed
- ``POST /_demo/resume`` live sid -> fresh console in the same slot (no password); with
  the demo's event stream open in another tab, a confirm page first
- ``GET /_demo/wait``    refreshes until ready, then 303 ``/#t=<token>`` exactly once
- ``GET /_demo/healthz`` liveness for Docker's HEALTHCHECK
- ``GET /_demo/style.css``

Every request must come from Caddy (``DEMO_TRUSTED_PROXY``) with
``Host == $DEMO_HOST``; every ``POST /_demo/*`` must carry
``Origin == https://$DEMO_HOST``; otherwise 403.

Run: ``uvicorn --factory demo_launcher.app:create_app`` (see the Dockerfile CMD).
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import html
import time
import urllib.parse
from collections.abc import AsyncIterator, Callable, Mapping
from functools import cache
from pathlib import Path
from string import Template

from fastapi import FastAPI, Request
from starlette.datastructures import Headers
from starlette.responses import HTMLResponse, JSONResponse, PlainTextResponse, Response
from starlette.types import ASGIApp, Receive, Scope, Send

from .auth import SlidingWindow, client_key, verify_password
from .instances import CapacityError, Instance, Registry, State
from .logs import configure_logging, fingerprint, log_event, silence_http_client_logs
from .proxy import (
    AUTH_PATH,
    EVENTS_PATH,
    BodyTooLargeError,
    Proxy,
    StreamedResponse,
    counts_as_activity,
    read_body,
)
from .settings import Settings, check_console

SID_COOKIE = "__Host-demo_sid"
PREFIX = "/_demo/"
HEALTHZ = "/_demo/healthz"
#: DN-h1.8 limits.
PASSWORD_ATTEMPTS_PER_MIN = 5
STARTS_PER_MIN = 3
GLOBAL_FAILURES_PER_MIN = 30
#: scrypt (n=2**14, r=8) needs 16 MiB per hash; bound concurrent hashes (memory, CPU).
MAX_CONCURRENT_HASHES = 2
#: Password checks admitted at once (hashing or waiting to); beyond it a request gets
#: 429 with Retry-After before its body is read, so a flood cannot queue without
#: bound ahead of the correct password (critique F1).
MAX_HASH_QUEUE = 8
#: Global hashes per second, spent before hashing (critique F1).
HASHES_PER_SECOND = 20
BUSY_RETRY_AFTER_S = 5
#: Retry-After on rate-limit 429s and the 503 "demo is full" page (QA F-1).
RETRY_AFTER_S = 60
#: Open event streams per visitor; the SPA needs one (a few with extra tabs).
MAX_STREAMS_PER_SID = 4
#: In-flight proxied requests per visitor, streams included; the upstream pool holds
#: this many per instance, so no visitor can starve another (critique F3).
MAX_REQUESTS_PER_SID = 16
MAX_FORM_BYTES = 4096
#: DN-h1.8 headers on every response the launcher itself produces. Referrer-Policy
#: is ``same-origin``, not ``no-referrer``: under ``no-referrer`` a real browser
#: serialises ``Origin: null`` on a form-navigation POST (Fetch standard), which
#: the guard below would 403 — no real browser could pass the gate (live QA LQ-1).
SECURITY_HEADERS = {
    "Cache-Control": "no-store",
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
    "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; form-action 'self'",
}
PAGES = Path(__file__).resolve().parent / "pages"
_LOOPBACK = ("127.0.0.1", "::1")
_GLOBAL = "*"


class Messages:
    """Why: user-facing strings live in one place (no magic strings in routes).
    What: the texts of the 401/429/503 pages. Test: the 503 page contains FULL."""

    WRONG_PASSWORD = "That password is not right."
    TOO_MANY_ATTEMPTS = "Too many attempts. Please wait a minute and try again."
    BUSY = "The demo is busy. Please try again in a few seconds."
    TOO_MANY_STARTS = "Too many starts from your network. Please wait a minute."
    ALREADY_RUNNING = (
        "A demo is already running from your network. Close it, or wait until it stops "
        "(after a few idle minutes), then try again."
    )
    FULL = "The demo is full; try again in a few minutes."
    FAILED = "Your demo console did not start. Please try again in a minute."
    EXPIRED = "Your demo reached its time limit. Enter the password to start a fresh one."


@cache
def _template(name: str) -> Template:
    return Template((PAGES / name).read_text())


def page(
    name: str, title: str, status: int = 200, *, head: str = "", **values: object
) -> HTMLResponse:
    """Why: every launcher page shares one layout and the DN-h1.8 headers.
    What: renders ``pages/<name>`` (values HTML-escaped) inside ``layout.html``.
    Test: page("message.html", "x", 503, message="<b>") escapes the tag, has the CSP.
    """
    body = _template(name).safe_substitute({k: html.escape(str(v)) for k, v in values.items()})
    text = _template("layout.html").substitute(head=head, title=html.escape(title), body=body)
    return HTMLResponse(text, status_code=status, headers=SECURITY_HEADERS)


def redirect(location: str) -> Response:
    """Why/What: a 303 carrying the DN-h1.8 headers. Test: Location and no-store set."""
    return Response(status_code=303, headers={**SECURITY_HEADERS, "Location": location})


class FrontDoorGuard:
    """Pure-ASGI request guard (no BaseHTTPMiddleware: it would buffer SSE).

    Why: defence in depth behind Caddy, and CSRF protection for ``/_demo/*`` (DN-h1.8).
    What: 403 unless the peer is ``DEMO_TRUSTED_PROXY`` with a usable
    ``X-Forwarded-For``, ``Host`` is ``$DEMO_HOST`` and, for ``POST /_demo/*``,
    ``Origin`` is ``https://$DEMO_HOST``. Stores the client key in ``scope["state"]``.
    ``/_demo/healthz`` from loopback (Docker's HEALTHCHECK) skips the checks.
    Test: wrong Host, foreign peer, missing Origin -> 403 each.
    """

    def __init__(self, app: ASGIApp, settings: Settings) -> None:
        self.app, self.settings = app, settings
        self._hosts = {settings.host, f"{settings.host}:443"}

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "websocket":  # no websocket routes: refuse before routing
            await send({"type": "websocket.close", "code": 1008})
            return
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        peer = (scope.get("client") or (None,))[0]
        if scope["path"] == HEALTHZ and peer in _LOOPBACK:
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        key = client_key(peer, headers.get("x-forwarded-for"), self.settings.trusted_proxy)
        refused = key is None or headers.get("host", "").lower() not in self._hosts
        if (
            not refused
            and scope["method"] == "POST"
            and scope["path"].startswith(PREFIX)
            and headers.get("origin", "").lower() != self.settings.origin
        ):
            refused = True
        if refused:
            log_event("forbidden", path_prefix=scope["path"][:7])
            response = PlainTextResponse("Forbidden", status_code=403, headers=SECURITY_HEADERS)
            await response(scope, receive, send)
            return
        scope.setdefault("state", {})["client_key"] = key
        await self.app(scope, receive, send)


def create_app(
    settings: Settings | None = None,
    *,
    clock: Callable[[], float] = time.monotonic,
    environ: Mapping[str, str] | None = None,
    proxy: Proxy | None = None,
) -> FastAPI:
    """Why: one factory for uvicorn (no arguments: env, logging, console gate) and tests
    (injected settings, clock and environment).
    What: the FastAPI app with ``app.state.registry`` and the guard installed. Refuses to
    start (ConfigError) on bad settings or a console without the h1 flags.
    Test: create_app(settings with a fake console) serves /_demo/.
    """
    if settings is None:
        configure_logging()
        settings = Settings.from_env()
    silence_http_client_logs()
    check_console(settings.console_cmd)
    settings.instance_root.mkdir(mode=0o700, parents=True, exist_ok=True)
    registry = Registry(settings, clock=clock, environ=environ)
    proxy = proxy or Proxy(settings.max_instances * MAX_REQUESTS_PER_SID)
    attempts = SlidingWindow(PASSWORD_ATTEMPTS_PER_MIN, clock=clock)
    failures = SlidingWindow(GLOBAL_FAILURES_PER_MIN, clock=clock)
    starts = SlidingWindow(STARTS_PER_MIN, clock=clock)
    hash_budget = SlidingWindow(HASHES_PER_SECOND, window=1.0, clock=clock)
    hashing = asyncio.Semaphore(MAX_CONCURRENT_HASHES)
    hash_admitted = 0

    @contextlib.asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        reaper = asyncio.create_task(registry.run_reaper())
        log_event("launcher_ready", max_instances=settings.max_instances)
        if settings.qa_password:  # critique F7: visible until it is rotated away (DN-h1.9)
            log_event("qa_password_enabled")
        try:
            yield
        finally:
            reaper.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await reaper
            await registry.shutdown()
            await proxy.aclose()

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.registry, app.state.settings, app.state.proxy = registry, settings, proxy
    app.add_middleware(FrontDoorGuard, settings=settings)

    def password_page(message: str = "", status: int = 200) -> HTMLResponse:
        return page(
            "password.html",
            "Password",
            status,
            message=message,
            idle=settings.idle_minutes,
            max=settings.max_minutes,
        )

    def refused(
        kind: str, key: str, message: str, retry_after: int = RETRY_AFTER_S
    ) -> HTMLResponse:
        log_event("ratelimit", kind=kind, ip=fingerprint(key))
        response = page("message.html", "Please wait", 429, message=message)
        response.headers["Retry-After"] = str(retry_after)
        return response

    async def form(request: Request) -> dict[str, list[str]]:
        body = await read_body(request, MAX_FORM_BYTES)
        return urllib.parse.parse_qs(body.decode("utf-8", "replace"), max_num_fields=4)

    async def resume_live(request: Request, key: str, inst: Instance) -> Response:
        """A live sid restarts its console without a password (and without hashing,
        critique F1); with the demo open in another tab it asks first (critique F12)."""
        try:
            confirmed = (await form(request)).get("confirm") == ["1"]
        except (BodyTooLargeError, ValueError):
            confirmed = False
        if inst.state is State.READY and inst.streams > 0 and not confirmed:
            return page("confirm.html", "Restart your demo?")
        return start_or_resume(request, key, password=False)

    def start_or_resume(request: Request, key: str, *, password: bool) -> Response:
        """The start path after a correct password, and resume: no await inside, so the
        cap check and the slot reservation are atomic. A resume (a live sid, with or
        without the password) keeps the slot's age, so the 90-minute cap holds."""
        if not starts.hit(key):
            return refused("start", key, Messages.TOO_MANY_STARTS)
        inst = registry.get(request.cookies.get(SID_COOKIE))
        if inst is not None and inst.state is not State.FAILED:
            if registry.restart(inst, fresh=password):
                log_event("resume", sid=inst.tag, ip=fingerprint(key))
            return redirect("/_demo/wait")
        try:
            inst = registry.reserve(key)
        except CapacityError as exc:
            if exc.per_ip:
                return refused("per_ip", key, Messages.ALREADY_RUNNING)
            log_event("full", ip=fingerprint(key))
            full = page("message.html", "Full", 503, message=Messages.FULL)
            full.headers["Retry-After"] = str(RETRY_AFTER_S)
            return full
        registry.launch(inst)
        log_event("start", sid=inst.tag, ip=fingerprint(key))
        response = redirect("/_demo/wait")
        response.set_cookie(
            SID_COOKIE, inst.sid, path="/", secure=True, httponly=True, samesite="strict"
        )
        return response

    @app.get(HEALTHZ)
    async def healthz() -> Response:
        return JSONResponse({"status": "ok"}, headers=SECURITY_HEADERS)

    @app.get("/_demo/style.css")
    async def stylesheet() -> Response:
        css = (PAGES / "style.css").read_text()
        return Response(css, media_type="text/css", headers=SECURITY_HEADERS)

    @app.get(PREFIX)
    async def front(request: Request) -> Response:
        inst = registry.get(request.cookies.get(SID_COOKIE))
        if inst is not None and inst.state in (State.READY, State.STARTING):
            return page("continue.html", "Continue")
        return password_page()

    @app.post("/_demo/start")
    async def start(request: Request) -> Response:
        nonlocal hash_admitted
        key: str = request.state.client_key
        inst = registry.get(request.cookies.get(SID_COOKIE))
        if inst is not None and inst.state is not State.FAILED:
            if not registry.expired(inst):
                return await resume_live(request, key, inst)
            await registry.stop(inst, "max_age")
        # Admission (critique F1): no await between these checks and the increment.
        if hash_admitted >= MAX_HASH_QUEUE or not hash_budget.allow(_GLOBAL):
            return refused("busy", key, Messages.BUSY, BUSY_RETRY_AFTER_S)
        if not attempts.hit(key):
            return refused("password", key, Messages.TOO_MANY_ATTEMPTS)
        hash_budget.record(_GLOBAL)
        hash_admitted += 1
        try:
            password = (await form(request)).get("password", [""])[0]
            async with hashing:
                ok = await asyncio.to_thread(verify_password, password, settings.password_hashes)
        except (BodyTooLargeError, ValueError):
            return password_page(Messages.WRONG_PASSWORD, 400)
        finally:
            hash_admitted -= 1
        if ok:  # never refused by the global rate: no lockout (DN-h1.8, critique 4)
            return start_or_resume(request, key, password=True)
        if not failures.hit(_GLOBAL):  # above the global rate: 429 for this request only
            return refused("global", key, Messages.TOO_MANY_ATTEMPTS)
        log_event("login_failed", ip=fingerprint(key))
        return password_page(Messages.WRONG_PASSWORD, 401)

    @app.post("/_demo/resume")
    async def resume(request: Request) -> Response:
        inst = registry.get(request.cookies.get(SID_COOKIE))
        if inst is None or inst.state is State.FAILED:
            return redirect(PREFIX)
        if registry.expired(inst):
            await registry.stop(inst, "max_age")
            return password_page(Messages.EXPIRED)
        return await resume_live(request, request.state.client_key, inst)

    @app.get("/_demo/wait")
    async def wait(request: Request) -> Response:
        inst = registry.get(request.cookies.get(SID_COOKIE))
        if inst is None:
            return redirect(PREFIX)
        if inst.state is State.FAILED:
            return page("message.html", "Not started", 503, message=Messages.FAILED)
        if inst.state is not State.READY:
            refresh = '<meta http-equiv="refresh" content="1">\n'
            return page("wait.html", "Starting", head=refresh)
        token, inst.token = inst.token, None  # handed out exactly once
        return redirect(f"/#t={token}" if token else "/")

    @app.api_route(
        "/{path:path}", methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]
    )
    async def forward(request: Request, path: str) -> Response:
        if path == "_demo":
            return redirect(PREFIX)
        if path.startswith("_demo/"):
            return PlainTextResponse("Not found", status_code=404, headers=SECURITY_HEADERS)
        inst = await registry.routable(request.cookies.get(SID_COOKIE))
        if inst is None or inst.port is None:
            if request.method in ("GET", "HEAD") and not path.startswith("api/"):
                return redirect(PREFIX)
            return JSONResponse({"error": "no_demo_session"}, 401, headers=SECURITY_HEADERS)
        stream = (request.method, request.url.path) == ("GET", EVENTS_PATH)
        # Reserve before the upstream call, release when the response ends (critique F3).
        if not inst.acquire(
            stream=stream, max_requests=MAX_REQUESTS_PER_SID, max_streams=MAX_STREAMS_PER_SID
        ):
            full = stream and inst.streams >= MAX_STREAMS_PER_SID
            return JSONResponse(
                {"error": "too_many_streams" if full else "too_many_requests"},
                429,
                headers={**SECURITY_HEADERS, "Retry-After": str(BUSY_RETRY_AFTER_S)},
            )
        release = functools.partial(inst.release, stream=stream)
        try:
            response = await proxy.forward(request, inst.port)
        except BaseException:
            release()
            raise
        if isinstance(response, StreamedResponse):
            response.on_close = release
        else:
            release()
        if (request.method, request.url.path) == ("POST", AUTH_PATH) and (
            response.status_code == 200
        ):
            inst.session_opened = True  # the one-shot token is spent (critique F5)
        if counts_as_activity(request.method, request.url.path, response.status_code):
            registry.touch(inst)
        return response

    return app
