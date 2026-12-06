"""Tests for runtime/model availability probing."""

from __future__ import annotations

from unittest import mock

import pytest

from open_maestro.config.capabilities import CapabilityRegistry, ModelCapability
from open_maestro.runtime import availability


@pytest.fixture
def registry() -> CapabilityRegistry:
    return CapabilityRegistry.load()


def test_local_models_present(registry: CapabilityRegistry) -> None:
    local_models = [m for m in registry.list_models() if m.provider in ("ollama", "local")]
    assert len(local_models) >= 4
    ids = {m.id for m in local_models}
    assert "ollama-llama3-3" in ids
    assert "ollama-qwen2-5-coder" in ids


def test_is_runtime_available_checks_binary() -> None:
    with mock.patch("shutil.which", return_value="/bin/kimi"):
        assert availability.is_runtime_available("kimi-cli") is True
    with mock.patch("shutil.which", return_value=None):
        assert availability.is_runtime_available("kimi-cli") is False


def test_is_runtime_available_openai_sdk_no_package() -> None:
    with mock.patch.object(availability, "_sdk_package_available", return_value=False):
        assert availability.is_runtime_available("openai-sdk") is False


def test_is_runtime_available_openai_sdk_cloud() -> None:
    with mock.patch.object(availability, "_sdk_package_available", return_value=True):
        with mock.patch.dict("os.environ", {"OPENAI_API_KEY": "sk-test"}, clear=False):
            assert availability.is_runtime_available("openai-sdk") is True


def test_is_model_available_cloud_without_key(registry: CapabilityRegistry) -> None:
    model = registry.models["openai-gpt4o-mini"]
    with mock.patch.object(availability, "_sdk_package_available", return_value=True):
        with mock.patch.dict("os.environ", {}, clear=True):
            assert availability.is_model_available("openai-sdk", model) is False


def test_is_model_available_cloud_with_key(registry: CapabilityRegistry) -> None:
    model = registry.models["openai-gpt4o-mini"]
    with mock.patch.object(availability, "_sdk_package_available", return_value=True):
        with mock.patch.dict("os.environ", {"OPENAI_API_KEY": "sk-test"}, clear=True):
            assert availability.is_model_available("openai-sdk", model) is True


def test_is_model_available_ollama_model_pulled(registry: CapabilityRegistry) -> None:
    model = registry.models["ollama-llama3-3"]
    with mock.patch.object(availability, "_sdk_package_available", return_value=True):
        with mock.patch.dict(
            "os.environ",
            {"OPENAI_BASE_URL": "http://localhost:11434/v1"},
            clear=True,
        ):
            with mock.patch.object(availability, "_ollama_models", return_value={"llama3.3"}):
                assert availability.is_model_available("openai-sdk", model) is True


def test_is_model_available_ollama_model_missing(registry: CapabilityRegistry) -> None:
    model = registry.models["ollama-llama3-3"]
    with mock.patch.object(availability, "_sdk_package_available", return_value=True):
        with mock.patch.dict(
            "os.environ",
            {"OPENAI_BASE_URL": "http://localhost:11434/v1"},
            clear=True,
        ):
            with mock.patch.object(availability, "_ollama_models", return_value=set()):
                assert availability.is_model_available("openai-sdk", model) is False


def test_is_model_available_cli_runtime_unavailable(registry: CapabilityRegistry) -> None:
    model = registry.models["claude-sonnet"]
    with mock.patch("shutil.which", return_value=None):
        assert availability.is_model_available("claude-cli", model) is False


def test_deepseek_model_available_only_with_deepseek_key(registry: CapabilityRegistry) -> None:
    model = registry.models["deepseek-flash"]
    assert model.endpoint is not None
    with mock.patch.object(availability, "_sdk_package_available", return_value=True):
        with mock.patch.dict("os.environ", {"DEEPSEEK_API_KEY": "ds-test"}, clear=True):
            assert availability.is_model_available("openai-sdk", model) is True
        with mock.patch.dict("os.environ", {}, clear=True):
            assert availability.is_model_available("openai-sdk", model) is False


