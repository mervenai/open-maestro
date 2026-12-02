"""Header trust note driven by the console's runtime (MAE-207, D-8).

``GET /api/project`` carries ``data_handling: {runtime_kind, providers, pinned}``
so the banner says "Nothing leaves this machine" only on a local runtime, names
the provider(s) a turn may call on a paid one, and fails closed (``unknown``)
when the runtime cannot be identified.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from ui_console_support import console_client, console_context, init_project

from open_maestro.ui import data_handling as dh
from open_maestro.ui.data_handling import data_handling

LOCAL = {"runtime_kind": "local", "providers": [], "pinned": True}
UNKNOWN_PINNED = {"runtime_kind": "unknown", "providers": [], "pinned": True}


def _paid(*providers: str, pinned: bool = True) -> dict[str, object]:
    return {"runtime_kind": "paid", "providers": list(providers), "pinned": pinned}


@pytest.fixture(autouse=True)
def _no_cloud_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("OPENAI_API_KEY", "OPENAI_BASE_URL", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    dh._runtime_for_unlisted_model.cache_clear()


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
    assert data_handling(runtime, None, demo=False) == _paid(provider)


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
    assert data_handling("openai-sdk", None, demo=False) == _paid("api.z.ai")


def test_hostless_endpoint_is_never_echoed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_BASE_URL", "user:secret@weird-endpoint")
    assert data_handling("openai-sdk", None, demo=False) == _paid("a custom endpoint")


def test_pinned_model_implies_its_runtime_without_probing() -> None:
    assert data_handling(None, "claude-haiku", demo=False) == _paid("Anthropic")


@pytest.mark.parametrize(
    "model", ["claude-haiku-4-5-20251001", "haiku", "sonnet", "opus", "claude-hauku"]
)
def test_unlisted_claude_ids_and_bare_aliases_are_paid_anthropic(model: str) -> None:
    assert data_handling(None, model, demo=False) == _paid("Anthropic")


@pytest.mark.parametrize(
    ("model", "provider"),
    [("kimi-k2-latest", "Moonshot AI"), ("gpt-4o", "OpenAI"), ("o3-mini", "OpenAI")],
)
def test_unlisted_vendor_ids_classify_by_name(
    monkeypatch: pytest.MonkeyPatch, model: str, provider: str
) -> None:
    monkeypatch.setattr(dh, "_runtime_for_unlisted_model", lambda m: None)
    assert data_handling(None, model, demo=False) == _paid(provider)


def test_unrecognised_pinned_model_fails_closed() -> None:
    assert data_handling(None, "zzz-typo-model", demo=False) == UNKNOWN_PINNED


def test_unknown_pinned_runtime_fails_closed() -> None:
    assert data_handling("mystery-runtime", None, demo=False) == UNKNOWN_PINNED


def test_unpinned_lists_every_paid_runtime_the_router_could_pick(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(dh, "_cheap_available", lambda rt: rt in {"claude-cli", "kimi-cli"})
    assert data_handling(None, None, demo=False) == _paid("Anthropic", "Moonshot AI", pinned=False)


def test_unpinned_with_nothing_identifiable_is_unknown_not_local(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(dh, "_cheap_available", lambda rt: False)
    assert data_handling(None, None, demo=False) == {
        "runtime_kind": "unknown",
        "providers": [],
        "pinned": False,
    }


async def test_project_reports_data_handling(tmp_path: Path) -> None:
    root = tmp_path / "proj"
    root.mkdir()
    init_project(root)
    async with console_client(root) as (client, _app):
        assert (await client.get("/api/project")).json()["data_handling"] == LOCAL
    ctx = replace(console_context(root), default_runtime="claude-cli")
    async with console_client(root, ctx) as (client, _app):
        body = (await client.get("/api/project")).json()
        assert body["data_handling"] == _paid("Anthropic")
