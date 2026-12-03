"""Secret redaction (MAE-167, scan S-04): ``open_maestro.events.redact``.

Unit tests for the shared redactor, plus the ``--stream`` output that now runs
through it by default. File-level checks (nothing under ``runs/`` holds a key)
are in ``tests/test_run_records.py``.
"""

from __future__ import annotations

import base64
import io
import json
import random
import time
from pathlib import Path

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
# Fake keys built at run time, so no literal key shape sits in the source
# (GitHub push protection rejects even an obviously fake one).
AWS_SECRET = "wJalrXUtnFEMI/K7MDENG/" + "bPxRfiCYEXAMPLEKEY"
STRIPE_RK = "rk_" + "live_" + "51H8abcdefghijklmnopqrstu"
STRIPE_PK = "pk_" + "test_" + "abcdefghijklmnop1234"
STRIPE_SK = "sk_" + "live_" + "ABCDEFGHIJKLMNOP99"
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
        # PR #101 critique M2: AWS secret keys, Stripe keys, URL passwords, tokens.
        (f"AWS_SECRET_ACCESS_KEY={AWS_SECRET}", f"AWS_SECRET_ACCESS_KEY={REDACTED}"),
        (f"aws_secret_access_key = {AWS_SECRET}", f"aws_secret_access_key = {REDACTED}"),
        (f"key {AWS_SECRET} end", f"key {REDACTED} end"),
        (f"STRIPE_KEY={STRIPE_RK}", f"STRIPE_KEY={REDACTED}"),
        (
            f"{STRIPE_PK} and {STRIPE_SK}",
            f"{REDACTED} and {REDACTED}",
        ),
        (
            "DATABASE_URL=postgres://app:p4ssw0rd@db:5432/x",
            f"DATABASE_URL=postgres://app:{REDACTED}@db:5432/x",
        ),
        (
            "git remote https://bot:s3cr3t@example.com/r.git",
            f"git remote https://bot:{REDACTED}@example.com/r.git",
        ),
        ("Authorization: Bearer abc.def.ghi1", f"Authorization: {REDACTED}"),
        ("send Bearer 0123456789abcdefABCDEF now", f"send Bearer {REDACTED} now"),
        ("token ghp_" + "a1" * 18, f"token {REDACTED}"),
        ("pat github_pat_" + "A1_" * 10, f"pat {REDACTED}"),
        # v4.2.0 scan V2-02: kubeconfig client keys, docker registry auth.
        ("    client-key-data: LS0tLS1CRUdJTiBSU0E=", f"    client-key-data: {REDACTED}"),
        ('{"client-key-data": "LS0tLS1C"}', f'{{"client-key-data": "{REDACTED}"}}'),
        (
            '{"auths": {"r.io": {"auth": "dXNlcjpwYXNz"}}}',
            f'{{"auths": {{"r.io": {{"auth": "{REDACTED}"}}}}}}',
        ),
        ('"auth":"dXNlcjpwYXNz"', f'"auth":"{REDACTED}"'),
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
        "empty tree 4b825dc642cb6eb9a060e54bf8d69288fbee4904 here",  # 40 lower hex
        "see https://example.com/a:b@c and mailto:me@example.com",  # no user:pass@
        "pk_live is a prefix, sk_test_short too",
        "client-certificate-data: LS0tLS1CRUdJTiBDRVJU",  # a certificate, not a key
        '{"authors": "dXNlcjpwYXNz", "oauth": "dXNlcjpwYXNz"}',
        '{"auth": "basic", "client-key-data": "none"}',  # under 8 base64 chars: a word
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


# --- Linear time (MAE-167 QA): no input makes the redactor backtrack ----------

# Target 0.5 s per call on a dev machine; asserted at 2 s so a slow CI runner
# cannot flake. Before the fix the first case did not finish in 20 s.
TIME_BUDGET_S = 2.0
PATHOLOGICAL = {
    "dotted-name-run": "a." * 500_000 + "=",
    "dashed-words": "word-" * 200_000,
    "base64url-1mb": base64.urlsafe_b64encode(random.Random(167).randbytes(786_432)).decode(),
    "key-value-pairs-1mb": "KEY=value;" * 100_000,
    "client-key-data-no-colon": "client-key-data" + " " * 1_000_000,
    "auth-fields-1mb": '"auth": "' * 111_112,
}


