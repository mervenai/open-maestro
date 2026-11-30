"""Secret redaction for everything Maestro persists or streams (MAE-167, scan S-04).

One redactor shared by the run-record sidecars (``runs/<id>.ndjson``, ``.md``,
``.yaml``), the ``--stream`` NDJSON/text output and, from MAE-125, the SSE feed,
so the three never disagree about what counts as a secret (design §7.7).

Rules, applied to a deep copy:

- **Secret-named keys.** A mapping key whose words name a credential
  (``api_key``/``apiKey``/``x-api-key``, ``token``, ``secret``, ``password``,
  ``authorization``, ``cookie``/``set-cookie``, ``credential(s)``,
  ``private_key``) has its string value replaced by ``[REDACTED]``. Matching is
  by word, so ``tokens_used`` and ``input_tokens`` (usage counts) are kept.
- **Secret-shaped strings**, anywhere: ``sk-…`` (OpenAI/Anthropic), ``ghp_…``
  and the other GitHub token prefixes, ``xox[baprs]-…`` (Slack), ``AKIA…``/
  ``ASIA…`` (AWS), ``AIza…`` (Google), ``Bearer``/``Basic`` credentials, PEM
  private-key blocks, and ``NAME=value``/``Name: value`` assignments whose name
  ends in a credential word (env lines, HTTP headers). A 32+ character hex run
  is redacted only in that last case, when the name says it is a secret: on its
  own it is usually a commit sha or a digest.
- **Truncation.** Strings longer than ``max_bytes`` (4 KB by default) keep
  their first ``max_bytes`` UTF-8 bytes plus ``…[truncated N bytes]``.

``redact`` is idempotent: redacting its output changes nothing.
"""

from __future__ import annotations

import json
import re
from typing import Any

REDACTED = "[REDACTED]"
MAX_STRING_BYTES = 4096

_TRUNCATED_RE = re.compile(r"…\[truncated \d+ bytes\]\Z")

# Words that make a key (or an assignment's name) a credential.
_SECRET_WORDS = frozenset(
    {"token", "secret", "password", "passwd", "authorization", "cookie", "apikey"}
    | {"credential", "credentials"}
)
_KEY_PAIR_RE = re.compile(r"(?:^|_)(?:api|private|access)_key(?:_|$)")
_CAMEL_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_WORD_SPLIT_RE = re.compile(r"[^a-z0-9]+")

# Name ending in a credential word, then ``=`` or ``:``, then the value.
_NAME = r"[A-Za-z0-9_.-]*(?:api[_-]?key|token|secret|password|passwd|credentials?|authorization)"
_NOT_DONE = rf"(?!{re.escape(REDACTED)})"
_ASSIGNMENT_RE = re.compile(
    rf"(?i)\b({_NAME})([\"']?\s*[:=]\s*)([\"']?){_NOT_DONE}"
    r"((?:(?:bearer|basic|token)\s+)?[^\s\"'&;,]+)"
)
# Cookie headers carry several ``k=v; k2=v2`` pairs: redact to the end of the value.
_COOKIE_RE = re.compile(rf"(?i)\b((?:set-)?cookie)(\s*:\s*){_NOT_DONE}([^\s\"'][^\r\n\"']*)")
_PEM_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----(?:[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----|[\s\S]*)"
)
_BEARER_RE = re.compile(rf"(?i)\b(bearer|basic)(\s+){_NOT_DONE}[A-Za-z0-9._~+/=-]{{8,}}")
_TOKEN_PATTERNS = (
    re.compile(r"\bsk-[A-Za-z0-9_-]{20,}"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{22,}"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{6,}"),
    re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{35}"),
)


