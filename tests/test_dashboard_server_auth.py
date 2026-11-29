"""Auth on the standalone dashboard receiver's POST endpoint (impl-005 scan, 2026-11-30)."""

from __future__ import annotations

import hmac
import json
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path

import pytest

from open_maestro.dashboard_server import server as server_mod
from open_maestro.dashboard_server.server import (
    DEFAULT_PUBLISH_PATH,
    serve_remote_dashboard,
    stop_remote_dashboard_server,
)

KEY = "k" * 64


def _post(base: str, auth: str | None) -> int:
    body = json.dumps({"project_token": "tok123", "dashboard": {"project_name": "x"}}).encode()
    req = urllib.request.Request(base + DEFAULT_PUBLISH_PATH, data=body, method="POST")
    req.add_header("Content-Type", "application/json")
    if auth is not None:
        req.add_header("Authorization", auth)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status
    except urllib.error.HTTPError as exc:
        return exc.code


@pytest.fixture
def receiver(tmp_path: Path) -> Iterator[str]:
    server = serve_remote_dashboard(
        data_dir=tmp_path / "dash", host="127.0.0.1", port=0, api_key=KEY, blocking=False
    )
    host, port = server.server_address[:2]
    try:
        yield f"http://{host}:{port}"
    finally:
        stop_remote_dashboard_server(server)


@pytest.mark.parametrize(
    ("auth", "status"),
    [
        (f"Bearer {KEY}", 201),
        (KEY, 201),  # bare key, kept for existing publishers
        ("Bearer wrong", 401),
        (f"Bearer {KEY[:-1]}", 401),
        (None, 401),
        ("Bearer clé-non-ascii", 401),  # must be a clean 401, not a TypeError
    ],
)
def test_post_requires_the_configured_key(receiver: str, auth: str | None, status: int):
    assert _post(receiver, auth) == status


def test_key_comparison_is_constant_time(receiver: str, monkeypatch: pytest.MonkeyPatch):
    calls: list[tuple[bytes, bytes]] = []
    real = hmac.compare_digest

    def spy(a, b):
        calls.append((a, b))
        return real(a, b)

    monkeypatch.setattr(server_mod.hmac, "compare_digest", spy)

    assert _post(receiver, f"Bearer {KEY}") == 201
    assert calls, "API key must be compared with hmac.compare_digest"
