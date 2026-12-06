"""Default-deny masking for the Admin views (e3 S0, MAE-288, DN-e3.10).

The Admin routes (S2 models, S3 sources and MCP) show configuration that may
hold credentials: a source URL with a token in its userinfo or query, an MCP
server's ``env``/``args``/``url``/``headers``, an ``api_key_env`` into which an
operator pasted the key itself. REST responses are not redacted on the way out
(only SSE is), so every Admin field passes through this module, which keeps
only what it knows to be safe:

- **URLs** are reduced to ``scheme://host[:port]/path``: userinfo, query and
  fragment are dropped, whatever their shape (``https://glpat-x@host/x.git``,
  ``?private_token=…``). A value that does not parse as a URL reads
  ``[REDACTED]``; an ``scp``-style git remote keeps ``host:path``; a plain
  filesystem path is kept.
- **Free text** (a sync error, a config error) goes through
  :func:`open_maestro.events.redact.redact_text` and has every URL substring
  masked as above (:func:`mask_text`).
- **``api_key_env``** becomes ``{name, set}``; the name is shown only when it
  looks like an environment variable name and not like a secret.
- **MCP servers** are projected through an allowlist (:func:`mask_mcp_server`):
  no env value, no argument value, no header value is ever copied; ``command``
  is the executable's basename plus flag names (the ``args`` rule), and ``url``
  is ``scheme://host[:port]`` with any path shown as ``/…``.

Wording everywhere is :data:`REDACTED` (``[REDACTED]``).
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from typing import Any, TypedDict
from urllib.parse import urlsplit

from open_maestro.events.redact import REDACTED, redact_text

NOT_AN_ENV_NAME = "<not an environment variable name>"
INVALID_NAME = "<invalid name>"

_ENV_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_HEADER_NAME_RE = re.compile(r"^[A-Za-z0-9!#$%&'*+.^_`|~-]{1,64}$")
_FLAG_RE = re.compile(r"^(?:--[A-Za-z][A-Za-z0-9_-]{0,63}|-[A-Za-z])$")
# ``user@host:path`` (git's scp-like remote syntax): only ``host:path`` is kept.
_SCP_RE = re.compile(r"^[^\s@/:]+@([A-Za-z0-9.-]+):([^\s:]*)$")
# A URL inside free text: scheme at a word start, up to whitespace or a quote.
_URL_IN_TEXT_RE = re.compile(r"(?i)(?<![a-z0-9+.-])[a-z][a-z0-9+.-]*://[^\s'\"<>`]+")
# The same remote inside free text (critique #9), matched after URLs are masked.
# The user part is anything up to a delimiter (a token may hold ``+/=%~``, scan
# V4-03), bounded to 256 chars, and the match starts only at the text's start or
# after whitespace, a quote or a bracket: never after ``=``, ``,`` or ``:``
# inside a run, so a long run without ``@`` is scanned once, not from every
# delimiter in it (scan V4-14). A leading ``key=`` (``email=``) is kept.
_SCP_IN_TEXT_RE = re.compile(
    r"(?<![^\s'\"<>`(\[{])([A-Za-z_][\w.-]{0,63}=)?"
    r"[^\s'\"<>`()\[\]{}@]{1,256}@([A-Za-z0-9.-]{1,253}):([^\s'\"<>`:()\[\]{}]{1,4096})"
)
# An authority that is only a host (lower case, as a hostname is written):
# a ``@`` after it is in the path, query or fragment, not in userinfo (V4-15).
_HOST_ONLY_RE = re.compile(
    r"(?:(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,62}|localhost"
    r"|\d{1,3}(?:\.\d{1,3}){3}|\[[0-9a-f:.]+\])(?::\d{1,5})?"
)
#: Free text is cut to this many chars before any regex runs (scan V4-14).
MAX_TEXT_CHARS = 8192
TRUNCATED = "…[truncated]"
_PLAIN_PATH_RE = re.compile(r"^(?:/|\./|\.\./|~/)[^\s@?#]*$")
# An executable's basename: one token, no shell syntax.
_EXECUTABLE_RE = re.compile(r"^[\w@.+:-]{1,128}$")
#: What an MCP server URL shows in place of its path (LOW-12: webhook-style tokens).
PATH_HIDDEN = "/…"


class ApiKeyEnvView(TypedDict):
    """``api_key_env`` as an Admin row shows it: a name, never a value."""

    name: str
    set: bool


class McpServerView(TypedDict, total=False):
    """One MCP server through the allowlist (DN-e3.10); ``invalid`` replaces
    every other field when the server is not a mapping."""

    name: str
    invalid: bool
    type: str | None
    command: str | None
    args_count: int
    flags: list[str]
    values_hidden: int
    env_keys: list[str]
    header_names: list[str]
    url: str | None


def _secret_shaped(value: str) -> bool:
    """Why: an operator may paste the key itself where a name belongs.
    What: True when the redactor would change ``value`` or it reads like a
    random token (20+ chars mixing lower case and digits; env names are not).
    Test: True for "sk-" + 30 chars and "a1b2c3d4e5f6g7h8i9j0"; False for "OPENAI_API_KEY".
    """
    if redact_text(value) != value:
        return True
    return len(value) >= 20 and any(c.islower() for c in value) and any(c.isdigit() for c in value)


def _mask_path(path: str) -> str:
    """Why: tokens also live in URL paths (webhook URLs, ``/mcp/<key>/sse``).
    What: each ``/`` segment loses its ``;params``; a segment that is
    secret-shaped, 16+ chars mixing letters and digits, or 20+ chars mixing
    upper and lower case (a webhook secret) reads ``[REDACTED]``.
    Test: "/mcp/sk-ak-…/sse" -> "/mcp/[REDACTED]/sse"; "/org/repo.git" unchanged.
    """
    out = []
    for raw in path.split("/"):
        seg = raw.split(";", 1)[0]
        digits_letters = any(c.isdigit() for c in seg) and any(c.isalpha() for c in seg)
        mixed_case = any(c.isupper() for c in seg) and any(c.islower() for c in seg)
        tokenish = (len(seg) >= 16 and digits_letters) or (len(seg) >= 20 and mixed_case)
        out.append(REDACTED if tokenish or _secret_shaped(seg) else seg)
    return "/".join(out)


def mask_url(value: str, *, keep_path: bool = True) -> str:
    """Why: a URL's userinfo and query are where tokens live (DN-e3.10).
    What: ``scheme://host[:port]/path`` for a URL (``scheme:///path`` when it
    has no host, e.g. ``file:``), ``host:path`` for an scp-like remote, a plain
    filesystem path unchanged, ``[REDACTED]`` for anything else. Token-like
    path segments are redacted too (:func:`_mask_path`); with ``keep_path``
    False a URL's non-empty path reads :data:`PATH_HIDDEN`.
    Test: tests/test_ui_masking.py (token-only userinfo, ``user:pass@``, query).
    """
    text = value.strip()
    if "://" not in text:
        if scp := _SCP_RE.match(text):
            return f"{scp.group(1)}:{scp.group(2)}"
        return text if _PLAIN_PATH_RE.match(text) else REDACTED
    try:
        parts = urlsplit(text)
        host = parts.hostname
        port = parts.port
    except ValueError:
        return REDACTED
    if "@" in text.split("://", 1)[1] and not (
        "@" in parts.netloc or _HOST_ONLY_RE.fullmatch(parts.netloc)
    ):
        # A raw ``#``, ``?`` or ``/`` in the userinfo ended the authority early,
        # so the parsed host is part of the token (scan V4-03): keep nothing.
        # When the authority reads as a plain host the ``@`` is in the path,
        # query or fragment (``/@scope/pkg``, ``?email=a@b``) and the URL is
        # kept as any other (V4-15).
        return REDACTED
    scheme = parts.scheme.lower()
    if not scheme or not re.fullmatch(r"[a-z][a-z0-9+.-]*", scheme):
        return REDACTED
    path = _mask_path(parts.path) if keep_path or parts.path in {"", "/"} else PATH_HIDDEN
    if host is None:
        return f"{scheme}://{path}" if not parts.netloc and parts.path else REDACTED
    if ":" in host:
        host = f"[{host}]"
    netloc = host if port is None else f"{host}:{port}"
    return f"{scheme}://{netloc}{path}"


def _cap(text: str) -> str:
    """Why: a remote or a project file controls this text's length, and masking
    runs on every request (scan V4-14). What: ``text`` up to
    :data:`MAX_TEXT_CHARS`; past that, cut back to the last whitespace (so no
    half of a URL or token is left to parse) plus :data:`TRUNCATED`.
    Test: _cap("a " * 9000) ends with TRUNCATED and is at most 8192 + 12 chars.
    """
    if len(text) <= MAX_TEXT_CHARS:
        return text
    head = text[:MAX_TEXT_CHARS]
    if not text[MAX_TEXT_CHARS].isspace():
        head = head[: max(head.rfind(ch) for ch in " \t\r\n") + 1]
    return head + TRUNCATED


def _scp_view(match: re.Match[str]) -> str:
    """What: ``[key=]host:path`` for one scp-like match (a secret-shaped key is dropped)."""
    key = match.group(1) or ""
    key = "" if _secret_shaped(key[:-1]) else key
    return f"{key}{match.group(2)}:{_mask_path(match.group(3))}"


def url_text(text: str) -> str:
    """Why: git and HTTP errors embed the full URL, token included (DN-e3.10).
    What: ``text`` (cut by :func:`_cap` first) with every URL substring
    replaced by :func:`mask_url`, and every scp-like ``user@host:path`` by
    ``host:path`` (path segments masked; a leading ``key=`` kept).
    Test: "fatal: unable to access 'https://TOKEN@h/x.git/'" keeps "https://h/x.git/".
    """
    text = _URL_IN_TEXT_RE.sub(lambda m: mask_url(m.group(0)), _cap(text))
    return _SCP_IN_TEXT_RE.sub(_scp_view, text)


def mask_text(text: str) -> str:
    """Why: one rule for every free-text Admin field (sync message, config error).
    What: :func:`url_text` then :func:`redact_text` (secret shapes, 4 KB cap).
    Test: a git error with a token URL and an ``sk-`` key loses both.
    """
    return redact_text(url_text(text))


def mask_api_key_env(
    value: str | None, environ: Mapping[str, str] | None = None
) -> ApiKeyEnvView | None:
    """Why: ``api_key_env`` should name a variable, but a pasted key is a common mistake.
    What: None for None; else ``{name, set}``: ``name`` is the value when it is
    an environment-variable name and not secret-shaped, else
    ``<not an environment variable name>`` (and ``set`` is False); ``set`` says
    whether that variable is non-empty in ``environ`` (default ``os.environ``).
    Test: "OPENAI_API_KEY" -> {name: "OPENAI_API_KEY", set: ...}; "sk-…" -> placeholder.
    """
    if value is None:
        return None
    env = os.environ if environ is None else environ
    if not _ENV_NAME_RE.match(value) or _secret_shaped(value):
        return {"name": NOT_AN_ENV_NAME, "set": False}
    return {"name": value, "set": bool(env.get(value))}


def _names(mapping: object, pattern: re.Pattern[str], placeholder: str) -> list[str]:
    """What: the sorted keys of ``mapping`` (names only), each shown when it
    fits ``pattern`` and is not secret-shaped, else ``placeholder``; [] for a non-mapping."""
    if not isinstance(mapping, Mapping):
        return []

    def shown(key: object) -> str:
        ok = isinstance(key, str) and pattern.match(key) and not _secret_shaped(key)
        return key if ok and isinstance(key, str) else placeholder

    return sorted(shown(key) for key in mapping)


def _flags(args: list[Any]) -> tuple[list[str], int]:
    """What: the distinct flag names among ``args`` (``--auth=x`` -> ``--auth``),
    sorted, and how many arguments are values (everything else, hidden)."""
    flags: set[str] = set()
    values = 0
    for arg in args:
        name = arg.split("=", 1)[0] if isinstance(arg, str) else ""
        if _FLAG_RE.match(name) and not _secret_shaped(name):
            flags.add(name)
            if "=" in arg:
                values += 1
        else:
            values += 1
    return sorted(flags), values


def _mask_command(command: str) -> str:
    """Why: a ``command`` may hold a whole shell line (``x --token abc``), and
    ``redact_text`` does not catch every value shape (critique #8).
    What: the first token's basename (``[REDACTED]`` unless it is one plain
    token and not secret-shaped) followed by the flag names among the rest,
    as for ``args``; every value is dropped.
    Test: "/home/u/bin/x --token abc" -> "x --token".
    """
    tokens = command.split()
    if not tokens:
        return REDACTED
    exe = re.split(r"[\\/]", tokens[0])[-1]
    shown = exe if _EXECUTABLE_RE.match(exe) and not _secret_shaped(exe) else REDACTED
    return " ".join([shown, *_flags(tokens[1:])[0]])


def mask_mcp_server(name: str, server: object) -> McpServerView:
    """Why: ``mcp.json`` servers carry secrets in ``env``, ``args``, ``url`` and
    ``headers`` (DN-e3.8, DN-e3.10).
    What: the allowlisted projection ``{name, type, command, args_count, flags,
    values_hidden, env_keys, header_names, url}``: flag names only, env and
    header names only, ``url`` through :func:`mask_url` without its path,
    ``command`` through :func:`_mask_command`; a non-mapping server reads
    ``{name, invalid: true}``.
    Test: tests/test_ui_masking.py (stdio with env and ``--api-key``, http with headers).
    """
    if not isinstance(server, Mapping):
        return {"name": mask_text(name), "invalid": True}
    raw_args = server.get("args")
    args = list(raw_args) if isinstance(raw_args, list) else []
    flags, hidden = _flags(args)
    command = server.get("command")
    url = server.get("url")
    kind = server.get("type")
    return {
        "name": mask_text(name),
        "type": kind if isinstance(kind, str) and _HEADER_NAME_RE.match(kind) else None,
        "command": _mask_command(command) if isinstance(command, str) else None,
        "args_count": len(args),
        "flags": flags,
        "values_hidden": hidden,
        "env_keys": _names(server.get("env"), _ENV_NAME_RE, NOT_AN_ENV_NAME),
        "header_names": _names(server.get("headers"), _HEADER_NAME_RE, INVALID_NAME),
        "url": mask_url(url, keep_path=False) if isinstance(url, str) else None,
    }


def mask_mcp_config(config: Mapping[str, Any] | None) -> list[McpServerView]:
    """Why: the Admin MCP tab lists every server of the resolved config file.
    What: :func:`mask_mcp_server` for each entry of ``config["mcpServers"]``
    (or a flat mapping), sorted by name; [] for None or a non-mapping.
    Test: a config with a stdio, an http and a non-dict server -> three views.
    """
    if not isinstance(config, Mapping):
        return []
    servers = config.get("mcpServers", config)
    if not isinstance(servers, Mapping):
        return []
    return [mask_mcp_server(str(name), servers[name]) for name in sorted(servers, key=str)]


__all__ = [
    "INVALID_NAME",
    "MAX_TEXT_CHARS",
    "NOT_AN_ENV_NAME",
    "PATH_HIDDEN",
    "REDACTED",
    "TRUNCATED",
    "ApiKeyEnvView",
    "McpServerView",
    "mask_api_key_env",
    "mask_mcp_config",
    "mask_mcp_server",
    "mask_text",
    "mask_url",
    "url_text",
]