@pytest.mark.parametrize("max_bytes", [MAX_STRING_BYTES, None], ids=["capped", "uncapped"])
@pytest.mark.parametrize("name", sorted(PATHOLOGICAL))
def test_pathological_inputs_fast(name: str, max_bytes: int | None) -> None:
    """Why: a tool dump of name characters joined by ``.``/``-`` made the
    assignment pattern backtrack quadratically (1 MB: minutes), stalling the turn.
    What: each 1 MB input redacts within the budget, capped (stream output) and
    uncapped (run records redact the full text). Test: this test."""
    text = PATHOLOGICAL[name]
    start = time.perf_counter()
    redact_text(text, max_bytes=max_bytes)
    elapsed = time.perf_counter() - start
    assert elapsed < TIME_BUDGET_S, f"{name} ({max_bytes=}) took {elapsed:.2f} s"


def test_long_names_and_secrets_at_the_cut_are_still_redacted() -> None:
    """Why: the linear patterns must not trade detection for speed.
    What: a 200-char name before ``_TOKEN=`` is still an assignment; a key that
    starts just before the 4 KB cut is redacted, not left half-visible."""
    name = "A" * 200 + "_TOKEN"
    assert redact_text(f"{name}=hunter2x") == f"{name}={REDACTED}"
    tail = "x" * (MAX_STRING_BYTES - 3) + f" {SK} " + "y" * 10_000
    out = redact_text(tail)
    assert "sk-" not in out and "abc123" not in out
    assert out.endswith(
        f"[truncated {len(tail) + len(REDACTED) - len(SK) - MAX_STRING_BYTES} bytes]"
    )


def test_redactions_that_shrink_the_head_never_keep_a_cut_key() -> None:
    """Why: redacting many long keys shrinks the scanned window below 4 KB, so the
    kept text could reach the window's edge, where a key cut by the window is too
    short to match (``sk-`` + 14 chars) and would be written out.
    What: the kept text equals a full scan's and holds no key fragment.
    Test: 63-char stride puts a 17-char ``sk-`` fragment exactly at the 5 KB edge."""
    text = ("sk-" + "Q" * 59 + " ") * 2_000
    out = redact_text(text)
    assert "sk-" not in out and "QQ" not in out
    full = redact_text(text, max_bytes=None)
    assert out.split("…[truncated")[0] == full.encode()[:MAX_STRING_BYTES].decode()


# MAE-209 (D-10): ``Bearer``/``Basic`` must be followed by a credential-shaped
# token, not an ordinary word ("Visual Basic Engineer" was logged as
# "Visual Basic [REDACTED]").
_AGENTS_DIR = Path(__file__).resolve().parent.parent / "agents"


def _agent_display_names() -> list[str]:
    """Why: every bundled agent's display name reaches logs and step headings.
    What: the ``name:`` front-matter value of each ``agents/*.md``.
    Test: includes "Visual Basic Engineer"."""
    names = []
    for path in sorted(_AGENTS_DIR.glob("*.md")):
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.startswith("name:"):
                names.append(line.split(":", 1)[1].strip().strip("\"'"))
                break
    return names


def test_agent_display_names_are_never_redacted() -> None:
    names = _agent_display_names()
    assert "Visual Basic Engineer" in names
    for name in names:
        for text in (name, f"## {name} (engineer)", f"step 2: {name} started"):
            assert redact_text(text) == text


@pytest.mark.parametrize(
    "text",
    [
        "Visual Basic Engineer",
        "## Visual Basic Engineer (engineer)",
        "Basic Information about the project",
        "Bearer Authentication is described in RFC 6750.",
        "Visual Basic Applications",
    ],
)
def test_basic_and_bearer_before_ordinary_words_are_unchanged(text: str) -> None:
    assert redact_text(text) == text


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "Authorization: Basic dXNlcjpwYXNzd29yZA==",
            f"Authorization: {REDACTED}",
        ),
        ("send Basic dXNlcjpwYXNzd29yZA== now", f"send Basic {REDACTED} now"),
        ("Bearer abcdefgh123", f"Bearer {REDACTED}"),
        ("Bearer abcdefghijklmnopqrstuvwxyz", f"Bearer {REDACTED}"),  # long, letters only
    ],
)
def test_basic_and_bearer_credentials_are_redacted(text: str, expected: str) -> None:
    assert redact_text(text) == expected