def test_openai_sdk_runtime_available_with_only_deepseek_key(registry: CapabilityRegistry) -> None:
    with mock.patch.object(availability, "_sdk_package_available", return_value=True):
        with mock.patch.dict("os.environ", {"DEEPSEEK_API_KEY": "ds-test"}, clear=True):
            assert availability.is_runtime_available("openai-sdk") is True
        with mock.patch.dict("os.environ", {}, clear=True):
            with mock.patch.object(availability, "_openai_sdk_local_available", return_value=False):
                assert availability.is_runtime_available("openai-sdk") is False


def test_alibaba_model_available_only_with_dashscope_key(registry) -> None:
    model = registry.models["qwen-max"]
    assert model.endpoint is not None
    with mock.patch.object(availability, "_sdk_package_available", return_value=True):
        with mock.patch.dict("os.environ", {"DASHSCOPE_API_KEY": "ds-test"}, clear=True):
            assert availability.is_model_available("openai-sdk", model) is True
        with mock.patch.dict("os.environ", {}, clear=True):
            assert availability.is_model_available("openai-sdk", model) is False


def test_endpointless_cloud_model_not_available_with_other_provider_key(
    registry,
) -> None:
    """Regression: DEEPSEEK_API_KEY (for DeepSeek) must not make qwen/gpt
    models look selectable — without generic OpenAI credentials their
    requests would fall back to the autodetected local endpoint and 404
    there."""
    for model_id in ("openai-gpt4o-mini", "openai-gpt4o"):
        model = registry.models[model_id]
        assert model.endpoint is None
        with mock.patch.object(availability, "_sdk_package_available", return_value=True):
            with mock.patch.dict("os.environ", {"DEEPSEEK_API_KEY": "ds-test"}, clear=True):
                assert availability.is_model_available("openai-sdk", model) is False


# --- e3 S2 (MAE-291, DN-e3.5): availability_reason -------------------------


@pytest.mark.parametrize(
    ("model_id", "env", "ollama", "reason"),
    [
        ("openai-gpt4o-mini", {}, set(), "no OpenAI credentials"),
        ("openai-gpt4o-mini", {"OPENAI_API_KEY": "k"}, set(), None),
        ("deepseek-flash", {"OPENAI_API_KEY": "k"}, set(), "DEEPSEEK_API_KEY is not set"),
        ("deepseek-flash", {"DEEPSEEK_API_KEY": "k"}, set(), None),
        ("ollama-llama3-3", {}, set(), "no OpenAI credentials, cloud endpoint or local server"),
        ("ollama-llama3-3", {"OPENAI_API_KEY": "k"}, set(), "Ollama is not running"),
        ("ollama-llama3-3", {"OPENAI_API_KEY": "k"}, {"qwen3"}, "llama3.3 is not pulled"),
        ("ollama-llama3-3", {}, {"llama3.3"}, None),
    ],
)
def test_availability_reason_names_the_gap(
    registry: CapabilityRegistry,
    model_id: str,
    env: dict[str, str],
    ollama: set[str],
    reason: str | None,
) -> None:
    """Why: Admin > Models says why a model is unavailable (MAE-291 AC1).
    What: the reason agrees with is_model_available and names the gap."""
    model = registry.models[model_id]
    with (
        mock.patch.object(availability, "_sdk_package_available", return_value=True),
        mock.patch.object(availability, "_ollama_models", return_value=ollama),
        mock.patch.dict("os.environ", env, clear=True),
    ):
        got = availability.availability_reason("openai-sdk", model)
        assert (got is None) == availability.is_model_available("openai-sdk", model)
    if reason is None:
        assert got is None
    else:
        assert got is not None and reason in got


