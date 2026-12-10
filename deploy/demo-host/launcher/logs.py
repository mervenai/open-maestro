"""Structured, secret-free launcher logs (DN-h1.8, X-h1-10).

Every line is one JSON object with an ``event`` key. Identifiers that could
re-identify a visitor or open a session (the sid, the client IP) are logged
only as an 8-hex-digit keyed fingerprint; tokens, passwords, hashes, cookies,
headers, query strings and child stderr are never passed to :func:`log_event`.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import secrets

LOGGER_NAME = "demo_launcher"
logger = logging.getLogger(LOGGER_NAME)

# A per-process key: fingerprints correlate within one launcher run, while an
# unsalted sha256 of an IPv4 address would be reversible by enumeration.
_FINGERPRINT_KEY = secrets.token_bytes(32)


def fingerprint(value: str) -> str:
    """Why: logs must correlate one visitor's events without recording who they are.
    What: the first 8 hex digits of HMAC-SHA256(process key, value).
    Test: the same value gives the same 8 chars; two values differ.
    """
    return hmac.new(_FINGERPRINT_KEY, value.encode(), hashlib.sha256).hexdigest()[:8]


def log_event(event: str, **fields: object) -> None:
    """Why: one greppable line per lifecycle event (start, ready, reap, ratelimit, ...).
    What: logs ``{"event": event, **fields}`` as compact JSON at INFO.
    Test: caplog sees a record whose message parses to {"event": "start", ...}.
    """
    logger.info(json.dumps({"event": event, **fields}, separators=(",", ":"), sort_keys=True))


def silence_http_client_logs() -> None:
    """Why: httpx logs every proxied URL at INFO (SSE tickets ride in the query string)
    and httpcore logs request and response headers (cookies) at DEBUG (X-h1-10).
    What: raises both library loggers to WARNING, whatever the root level.
    Test: with caplog at DEBUG, a proxied ``?ticket=`` request leaves no trace.
    """
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)


def configure_logging() -> None:
    """Why: uvicorn's ``--log-level warning`` configures only uvicorn's own loggers.
    What: sends launcher INFO lines to stderr (the json-file log driver in compose).
    Test: after the call the launcher logger has a handler and level INFO.
    """
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(message)s"))
        logger.addHandler(handler)
    logger.setLevel(logging.INFO)
