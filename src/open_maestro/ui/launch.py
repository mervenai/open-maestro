"""``maestro --ui``: run the console server on Maestro's own event loop (MAE-117).

Design §7.2 and build plan DN-7/DN-8:

- loopback only (``127.0.0.1`` / ``localhost``; argparse refuses anything else);
- the socket is bound here, so the real port (``--ui-port 0`` = any free port)
  is known before the URL is printed, the browser opens, or
  ``~/.open-maestro/ui-servers.yaml`` is written;
- ``uvicorn.Server.serve(sockets=[sock])`` is awaited inside
  ``asyncio.run(main_async())`` (never ``uvicorn.run``, which starts a second
  loop), exactly like ``--mcp-serve`` awaits its stdio server;
- Ctrl+C / SIGTERM shut down gracefully (lifespan shutdown) and exit 0; the
  ``ui-servers.yaml`` entry is removed on the way out.

FastAPI and uvicorn are imported only inside :func:`serve_ui`.
"""

from __future__ import annotations

import argparse
import contextlib
import logging
import os
import re
import secrets
import signal
import socket
import sys
import tempfile
import threading
import webbrowser
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import yaml

logger = logging.getLogger(__name__)

#: Message for a missing ``[ui]`` extra; the CLI prints it as ``Error: <hint>``.
UI_INSTALL_HINT = (
    "the console needs the optional 'ui' extra. Install it with: pip install 'open-maestro[ui]'"
)
#: Loopback hosts ``--ui-host`` accepts; v1 has no remote binding (design §7.2, D-2).
LOOPBACK_HOSTS = ("127.0.0.1", "localhost")
DEFAULT_HOST = "127.0.0.1"
#: A spawning parent (the Projects picker) passes the token here, never in argv.
TOKEN_ENV = "OPEN_MAESTRO_UI_TOKEN"
SERVERS_FILENAME = "ui-servers.yaml"
#: Fallback for ``--ui-public-origin``, read only under ``--demo`` (h1 DN-h1.1).
PUBLIC_ORIGIN_ENV = "OPEN_MAESTRO_UI_PUBLIC_ORIGIN"
#: ``--ui-idle-exit`` counts minutes of this many seconds.
IDLE_MINUTE_SECONDS = 60
_DNS_LABEL_RE = re.compile(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?")


class UINotInstalledError(ImportError):
    """Why: ``maestro --ui`` without the extra must print a hint, not a traceback.
    What: ImportError whose message is :data:`UI_INSTALL_HINT`.
    Test: with fastapi masked in sys.modules, ensure_ui_extra() raises it.
    """

    def __init__(self) -> None:
        super().__init__(UI_INSTALL_HINT)


def ensure_ui_extra() -> None:
    """Why: fail before binding a port when the server cannot run.
    What: imports fastapi and uvicorn; raises :class:`UINotInstalledError` if either is missing.
    Test: tests/test_cli_ui.py::test_ui_without_extra_prints_hint_and_exits_1.
    """
    try:
        import fastapi  # noqa: F401
        import uvicorn  # noqa: F401
    except ImportError as exc:
        raise UINotInstalledError() from exc


def _is_dns_name(host: str) -> bool:
    """Why: a public origin is always a DNS name (critique F6).
    What: True for two or more valid labels whose last one is not all digits.
    Test: True for "demo.test"; False for "localhost", "10.0.0.5", "-x-.test".
    """
    labels = host.split(".")
    return (
        len(labels) >= 2
        and all(_DNS_LABEL_RE.fullmatch(label) for label in labels)
        and not labels[-1].isdigit()
    )


def parse_public_origin(value: str) -> str:
    """Why: the guard compares Host and Origin exactly, so the one public origin
    must be canonical or it locks every visitor out (h1 DN-h1.2, critique 18).
    What: ``https://<host>[:<port>]`` with the host lower-cased and ``:443``
    dropped. The host must be a DNS name of two or more labels, none starting
    or ending with ``-``, and not an all-digit last label; so IP literals,
    ``localhost`` and single labels are refused (critique F6), as are http,
    userinfo, a path other than ``/``, a query or fragment, a bad or zero port
    and a trailing dot: ValueError starting "invalid public origin".
    Test: parse_public_origin("https://Demo.Test:443") == "https://demo.test".
    """
    reason = f"invalid public origin {value!r}: expected https://<host>[:<port>]"
    try:
        parts = urlsplit(value.strip())
        host, port = parts.hostname, parts.port
    except ValueError as exc:
        raise ValueError(f"{reason} ({exc})") from exc
    if (
        parts.scheme.lower() != "https"
        or host is None
        or not _is_dns_name(host)
        or port == 0
        or "@" in parts.netloc
        or parts.path not in ("", "/")
        or "?" in value
        or "#" in value
    ):
        raise ValueError(reason)
    return f"https://{host}" if port in (None, 443) else f"https://{host}:{port}"


def resolve_public_origin(args: argparse.Namespace) -> str | None:
    """Why: only the demo may be exposed (h1 DN-h1.1): a stale variable must
    neither block nor expose a local console.
    What: the canonical ``--ui-public-origin`` (argparse already refused it
    without ``--demo``), else under ``--demo`` the :data:`PUBLIC_ORIGIN_ENV`
    fallback (ValueError when invalid); without ``--demo`` the variable is
    ignored with one stderr warning and the result is None.
    Test: tests/test_ui_public_origin.py::test_env_fallback_is_read_only_under_demo.
    """
    flag = getattr(args, "ui_public_origin", None)
    if flag is not None:
        return parse_public_origin(flag)
    env = os.environ.get(PUBLIC_ORIGIN_ENV)
    if not env:
        return None
    if not getattr(args, "demo", False):
        print(
            f"Warning: {PUBLIC_ORIGIN_ENV} is ignored without --demo; serving loopback only.",
            file=sys.stderr,
        )
        return None
    return parse_public_origin(env)


def servers_file() -> Path:
    """Why/What: ``~/.open-maestro/ui-servers.yaml`` (resolved per call; tests move HOME).
    Test: servers_file().name == "ui-servers.yaml"."""
    return Path.home() / ".open-maestro" / SERVERS_FILENAME


def _read_servers(path: Path) -> list[dict[str, Any]]:
    """Why: a corrupt registry must not stop the console from starting.
    What: the ``servers`` list, or [] when absent or unreadable.
    Test: garbage file -> []."""
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return []
    servers = data.get("servers") if isinstance(data, dict) else None
    return [s for s in servers if isinstance(s, dict)] if isinstance(servers, list) else []


def _write_servers(path: Path, servers: list[dict[str, Any]]) -> None:
    """Why: readers (the Projects picker) must never see a half-written file.
    What: atomic replace of ``{"servers": [...]}``, mode 0600.
    Test: after write, yaml.safe_load(path) == {"servers": servers}."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{SERVERS_FILENAME}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            yaml.safe_dump({"servers": servers}, handle, sort_keys=False)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)


def record_server(port: int, project_root: Path) -> dict[str, Any]:
    """Why: the Projects picker reuses a live console instead of spawning one (§7.3).
    What: upserts ``{pid, port, path, started}`` for this process; no token is stored
    (OQ-e1-2 is open). Dead-pid pruning belongs to the registry (MAE-119).
    Test: entry present while serving; see tests/test_cli_ui.py.
    """
    entry = {
        "pid": os.getpid(),
        "port": port,
        "path": str(project_root),
        "started": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    path = servers_file()
    try:
        servers = [s for s in _read_servers(path) if s.get("pid") != entry["pid"]]
        _write_servers(path, [*servers, entry])
    except OSError as exc:
        logger.warning("Could not record the console in %s: %s", path, exc)
    return entry


def remove_server(entry: dict[str, Any]) -> None:
    """Why/What: drops this process's entry on exit; best effort, never raises.
    Test: after SIGINT the file lists no servers."""
    path = servers_file()
    try:
        servers = _read_servers(path)
        kept = [
            s for s in servers if (s.get("pid"), s.get("port")) != (entry["pid"], entry["port"])
        ]
        _write_servers(path, kept)
    except OSError as exc:
        logger.warning("Could not remove the console from %s: %s", path, exc)


def bind_loopback(host: str, port: int) -> socket.socket:
    """Why: the real port must be known before the URL is printed (DN-7).
    What: a listening IPv4 socket on 127.0.0.1 (``localhost`` binds the same
    address so it never lands on a non-loopback interface); ``port`` 0 = free port.
    Test: bind_loopback("127.0.0.1", 0).getsockname()[1] > 0.
    """
    if host not in LOOPBACK_HOSTS:
        raise ValueError(f"--ui-host must be one of {', '.join(LOOPBACK_HOSTS)}")
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", port))
        sock.listen(128)
    except OSError:
        sock.close()
        raise
    return sock


def _build_server(app: Any) -> Any:
    """Why: uvicorn re-raises a captured SIGINT after a graceful shutdown, which
    would turn Ctrl+C into a KeyboardInterrupt traceback and exit 130 under
    ``asyncio.run``. What: a ``uvicorn.Server`` whose signal capture only sets
    ``should_exit`` (a second Ctrl+C still forces exit) and restores the previous
    handlers. Test: SIGINT to the subprocess -> exit 0, no traceback.
    """
    import uvicorn

    class _ConsoleServer(uvicorn.Server):
        @contextlib.contextmanager
        def capture_signals(self) -> Iterator[None]:
            if threading.current_thread() is not threading.main_thread():
                yield
                return
            handled = (signal.SIGINT, signal.SIGTERM)
            originals = {sig: signal.signal(sig, self.handle_exit) for sig in handled}
            try:
                yield
            finally:
                for sig, handler in originals.items():
                    signal.signal(sig, handler)

    config = uvicorn.Config(
        app,
        log_level="warning",
        access_log=False,
        proxy_headers=False,  # h1 DN-h1.2: never trust X-Forwarded-* for client or scheme
        lifespan="on",
        timeout_graceful_shutdown=3,
    )
    return _ConsoleServer(config)


async def serve_ui(args: argparse.Namespace) -> int:
    """Why: the single entry point behind ``maestro --ui`` (MAE-117).
    What: checks the extra, builds the turn collaborators (``ui.bootstrap``:
    agents, source sync unless ``--skip-sync``, memory unless ``--no-memory``;
    exit 1 with no agents), binds the loopback socket, prints
    ``Maestro console: <url>#t=<token>`` to stderr, records the server, registers
    an initialised project in ``projects.yaml`` (best effort), opens the
    browser unless ``--no-browser``, and serves until Ctrl+C (or until
    ``--ui-idle-exit`` minutes without activity). Returns 0, 1 when uvicorn
    fails to start (e.g. a lifespan error), or 2 for an invalid
    ``OPEN_MAESTRO_UI_PUBLIC_ORIGIN`` under ``--demo`` (h1 DN-h1.2).
    Raises :class:`UINotInstalledError` without the extra. With ``--demo``
    (MAE-130) it serves a temporary copy of the demo fixture instead of the
    current directory (``ui.demo.prepare_demo_project``) and deletes it on exit.
    Test: tests/test_cli_ui.py (subprocess end to end; patched browser);
    tests/test_demo_mode.py for --demo.
    """
    ensure_ui_extra()
    try:
        public_origin = resolve_public_origin(args)
    except ValueError as exc:  # only the env fallback gets here; argparse checks the flag
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    if not getattr(args, "demo", False):
        return await _serve(args, Path.cwd().resolve(), public_origin)
    from open_maestro.ui.demo import prepare_demo_project

    with prepare_demo_project(args) as demo:
        return await _serve(args, demo.root, public_origin)


async def _serve(args: argparse.Namespace, project_root: Path, public_origin: str | None) -> int:
    """Why/What: the body of :func:`serve_ui` for one project root.
    ``--ui-idle-exit`` (MAE-308) stops the server as SIGTERM does once the
    console has been idle that long (``app.watch_idle``): a graceful exit 0.
    A public origin is announced on stderr and forces ``--no-browser``.
    Test: see serve_ui; tests/test_ui_idle_exit.py."""
    from open_maestro.ui.app import create_app
    from open_maestro.ui.bootstrap import NoAgentsError, build_console_context
    from open_maestro.ui.registry import register_cwd_if_initialized

    host = args.ui_host or DEFAULT_HOST
    token = os.environ.pop(TOKEN_ENV, None) or secrets.token_urlsafe(32)
    # Source sync and memory set-up block, so they run before serving (DN-7).
    try:
        console = await build_console_context(args, project_root)
    except NoAgentsError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    with bind_loopback(host, args.ui_port or 0) as sock:
        port = int(sock.getsockname()[1])
        url = f"http://{host}:{port}/#t={token}"
        idle_minutes = getattr(args, "ui_idle_exit", None)

        def stop() -> None:
            # The SIGTERM path, not ``should_exit`` alone: sse_starlette hooks
            # ``Server.handle_exit`` to end open event streams (h1 QA F-1).
            server.handle_exit(signal.SIGTERM, None)

        app = create_app(
            project_root,
            token=token,
            port=port,
            console=console,
            public_origin=public_origin,
            idle_exit_seconds=idle_minutes * IDLE_MINUTE_SECONDS if idle_minutes else None,
            on_idle=stop,
        )
        server = _build_server(app)
        if public_origin is not None:  # critique F7/F8: visible, and never a local browser
            print(
                f"INFO: public origin {public_origin} (Host allowlist + Secure cookie)",
                file=sys.stderr,
            )
            if not args.no_browser:
                print(
                    "INFO: --no-browser forced: this console is publicly exposed.", file=sys.stderr
                )
                args.no_browser = True
        print(f"Maestro console: {url}", file=sys.stderr, flush=True)
        entry = record_server(port, project_root)
        register_cwd_if_initialized(project_root)  # feeds the Projects picker (MAE-119)
        try:
            if not args.no_browser:
                webbrowser.open(url)
            await server.serve(sockets=[sock])
        finally:
            remove_server(entry)
    return 0 if server.started else 1