def test_availability_reason_for_cli_and_unknown_runtimes(registry: CapabilityRegistry) -> None:
    model = registry.models["claude-haiku"]
    with mock.patch("shutil.which", return_value=None):
        assert availability.availability_reason("claude-cli", model) == (
            "the claude CLI is not on PATH"
        )
    with mock.patch("shutil.which", return_value="/bin/claude"):
        assert availability.availability_reason("claude-cli", model) is None
    assert "unknown runtime" in (availability.availability_reason("nope", model) or "")


def test_one_ollama_fetch_per_request(registry: CapabilityRegistry) -> None:
    """Why: every local row used to probe Ollama (2 s each) (DN-e3.5, critique #14).
    What: request_probes() gives one memoised fetcher and a per-runtime cache,
    so the whole table is one Ollama call and one runtime check per runtime."""
    calls: list[int] = []
    runtime_checks: list[str] = []
    real = availability._runtime_reason

    def fetch() -> set[str]:
        calls.append(1)
        return {"llama3.3"}

    def counted(name: str, ollama: object = None, cache: object = None) -> str | None:
        runtime_checks.append(name)
        return real(name, ollama, cache)  # type: ignore[arg-type]

    local = [m for m in registry.list_models("openai-sdk") if m.provider in ("ollama", "local")]
    with (
        mock.patch.object(availability, "_sdk_package_available", return_value=True),
        mock.patch.object(availability, "_ollama_models", side_effect=fetch),
        mock.patch.object(availability, "_runtime_reason", side_effect=counted),
        mock.patch.dict("os.environ", {}, clear=True),
    ):
        ollama, cache = availability.request_probes()
        reasons = [availability.availability_reason("openai-sdk", m, ollama, cache) for m in local]
    assert len(local) >= 4 and len(calls) == 1 and runtime_checks == ["openai-sdk"]
    assert reasons[0] is None and "not pulled" in (reasons[1] or "")


@pytest.mark.parametrize("answers", [True, False])
def test_one_base_url_probe_per_request(registry: CapabilityRegistry, answers: bool) -> None:
    """Why: a non-Ollama OPENAI_BASE_URL was GET-probed once per local row (critique M2).
    What: the runtime check and every local row share one probe per request."""
    calls: list[str] = []

    def probe(url: str, timeout: float = 2.0) -> bool:
        calls.append(url)
        return answers

    local = [m for m in registry.list_models("openai-sdk") if m.provider in ("ollama", "local")]
    env = {"OPENAI_BASE_URL": "http://localhost:8000/v1"}
    with (
        mock.patch.object(availability, "_sdk_package_available", return_value=True),
        mock.patch.object(availability, "_probe_url", side_effect=probe),
        mock.patch.dict("os.environ", env, clear=True),
    ):
        ollama, cache = availability.request_probes()
        reasons = [availability.availability_reason("openai-sdk", m, ollama, cache) for m in local]
    assert len(local) >= 4 and calls == ["http://localhost:8000/v1"]
    expected = None if answers else "no OpenAI credentials, cloud endpoint or local server"
    assert all(r == expected if expected is None else expected in (r or "") for r in reasons)


def test_a_pasted_key_in_api_key_env_is_not_echoed(registry: CapabilityRegistry) -> None:
    model = registry.models["deepseek-flash"]
    pasted = ModelCapability.from_dict(
        "x",
        {
            "identifiers": {"openai-sdk": "x"},
            "endpoint": {"base_url": "https://h/v1", "api_key_env": "sk-live-abc123def456"},
        },
    )
    with (
        mock.patch.object(availability, "_sdk_package_available", return_value=True),
        mock.patch.dict("os.environ", {"OPENAI_API_KEY": "k"}, clear=True),
    ):
        assert availability.availability_reason("openai-sdk", model) == (
            "DEEPSEEK_API_KEY is not set"
        )
        reason = availability.availability_reason("openai-sdk", pasted) or ""
    assert "sk-live" not in reason and "api_key_env" in reason
