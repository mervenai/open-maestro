"""Header trust note driven by the console's runtime (MAE-207, D-8).

``GET /api/project`` carries ``data_handling: {runtime_kind, providers}`` so the
banner says "Nothing leaves this machine" only on a local runtime, and names
the provider(s) a turn may call on a paid one.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from ui_console_support import console_client, console_context, init_project

from open_maestro.ui import data_handling as dh
from open_maestro.ui.data_handling import data_handling

LOCAL = {"runtime_kind": "local", "providers": []}


@pytest.fixture(autouse=True)
def _no_cloud_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("OPENAI_API_KEY", "OPENAI_BASE_URL", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(name, raising=False)


@pytest.mark.parametrize(
    ("runtime", "provider"),
    [
        ("claude-cli", "Anthropic"),
        ("claude-sdk", "Anthropic"),
        ("kimi-cli", "Moonshot AI"),
        ("kimi-acp", "Moonshot AI"),
    ],
)
def test_cloud_runtimes_are_paid_and_name_their_provider(runtime: str, provider: str) -> None:
    assert data_handling(runtime, None, demo=False) == {
        "runtime_kind": "paid",
        "providers": [provider],
    }


def test_scripted_and_demo_are_local() -> None:
    assert data_handling("scripted", None, demo=False) == LOCAL
    assert data_handling("claude-cli", None, demo=True) == LOCAL


def test_openai_sdk_on_localhost_or_ollama_is_local(monkeypatch: pytest.MonkeyPatch) -> None:
    assert data_handling("openai-sdk", None, demo=False) == LOCAL  # falls back to Ollama
    monkeypatch.setenv("OPENAI_BASE_URL", "http://127.0.0.1:8000/v1")
    monkeypatch.setenv("OPENAI_API_KEY", "local-dummy")
    assert data_handling("openai-sdk", None, demo=False) == LOCAL


def test_openai_sdk_remote_is_paid(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "x")
    assert data_handling("openai-sdk", None, demo=False)["providers"] == ["OpenAI"]
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.z.ai/api/paas/v4")
    assert data_handling("openai-sdk", None, demo=False) == {
        "runtime_kind": "paid",
        "providers": ["api.z.ai"],
    }


def test_pinned_model_implies_its_runtime_without_probing() -> None:
    assert data_handling(None, "claude-haiku", demo=False) == {
        "runtime_kind": "paid",
        "providers": ["Anthropic"],
    }


def test_unpinned_lists_every_paid_runtime_the_router_could_pick(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(dh, "_cheap_available", lambda rt: rt in {"claude-cli", "kimi-cli"})
    assert data_handling(None, None, demo=False) == {
        "runtime_kind": "paid",
        "providers": ["Anthropic", "Moonshot AI"],
    }
    monkeypatch.setattr(dh, "_cheap_available", lambda rt: False)
    assert data_handling(None, None, demo=False) == LOCAL


async def test_project_reports_data_handling(tmp_path: Path) -> None:
    root = tmp_path / "proj"
    root.mkdir()
    init_project(root)
    async with console_client(root) as (client, _app):
        assert (await client.get("/api/project")).json()["data_handling"] == LOCAL
    ctx = replace(console_context(root), default_runtime="claude-cli")
    async with console_client(root, ctx) as (client, _app):
        body = (await client.get("/api/project")).json()
        assert body["data_handling"] == {"runtime_kind": "paid", "providers": ["Anthropic"]}