def is_secret_key(key: str) -> bool:
    """Why: a credential field must be blanked whatever its value looks like.
    What: True when ``key``'s words (split on case changes and punctuation)
    include a credential word, or it contains ``api_key``/``private_key``/``access_key``.
    Test: True for "api_key", "apiKey", "x-api-key", "Authorization", "set-cookie",
    "GITHUB_TOKEN"; False for "tokens_used", "input_tokens", "session_id".
    """
    words = [w for w in _WORD_SPLIT_RE.split(_CAMEL_RE.sub("_", key).lower()) if w]
    return any(w in _SECRET_WORDS for w in words) or bool(_KEY_PAIR_RE.search("_".join(words)))


def _truncate(text: str, max_bytes: int) -> str:
    """Why: one pasted file or tool dump must not bloat every log line.
    What: keeps the first ``max_bytes`` UTF-8 bytes (no split character) plus
    ``…[truncated N bytes]``; an already-truncated string is left alone.
    Test: _truncate("a" * 5000, 4096) == "a" * 4096 + "…[truncated 904 bytes]".
    """
    raw = text.encode("utf-8")
    if len(raw) <= max_bytes:
        return text
    match = _TRUNCATED_RE.search(text)
    if match and len(text[: match.start()].encode("utf-8")) <= max_bytes:
        return text
    kept = raw[:max_bytes].decode("utf-8", errors="ignore")
    return f"{kept}…[truncated {len(raw) - len(kept.encode('utf-8'))} bytes]"


def redact_text(text: str, *, max_bytes: int | None = MAX_STRING_BYTES) -> str:
    """Why: secrets reach logs inside free text (commands, tool output, replies).
    What: replaces every secret-shaped substring (module docstring) with
    ``[REDACTED]``, then truncates to ``max_bytes`` (``None``: no truncation).
    Test: redact_text("OPENAI_API_KEY=sk-" + "a" * 30) == "OPENAI_API_KEY=[REDACTED]".
    """
    text = _PEM_RE.sub(REDACTED, text)
    text = _COOKIE_RE.sub(rf"\1\2{REDACTED}", text)
    text = _ASSIGNMENT_RE.sub(rf"\1\2\3{REDACTED}", text)
    text = _BEARER_RE.sub(rf"\1\2{REDACTED}", text)
    for pattern in _TOKEN_PATTERNS:
        text = pattern.sub(REDACTED, text)
    return text if max_bytes is None else _truncate(text, max_bytes)


def redact(obj: Any, *, max_bytes: int | None = MAX_STRING_BYTES) -> Any:
    """Why: event payloads and records are nested JSON; every string must be checked.
    What: a deep copy of ``obj`` (dicts, lists, tuples -> lists) where values of
    secret-named keys become ``[REDACTED]`` and every other string goes through
    ``redact_text``. Non-string scalars are returned unchanged. Idempotent.
    Test: redact({"api_key": "x", "n": 1, "t": ["Bearer abcdefgh123"]}) ==
    {"api_key": "[REDACTED]", "n": 1, "t": ["Bearer [REDACTED]"]}.
    """
    if isinstance(obj, str):
        return redact_text(obj, max_bytes=max_bytes)
    if isinstance(obj, dict):
        return {
            key: REDACTED
            if isinstance(key, str) and isinstance(value, str) and value and is_secret_key(key)
            else redact(value, max_bytes=max_bytes)
            for key, value in obj.items()
        }
    if isinstance(obj, list | tuple):
        return [redact(item, max_bytes=max_bytes) for item in obj]
    return obj


def redact_payload(payload: dict[str, Any], *, max_bytes: int | None = MAX_STRING_BYTES) -> Any:
    """Why: bus payloads may hold arbitrary objects that ``json.dumps(default=str)``
    would stringify *after* redaction, leaking whatever their ``str()`` shows.
    What: normalises ``payload`` through JSON (``default=str``) first, then ``redact``s it.
    Test: redact_payload({"o": Obj()}) redacts a key inside ``str(Obj())``.
    """
    return redact(json.loads(json.dumps(payload, default=str)), max_bytes=max_bytes)
