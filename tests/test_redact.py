"""Secret redaction (MAE-167, scan S-04): ``open_maestro.events.redact``.

Unit tests for the shared redactor, plus the ``--stream`` output that now runs
through it by default. File-level checks (nothing under ``runs/`` holds a key)
are in ``tests/test_run_records.py``.
"""

from __future__ import annotations

import io
import json

import pytest

from open_maestro.events.redact import (
    MAX_STRING_BYTES,
    REDACTED,
    is_secret_key,
    redact,
    redact_payload,
    redact_text,
)
from open_maestro.events.stream import StreamingHandler, ndjson_line

# Fake credentials, built so no scanner mistakes this file for a leak.
SK = "sk-" + "abc123XYZ" * 4
SK_ANT = "sk-ant-api03-" + "Q" * 40
GHP = "ghp_" + "a1B2" * 9
AKIA = "AKIA" + "ABCDEFGHIJKLMNOP"
SLACK = "xoxb-1234567890-abcdefghij"
HEX40 = "0123456789abcdef" * 2 + "01234567"
PEM = "-----BEGIN RSA PRIVATE KEY-----\nMIIEowIBAAKCAQEA7\n-----END RSA PRIVATE KEY-----"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (f"export OPENAI_API_KEY={SK} && make", f"export OPENAI_API_KEY={REDACTED} && make"),
        (f"key {SK_ANT} here", f"key {REDACTED} here"),
        (f"push with {GHP}", f"push with {REDACTED}"),
        (f"aws {AKIA} creds", f"aws {REDACTED} creds"),
        (f"slack {SLACK}", f"slack {REDACTED}"),
        (
            "curl -H 'Authorization: Bearer abc.def.ghi-123' x",
            f"curl -H 'Authorization: {REDACTED}' x",
        ),
        ("send Bearer eyJhbGciOiJIUzI1NiJ9 now", f"send Bearer {REDACTED} now"),
        (f"curl -H 'x-api-key: {SK_ANT}' x", f"curl -H 'x-api-key: {REDACTED}' x"),
        (f"GITHUB_TOKEN={HEX40}", f"GITHUB_TOKEN={REDACTED}"),
        ("DB_PASSWORD=hunter2!", f"DB_PASSWORD={REDACTED}"),
        ('{"password": "hunter2"}', f'{{"password": "{REDACTED}"}}'),
        ("?access_token=abc123&page=2", f"?access_token={REDACTED}&page=2"),
        ("Cookie: session=abc; theme=dark", f"Cookie: {REDACTED}"),
        (f"before\n{PEM}\nafter", f"before\n{REDACTED}\nafter"),
        ("-----BEGIN PRIVATE KEY-----\nMIIcut-off", REDACTED),
    ],
)
def test_secret_shapes_are_redacted(text: str, expected: str) -> None:
    assert redact_text(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "Fixed the bug in src/app.py; all 42 tests pass.",
        f"commit {HEX40} touched README.md",  # a bare hex run is a sha, not a secret
        "max_tokens: 4096, tokens_used=140",
        "Use a bearer token for auth.",
        "sk-short",
        "session 123e4567-e89b-12d3-a456-426614174000",
    ],
)
def test_ordinary_text_is_unchanged(text: str) -> None:
    assert redact_text(text) == text


@pytest.mark.parametrize(
    ("key", "secret"),
    [
        ("api_key", True),
        ("apiKey", True),
        ("x-api-key", True),
        ("OPENAI_API_KEY", True),
        ("Authorization", True),
        ("set-cookie", True),
        ("access_token", True),
        ("client_secret", True),
        ("password", True),
        ("private_key", True),
        ("tokens_used", False),
        ("input_tokens", False),
        ("session_id", False),
        ("tool_input", False),
    ],
)
def test_is_secret_key(key: str, secret: bool) -> None:
    assert is_secret_key(key) is secret


def test_redact_is_a_deep_copy_and_keeps_non_secrets() -> None:
    payload = {
        "tool_name": "Bash",
        "tool_input": {"command": f"OPENAI_API_KEY={SK} run", "headers": {"apiKey": "plain"}},
        "tokens_used": 140,
        "api_key": None,
        "items": ("ok", f"Bearer {'z' * 20}"),
    }
    original = json.dumps(payload)
    out = redact(payload)
    assert json.dumps(payload) == original  # input untouched
    assert out == {
        "tool_name": "Bash",
        "tool_input": {
            "command": f"OPENAI_API_KEY={REDACTED} run",
            "headers": {"apiKey": REDACTED},
        },
        "tokens_used": 140,
        "api_key": None,
        "items": ["ok", f"Bearer {REDACTED}"],
    }


def test_long_strings_are_truncated_with_a_byte_count() -> None:
    out = redact_text("é" * 3000)  # 6000 bytes
    kept, suffix = out.split("…")
    assert len(kept.encode("utf-8")) == MAX_STRING_BYTES
    assert suffix == f"[truncated {6000 - MAX_STRING_BYTES} bytes]"
    assert redact_text("a" * 5000, max_bytes=None) == "a" * 5000


def test_redaction_happens_before_truncation() -> None:
    text = "x" * (MAX_STRING_BYTES - 10) + f" {SK}"
    out = redact_text(text)
    assert "sk-" not in out and "abc123" not in out


@pytest.mark.parametrize(
    "value",
    [
        f"OPENAI_API_KEY={SK}; Authorization: Bearer {'t' * 12}; Cookie: a=1; {PEM}",
        "y" * 9000,
        {"token": "abc", "nested": [f"aws {AKIA}", "z" * 5000]},
    ],
)
def test_redact_is_idempotent(value: object) -> None:
    once = redact(value)
    assert redact(once) == once


def test_redact_payload_normalises_objects_before_redacting() -> None:
    class Opaque:
        def __str__(self) -> str:
            return f"Opaque(key={SK})"

    out = redact_payload({"obj": Opaque()})
    assert out == {"obj": f"Opaque(key={REDACTED})"}


# --- --stream output -----------------------------------------------------------


def test_ndjson_line_redacts_by_default() -> None:
    line = ndjson_line(
        "tool.call", {"tool_input": {"command": f"echo {SK}"}}, include_timestamp=False
    )
    assert SK not in line and REDACTED in line
    raw = ndjson_line("x", {"k": SK}, include_timestamp=False, redact=False)
    assert SK in raw


@pytest.mark.parametrize("fmt", ["json", "text"])
def test_streaming_handler_redacts_both_formats(fmt: str) -> None:
    out = io.StringIO()
    handler = StreamingHandler(stream=out, format=fmt, include_timestamp=False)
    handler(
        "tool.call", {"tool_name": "Bash", "tool_input": {"command": f"curl -H 'x-api-key: {SK}'"}}
    )
    assert SK not in out.getvalue() and REDACTED in out.getvalue()


def test_streaming_handler_opt_out_keeps_raw_payload() -> None:
    out = io.StringIO()
    StreamingHandler(stream=out, include_timestamp=False, redact=False)("x", {"k": SK})
    assert SK in out.getvalue()
