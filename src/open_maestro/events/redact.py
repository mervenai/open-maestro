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
  ``ASIA…`` (AWS), a 40-character AWS secret access key (mixed case with a
  digit, ``/`` or ``+``: never a hex sha), ``sk_``/``rk_``/``pk_`` +
  ``live_``/``test_`` (Stripe), ``AIza…`` (Google), the password of a URL
  credential (``scheme://user:[REDACTED]@host``), ``Bearer``/``Basic``
  credentials (a token with a digit or base64 ``+/=``, or 20+ chars; never a
  plain word such as "Basic Engineer"), PEM private-key blocks, kubeconfig
  ``client-key-data`` and docker ``"auth"`` base64 values, and
  ``NAME=value``/``Name: value`` assignments whose name ends in a credential
  word or is ``secret_access_key`` (env lines, HTTP headers). A 32+ character hex run
  is redacted only in that last case, when the name says it is a secret: on its
  own it is usually a commit sha or a digest.
- **Truncation.** Strings longer than ``max_bytes`` (4 KB by default) keep
  their first ``max_bytes`` UTF-8 bytes plus ``…[truncated N bytes]``. Only
  that head (plus a 1 KB margin) is scanned, and every pattern is linear, so
  redaction time is bounded whatever the input (MAE-167 QA).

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

# A name ending in a credential word, then ``=`` or ``:``, then the value. Only
# the credential word is matched, not the rest of the name: the name is kept
# verbatim either way, and a ``[\w.-]*`` prefix backtracked quadratically on
# long runs like ``a.a.a…`` (MAE-167 QA). Each start position now costs O(1).
_NAME = (
    r"(?:api[_-]?key|secret[_-]?access[_-]?key|token|secret|password|passwd"
    r"|credentials?|authorization)"
)
_NOT_DONE = rf"(?!{re.escape(REDACTED)})"
_ASSIGNMENT_RE = re.compile(
    rf"(?i)({_NAME})([\"']?\s*[:=]\s*)([\"']?){_NOT_DONE}"
    r"((?:(?:bearer|basic|token)\s+)?[^\s\"'&;,]+)"
)
# Chars scanned past the truncation cut, so a secret that starts before the
# cut is matched whole (every pattern is anchored at the secret's start).
_SCAN_MARGIN = 1024
# Cookie headers carry several ``k=v; k2=v2`` pairs: redact to the end of the value.
_COOKIE_RE = re.compile(rf"(?i)\b((?:set-)?cookie)(\s*:\s*){_NOT_DONE}([^\s\"'][^\r\n\"']*)")
_PEM_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----(?:[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----|[\s\S]*)"
)
# ``Bearer``/``Basic`` then a credential-shaped token: 8+ token chars holding a
# digit or a base64 ``+/=``, or any 20+ char run. An ordinary word ("Visual
# Basic Engineer", "Bearer Authentication") is never a credential (MAE-209).
# The lookahead only scans the token's own chars, so the pattern stays linear.
_CRED_CHARS = r"A-Za-z0-9._~+/=-"
_BEARER_RE = re.compile(
    rf"(?i)\b(bearer|basic)(\s+){_NOT_DONE}"
    rf"(?:(?=[A-Za-z._~-]*[0-9+/=])[{_CRED_CHARS}]{{8,}}|[{_CRED_CHARS}]{{20,}})"
)
# ``scheme://user:password@`` (DSNs, git remotes): only the password goes. The
# lookbehind starts a scheme only at a word start, so each run is tried once.
_URL_CREDENTIAL_RE = re.compile(
    rf"(?i)((?<![a-z0-9+.-])[a-z][a-z0-9+.-]*://[^\s/:@]+:){_NOT_DONE}([^\s/@]+)(@)"
)
# An AWS secret access key on its own: exactly 40 base64 chars, bounded, with an
# upper- and a lower-case letter and a digit, ``/`` or ``+`` (a sha is lower hex).
# Each lookahead reads at most 40 chars, so the pattern stays linear.
_AWS_SECRET_RE = re.compile(
    r"(?<![A-Za-z0-9/+=])(?=[A-Za-z0-9/+]{40}(?![A-Za-z0-9/+=]))"
    r"(?=.{0,39}[A-Z])(?=.{0,39}[a-z])(?=.{0,39}[0-9/+])[A-Za-z0-9/+]{40}"
)
# A kubeconfig ``client-key-data`` (a base64 PEM key) or a docker ``"auth"``
# (base64 ``user:password``) value of at least 8 base64 chars (so ``"auth":
# "basic"`` stays): literal names then one base64 run, so linear.
_B64_FIELD_RE = re.compile(
    r"""(?i)(\bclient-key-data["']?\s*:\s*["']?|"auth"\s*:\s*")([A-Za-z0-9+/=]{8,})"""
)
_TOKEN_PATTERNS = (
    _AWS_SECRET_RE,
    re.compile(r"\b[spr]k_(?:live|test)_[A-Za-z0-9]{16,}"),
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


def _scrub(text: str) -> str:
    """Why/What: replaces every secret-shaped substring (module docstring) with
    ``[REDACTED]``; linear in ``len(text)``.
    Test: _scrub("OPENAI_API_KEY=sk-" + "a" * 30) == "OPENAI_API_KEY=[REDACTED]".
    """
    text = _PEM_RE.sub(REDACTED, text)
    text = _COOKIE_RE.sub(rf"\1\2{REDACTED}", text)
    text = _ASSIGNMENT_RE.sub(rf"\1\2\3{REDACTED}", text)
    text = _BEARER_RE.sub(rf"\1\2{REDACTED}", text)
    text = _URL_CREDENTIAL_RE.sub(rf"\1{REDACTED}\3", text)
    text = _B64_FIELD_RE.sub(rf"\1{REDACTED}", text)
    for pattern in _TOKEN_PATTERNS:
        text = pattern.sub(REDACTED, text)
    return text


def redact_text(text: str, *, max_bytes: int | None = MAX_STRING_BYTES) -> str:
    """Why: secrets reach logs inside free text (commands, tool output, replies).
    What: ``[REDACTED]`` for every secret-shaped substring, then truncation to
    ``max_bytes`` (``None``: no truncation). With a cap, only a window of
    ``max_bytes`` + ``_SCAN_MARGIN`` characters is scanned (the rest is cut
    anyway), so a 1 MB tool dump costs about what a 5 KB one does. The margin
    means a secret straddling the cut is matched whole, not left half-visible;
    if redactions shrink the head so far that the kept part would reach the
    window's edge, the window doubles and is rescanned (total work stays linear).
    The ``…[truncated N bytes]`` count is of the bytes dropped.
    Test: redact_text("OPENAI_API_KEY=sk-" + "a" * 30) == "OPENAI_API_KEY=[REDACTED]".
    """
    if max_bytes is None:
        return _scrub(text)
    # A char is at least one byte, so the window holds the first max_bytes bytes.
    window = max_bytes + _SCAN_MARGIN
    while len(text) > window:
        head = _scrub(text[:window])
        kept = head.encode("utf-8")[:max_bytes].decode("utf-8", errors="ignore")
        # The last chars of ``head`` may be an unmatched fragment of a key cut by
        # the window (e.g. ``sk-`` + 15 chars): they must never be kept.
        if len(head) - len(kept) >= _SCAN_MARGIN // 2:
            dropped = len(head.encode("utf-8")) - len(kept.encode("utf-8"))
            dropped += len(text[window:].encode("utf-8"))
            return f"{kept}…[truncated {dropped} bytes]"
        window *= 2
    return _truncate(_scrub(text), max_bytes)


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
