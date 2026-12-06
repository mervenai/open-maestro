"""Property-style tests for ``ui/masking.py`` (e3 S6, MAE-298, DN-e3.10).

``hypothesis`` is not a dev dependency, so each property runs over a seeded,
reproducible sample: secrets drawn from the shapes credentials take (GitHub,
GitLab, OpenAI/Anthropic, Slack, base64-ish, short passwords, and tokens that
carry ``#``, ``?``, ``/``, ``+``, ``%``, ``=`` or ``:``), placed in every URL
form the Admin views meet (userinfo, query, fragment, scp-style, ``ssh://``,
``file://``, IPv6 hosts, upper-case schemes, padded), inside free text, as
MCP args/flags, env names and header values. The property is always the same:
the masked output never contains the secret.
"""

from __future__ import annotations

import random
import string

import pytest

from open_maestro.ui.masking import (
    mask_api_key_env,
    mask_mcp_server,
    mask_text,
    mask_url,
    url_text,
)

SEED = 298
SAMPLES = 60
_ALNUM = string.ascii_letters + string.digits
#: Characters that a raw (unencoded) token in userinfo can carry.
_ODD = "#?/+%=:;!$&'()*,~"


def _token(rng: random.Random, *, odd: bool = False) -> str:
    """What: one secret; a recognisable marker keeps it from colliding with a host."""
    prefix = rng.choice(["ghp_", "glpat-", "sk-ant-", "xoxb-", "pat", "", "AKIA", "tok_"])
    body = "".join(rng.choice(_ALNUM + "_-") for _ in range(rng.randint(6, 36)))
    # Issued tokens carry digits; a digit-free random *name* may pass the
    # name heuristic (scan V4-07, Info), so the generator always has one.
    secret = f"{prefix}Zq{rng.choice(string.digits)}{body}"
    if odd:
        at = rng.randint(1, len(secret) - 1)
        secret = secret[:at] + rng.choice(_ODD) + secret[at:]
    return secret


def _short_password(rng: random.Random) -> str:
    return "Zq" + "".join(rng.choice(string.ascii_lowercase + string.digits) for _ in range(6))


