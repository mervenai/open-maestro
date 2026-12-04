"""The console never emits telemetry (MAE-271; design §7.10 "nothing leaves this
machine"). FastAPI >= 0.142 ships native OpenTelemetry: it instruments requests
whenever a global provider is configured, and exports over OTLP when
FASTAPI_OTEL_AUTO_CONFIGURE=true. ``create_app`` must switch all of it off."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("fastapi.telemetry")  # FastAPI < 0.142 has no native telemetry

import httpx  # noqa: E402
from fastapi.telemetry import _runtime  # noqa: E402
from opentelemetry import trace  # noqa: E402

from open_maestro.ui.app import create_app  # noqa: E402

PORT = 8765


class _RecordingTracerProvider(trace.TracerProvider):
    """Why: stands in for a tracer provider configured by the operator's environment.
    What: records every tracer request and hands out no-op tracers (not a
    ``NoOpTracerProvider``, which FastAPI would skip).
    Test: a request to an instrumented app appends to ``requested``."""

    def __init__(self) -> None:
        self.requested: list[str] = []

    def get_tracer(self, instrumenting_module_name: str, *args: Any, **kwargs: Any) -> Any:
        self.requested.append(instrumenting_module_name)
        return trace.NoOpTracer()


async def test_requests_are_not_traced_with_a_configured_global_provider(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = _RecordingTracerProvider()
    monkeypatch.setattr(trace, "get_tracer_provider", lambda: provider)
    app = create_app(tmp_path, token="t", port=PORT, static_dir=tmp_path / "static")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url=f"http://127.0.0.1:{PORT}") as c:
        assert (await c.get("/api/health")).status_code == 200
    assert provider.requested == []


async def test_startup_ignores_otlp_auto_configure_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FASTAPI_OTEL_AUTO_CONFIGURE", "true")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://192.0.2.1:4318")
    looked_up: list[str] = []
    monkeypatch.setattr(_runtime, "_export_endpoint", lambda signal: looked_up.append(signal))
    app = create_app(tmp_path, token="t", port=PORT, static_dir=tmp_path / "static")
    incoming = iter([{"type": "lifespan.startup"}, {"type": "lifespan.shutdown"}])
    sent: list[str] = []

    async def receive() -> dict[str, str]:
        return next(incoming)

    async def send(message: dict[str, Any]) -> None:
        sent.append(message["type"])

    await app({"type": "lifespan", "asgi": {"version": "3.0"}, "state": {}}, receive, send)
    assert sent == ["lifespan.startup.complete", "lifespan.shutdown.complete"]
    assert looked_up == []
