"""Console hardening from the e1 security scan (docs/security/scan-report-e1-2026-12-01.md):
security headers (CS-04), a request-body cap (CS-05) and ``since`` validation (CS-06)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import pytest

pytest.importorskip("fastapi")

import httpx  # noqa: E402

from open_maestro.ui.app import create_app  # noqa: E402
from open_maestro.ui.auth import MAX_BODY_BYTES  # noqa: E402
from open_maestro.ui.sse import parse_since  # noqa: E402

TOKEN = "test-token-abc"
PORT = 8765
BASE = f"http://127.0.0.1:{PORT}"


@pytest.fixture
async def client(tmp_path: Path) -> AsyncIterator[httpx.AsyncClient]:
    """Why/What: an authenticated in-process client (no console: run routes answer 503)."""
    (tmp_path / "proj").mkdir()
    app = create_app(tmp_path / "proj", token=TOKEN, port=PORT, static_dir=tmp_path / "static")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url=BASE) as c:
        assert (await c.post("/api/auth", json={"token": TOKEN})).status_code == 204
        yield c


@pytest.mark.parametrize(
    ("method", "path", "headers"),
    [
        ("GET", "/", {}),
        ("GET", "/api/health", {}),
        ("GET", "/api/project", {}),
        ("GET", "/api/health", {"Host": "evil.example"}),  # guard refusals too
    ],
)
async def test_every_response_forbids_framing_and_sniffing(
    client: httpx.AsyncClient, method: str, path: str, headers: dict[str, str]
) -> None:
    resp = await client.request(method, path, headers=headers)
    assert resp.headers["x-frame-options"] == "DENY"
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert resp.headers["referrer-policy"] == "no-referrer"
    csp = resp.headers["content-security-policy"]
    assert "frame-ancestors 'none'" in csp
    assert "default-src 'self'" in csp
    assert "object-src 'none'" in csp


async def test_oversized_body_is_413_before_the_route(client: httpx.AsyncClient) -> None:
    resp = await client.post("/api/runs", json={"text": "x" * (MAX_BODY_BYTES + 1)})
    assert resp.status_code == 413
    assert resp.json()["error"] == "payload_too_large"


async def test_body_at_the_cap_reaches_the_route(client: httpx.AsyncClient) -> None:
    resp = await client.post("/api/runs", json={"text": "x" * 1000})
    assert resp.status_code == 503  # no console: the route ran, the cap did not refuse


async def test_chunked_body_without_length_is_413(client: httpx.AsyncClient) -> None:
    async def chunks() -> AsyncIterator[bytes]:
        yield b'{"text": "x"}'

    resp = await client.post("/api/runs", content=chunks())
    assert resp.status_code == 413


@pytest.mark.parametrize("length", ["abc", pytest.param("9" * 5000, id="5000-digits"), "-1"])
async def test_malformed_content_length_is_413(client: httpx.AsyncClient, length: str) -> None:
    resp = await client.post(
        "/api/milestones/e/m/blockers", content=b"{}", headers={"Content-Length": length}
    )
    assert resp.status_code == 413


@pytest.mark.parametrize("since", ["x", "-1", "1.5", pytest.param("9" * 5000, id="5000-digits")])
async def test_invalid_since_is_422(client: httpx.AsyncClient, since: str) -> None:
    resp = await client.get("/api/events", params={"since": since})
    assert resp.status_code == 422
    assert resp.json()["error"] == "invalid_since"


def test_parse_since_ignores_absurdly_long_numbers() -> None:
    """Why: int() of > 4300 digits raises ValueError (a 500 from a header)."""
    assert parse_since(None, "9" * 5000) is None
    assert parse_since("4", "9" * 5000) == 4