def _samples(odd: bool = False) -> list[str]:
    rng = random.Random(SEED + int(odd))
    out = [_token(rng, odd=odd) for _ in range(SAMPLES)]
    out += [_short_password(rng) for _ in range(SAMPLES // 6)]
    return out


#: Every URL form with ``{s}`` where the secret sits (userinfo, query, fragment).
URL_FORMS = [
    "https://{s}@git.example.com/org/repo.git",
    "https://oauth2:{s}@git.example.com/org/repo.git",
    "https://user:{s}@git.example.com:8443/org/repo.git?ref=main",
    "https://git.example.com/org/repo.git?private_token={s}",
    "https://git.example.com/org/repo.git?a=1&token={s}&b=2",
    "https://git.example.com/org/repo.git#{s}",
    "https://git.example.com/org/repo.git?x=1#access_token={s}",
    "http://{s}:x-oauth-basic@git.example.com/repo",
    "HTTPS://{s}@GIT.EXAMPLE.COM/repo",
    "ssh://{s}@git.example.com:22/org/repo.git",
    "ssh://git:{s}@git.example.com/org/repo.git",
    "git+ssh://{s}@git.example.com/org/repo.git",
    "file:///srv/repos/agents.git?key={s}",
    "file://{s}@localhost/srv/agents.git",
    "https://user:{s}@[::1]:8080/mcp",
    "http://{s}@[2001:db8::1]/mcp?k={s}",
    "https://[fe80::1%25en0]/mcp?token={s}",
    "  https://{s}@git.example.com/repo  ",
    "wss://mcp.example.com/sse?auth={s}",
]
SCP_FORMS = ["{s}@git.example.com:org/repo.git", "{s}@git.example.com:repo"]


@pytest.mark.parametrize("form", URL_FORMS + SCP_FORMS)
def test_mask_url_never_keeps_a_secret(form: str) -> None:
    for secret in _samples():
        url = form.format(s=secret)
        for keep_path in (True, False):
            masked = mask_url(url, keep_path=keep_path)
            assert secret not in masked, (url, masked)


@pytest.mark.parametrize("form", URL_FORMS + SCP_FORMS)
def test_mask_url_never_keeps_a_secret_with_unencoded_delimiters(form: str) -> None:
    """A token pasted raw may hold ``#``, ``?`` or ``/``, which ends the
    authority early: whatever the parser makes of it, no part of it is kept."""
    for secret in _samples(odd=True):
        url = form.format(s=secret)
        masked = mask_url(url)
        pieces = [p for p in _pieces(secret) if len(p) >= 4]
        assert not any(p in masked for p in pieces), (url, masked)


def _pieces(secret: str) -> list[str]:
    """What: the secret split at its delimiter characters (what a parser may keep)."""
    out, cur = [], ""
    for ch in secret:
        if ch in _ODD:
            out.append(cur)
            cur = ""
        else:
            cur += ch
    return [*out, cur]


@pytest.mark.parametrize("form", URL_FORMS + SCP_FORMS)
@pytest.mark.parametrize(
    "frame",
    [
        "fatal: unable to access '{u}/': Could not resolve host",
        'error: "{u}" returned 401',
        "Cloning into 'x'... ({u})",
        "remote={u}\nnext line",
        "[{u}]",
        "<{u}>",
        "url: {u}, retrying",
    ],
)
def test_free_text_never_keeps_a_secret(form: str, frame: str) -> None:
    for secret in _samples():
        text = frame.format(u=form.format(s=secret).strip())
        assert secret not in url_text(text), text
        assert secret not in mask_text(text), text


@pytest.mark.parametrize(
    "frame",
    ["fatal: '{u}' does not appear to be a git repository", "remote {u} (fetch)", "({u})"],
)
def test_scp_remote_in_text_with_any_user_shape(frame: str) -> None:
    """``user@host:path`` in free text: the user part may hold any URL-safe
    character a token has (``+``, ``/``, ``=``, ``%``, ``.``), never kept."""
    rng = random.Random(SEED)
    for _ in range(SAMPLES):
        body = "".join(rng.choice(_ALNUM + "+/=%._~-") for _ in range(rng.randint(8, 30)))
        secret = f"Zq{body}"
        text = frame.format(u=f"{secret}@git.example.com:org/repo.git")
        masked = url_text(text)
        assert secret not in masked and "git.example.com:org/repo.git" in masked, (text, masked)


@pytest.mark.parametrize(
    "line",
    [
        "OPENAI_API_KEY={s}",
        "export ANTHROPIC_API_KEY='{s}'",
        "Authorization: Bearer {s}",
        "authorization: token {s}",
        "X-Api-Key: {s}",
        "password={s}",
        '"token": "{s}"',
    ],
)
def test_mask_text_never_keeps_an_assigned_secret(line: str) -> None:
    for secret in _samples():
        text = line.format(s=secret)
        assert secret not in mask_text(text), text


def test_mcp_projection_never_keeps_an_arg_env_or_header_value() -> None:
    for secret in _samples() + _samples(odd=True):
        # Keys are names (shown when env/header-name shaped and not secret-shaped);
        # a key holding a pasted token is planted only at token length (20+).
        key = secret if len(secret) >= 20 else "PLAIN"
        server = {
            "type": "http",
            "command": f"/usr/local/bin/srv --token {secret} --port=8080",
            "args": ["--api-key", secret, f"--auth={secret}", "-k", secret, secret, "--verbose"],
            "env": {"TRACKER_TOKEN": secret, key: "x", "OK_NAME": "y"},
            "headers": {"Authorization": f"Bearer {secret}", key: "v", "X-Trace": secret},
            "url": f"https://{secret}@mcp.example.com/mcp/{secret}/sse?token={secret}",
        }
        view = mask_mcp_server("srv", server)  # the name is the operator's label
        rendered = repr(view)
        pieces = [p for p in _pieces(secret) if len(p) >= 4] or [secret]
        assert not any(p in rendered for p in pieces), rendered
        assert view["args_count"] == 7
        assert "--api-key" in view["flags"] and "--auth" in view["flags"]
        assert "OK_NAME" in view["env_keys"] and "Authorization" in view["header_names"]


def test_mcp_projection_of_a_non_mapping_server_keeps_nothing() -> None:
    for secret in _samples():
        for server in (secret, [secret], 7, None, {secret}):
            view = mask_mcp_server("srv", server)
            assert view == {"name": "srv", "invalid": True}


def test_api_key_env_never_echoes_a_pasted_key() -> None:
    for secret in _samples() + _samples(odd=True):
        view = mask_api_key_env(secret, environ={secret: "set"})
        assert view is not None
        if secret.isidentifier() and len(secret) < 20:
            continue  # documented rule: a short env-name-shaped word is shown as a name
        assert secret not in repr(view), view


@pytest.mark.parametrize(
    ("value", "masked"),
    [
        ("https://ghp_Zq1ab#cdef@git.example.com/x.git", "[REDACTED]"),
        ("https://Zq1ab?cdef@git.example.com/x.git", "[REDACTED]"),
        ("https://tok_/Zq1abcdef@git.example.com/x.git", "[REDACTED]"),
        ("https://registry.example.com/@scope/pkg", "[REDACTED]"),  # over-masked, by design
        # Indistinguishable from ``https://tok?en@host``: over-masked too.
        ("https://git.example.com/x.git?email=a@b.example", "[REDACTED]"),
    ],
)
def test_scan_v4_03_raw_delimiters_in_userinfo(value: str, masked: str) -> None:
    """Scan V4-03: the parser's host was a piece of the token; now nothing is
    kept whenever an ``@`` sits outside the parsed authority (default-deny)."""
    assert mask_url(value) == masked


def test_scan_v4_03_scp_user_with_url_safe_characters() -> None:
    text = "fatal: 'Zq1a+b/c=d@git.example.com:org/r.git' does not appear to be a git repository"
    assert url_text(text) == (
        "fatal: 'git.example.com:org/r.git' does not appear to be a git repository"
    )
