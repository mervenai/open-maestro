"""Tests for the capability-aware model registry."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from open_maestro.config.capabilities import (
    Capabilities,
    CapabilityFileError,
    CapabilityRegistry,
    CodingStrength,
    CostLevel,
    LatencyHint,
    ModelCapability,
    ReasoningLevel,
    TaskProfile,
    TaskProfiler,
    Tier,
)
from open_maestro.config.models import ModelResolver


@pytest.fixture
def sample_registry() -> CapabilityRegistry:
    return CapabilityRegistry(
        {
            "kimi-k3": ModelCapability(
                id="kimi-k3",
                name="Kimi K3",
                provider="kimi",
                aliases=["smart", "reasoning"],
                identifiers={"kimi-cli": "kimi-code/k3"},
                capabilities=Capabilities(
                    tier=Tier.PREMIUM,
                    reasoning=ReasoningLevel.DEEP,
                    coding_strength=CodingStrength.HIGH,
                    latency_hint=LatencyHint.MEDIUM,
                    cost_level=CostLevel.MEDIUM,
                ),
            ),
            "kimi-fast": ModelCapability(
                id="kimi-fast",
                name="Kimi Fast",
                provider="kimi",
                aliases=["fast", "default", "smart"],
                identifiers={"kimi-cli": "kimi-code/kimi-for-coding"},
                capabilities=Capabilities(
                    tier=Tier.FAST,
                    reasoning=ReasoningLevel.LIGHT,
                    coding_strength=CodingStrength.HIGH,
                    latency_hint=LatencyHint.LOW,
                    cost_level=CostLevel.LOW,
                ),
            ),
            "claude-sonnet": ModelCapability(
                id="claude-sonnet",
                name="Claude Sonnet",
                provider="anthropic",
                aliases=["smart", "default"],
                identifiers={"claude-cli": "claude-sonnet-4-6"},
                capabilities=Capabilities(
                    tier=Tier.STANDARD,
                    reasoning=ReasoningLevel.LIGHT,
                    coding_strength=CodingStrength.HIGH,
                    latency_hint=LatencyHint.MEDIUM,
                    cost_level=CostLevel.MEDIUM,
                ),
            ),
        }
    )


class TestCapabilityRegistry:
    def test_resolve_concrete_identifier(self, sample_registry: CapabilityRegistry):
        assert sample_registry.resolve("kimi-code/k3", "kimi-cli") == "kimi-code/k3"

    def test_resolve_canonical_id(self, sample_registry: CapabilityRegistry):
        assert sample_registry.resolve("kimi-k3", "kimi-cli") == "kimi-code/k3"

    def test_resolve_alias_without_profile(self, sample_registry: CapabilityRegistry):
        resolved = sample_registry.resolve("smart", "kimi-cli")
        assert resolved in {"kimi-code/k3", "claude-sonnet-4-6"}

    def test_resolve_alias_with_profile_prefers_reasoning(
        self, sample_registry: CapabilityRegistry
    ):
        profile = TaskProfile(reasoning_depth=ReasoningLevel.DEEP)
        resolved = sample_registry.resolve("smart", "kimi-cli", profile=profile)
        assert resolved == "kimi-code/k3"

    def test_resolve_alias_with_profile_prefers_fast(self, sample_registry: CapabilityRegistry):
        profile = TaskProfile(
            latency_preference=LatencyHint.LOW,
            cost_preference=CostLevel.LOW,
        )
        resolved = sample_registry.resolve("smart", "kimi-cli", profile=profile)
        assert resolved == "kimi-code/kimi-for-coding"

    def test_match_filters_by_runtime(self, sample_registry: CapabilityRegistry):
        profile = TaskProfile()
        model = sample_registry.match("claude-cli", profile)
        assert model is not None
        assert model.id == "claude-sonnet"

    def test_hard_requirement_excludes_models(self):
        registry = CapabilityRegistry(
            {
                "vision-model": ModelCapability(
                    id="vision-model",
                    name="Vision Model",
                    provider="openai",
                    aliases=["smart"],
                    identifiers={"openai-sdk": "gpt-4o"},
                ),
                "no-vision-model": ModelCapability(
                    id="no-vision-model",
                    name="No Vision",
                    provider="openai",
                    aliases=["smart"],
                    identifiers={"openai-sdk": "o3-mini"},
                ),
            }
        )
        # Force vision requirement
        registry.models["no-vision-model"].capabilities.vision = False
        registry.models["vision-model"].capabilities.vision = True
        registry._rebuild_indexes()

        profile = TaskProfile(needs_vision=True)
        model = registry.match("openai-sdk", profile)
        assert model is not None
        assert model.id == "vision-model"


class TestTaskProfiler:
    def test_detects_vision(self):
        profile = TaskProfiler.from_prompt("explain this screenshot")
        assert profile.needs_vision is True

    def test_detects_reasoning(self):
        profile = TaskProfiler.from_prompt("design the architecture")
        assert profile.reasoning_depth == ReasoningLevel.LIGHT

    def test_detects_deep_reasoning(self):
        profile = TaskProfiler.from_prompt("redesign the complex algorithm")
        assert profile.reasoning_depth == ReasoningLevel.DEEP

    def test_detects_coding(self):
        profile = TaskProfiler.from_prompt("write a parser")
        assert profile.coding_strength == CodingStrength.MEDIUM

    def test_detects_high_coding(self):
        profile = TaskProfiler.from_prompt("refactor the core performance logic")
        assert profile.coding_strength == CodingStrength.HIGH

    def test_overrides_take_precedence(self):
        profile = TaskProfiler.from_prompt(
            "quick summary",
            reasoning_depth=ReasoningLevel.DEEP,
            needs_vision=True,
            coding_strength=CodingStrength.HIGH,
        )
        assert profile.reasoning_depth == ReasoningLevel.DEEP
        assert profile.needs_vision is True
        assert profile.coding_strength == CodingStrength.HIGH


class TestModelResolverCapabilities:
    def test_resolver_loads_default_registry(self):
        resolver = ModelResolver()
        # Should resolve default aliases using the bundled capabilities.
        assert resolver.resolve("fast", "kimi-cli") == "kimi-code/kimi-for-coding"
        assert resolver.resolve("smart", "kimi-cli") == "kimi-code/k3"
        assert resolver.resolve("reasoning", "claude-cli") == "claude-opus-5-5"

    def test_superseded_opus_still_resolves_by_identifier(self):
        resolver = ModelResolver()
        # Opus 4.7 lost the `reasoning` alias to Opus 5.5 but remains
        # addressable by its concrete identifier.
        assert resolver.resolve("claude-opus-4-7", "claude-cli") == "claude-opus-4-7"

    def test_resolver_uses_profile_for_alias(self):
        resolver = ModelResolver()
        profile = TaskProfile(reasoning_depth=ReasoningLevel.DEEP)
        resolved = resolver.resolve("smart", "kimi-cli", profile=profile)
        assert resolved == "kimi-code/k3"

    def test_resolver_select_for_task(self):
        resolver = ModelResolver()
        profile = TaskProfile(
            needs_vision=True,
            reasoning_depth=ReasoningLevel.LIGHT,
            coding_strength=CodingStrength.HIGH,
            cost_preference=CostLevel.MEDIUM,
        )
        resolved = resolver.select_for_task("openai-sdk", profile)
        # GPT-4o satisfies vision + high coding within the MEDIUM cost
        # preference; gpt-4o-mini fails the coding-strength bar and
        # deepseek-flash has no vision, so gpt-4o wins this profile.
        assert resolved == "gpt-4o"


class TestCapabilityRegistryMerge:
    def test_user_override_changes_identifier(self, tmp_path: Path):
        default_file = tmp_path / "default.yaml"
        default_file.write_text(
            "models:\n"
            "  my-model:\n"
            "    name: My Model\n"
            "    provider: test\n"
            "    aliases: [smart]\n"
            "    identifiers:\n"
            "      kimi-cli: original-id\n"
            "    capabilities:\n"
            "      tier: standard\n"
        )
        user_file = tmp_path / "user.yaml"
        user_file.write_text(
            "models:\n  my-model:\n    identifiers:\n      kimi-cli: overridden-id\n"
        )
        registry = CapabilityRegistry.load(
            default_path=default_file,
            user_paths=[user_file],
        )
        assert registry.resolve("smart", "kimi-cli") == "overridden-id"

    def test_user_override_merges_capabilities(self, tmp_path: Path):
        default_file = tmp_path / "default.yaml"
        default_file.write_text(
            "models:\n"
            "  my-model:\n"
            "    name: My Model\n"
            "    provider: test\n"
            "    aliases: [smart]\n"
            "    identifiers:\n"
            "      kimi-cli: id\n"
            "    capabilities:\n"
            "      tier: standard\n"
            "      vision: false\n"
        )
        user_file = tmp_path / "user.yaml"
        user_file.write_text("models:\n  my-model:\n    capabilities:\n      vision: true\n")
        registry = CapabilityRegistry.load(
            default_path=default_file,
            user_paths=[user_file],
        )
        model = registry.models["my-model"]
        assert model.capabilities.tier.value == "standard"
        assert model.capabilities.vision is True

    def test_merge_preserves_order(self, tmp_path: Path):
        default_file = tmp_path / "default.yaml"
        default_file.write_text(
            "models:\n"
            "  first:\n"
            "    name: First\n"
            "    provider: test\n"
            "    identifiers:\n"
            "      openai-sdk: first-id\n"
            "  second:\n"
            "    name: Second\n"
            "    provider: test\n"
            "    identifiers:\n"
            "      openai-sdk: second-id\n"
        )
        user_file = tmp_path / "user.yaml"
        user_file.write_text(
            "models:\n"
            "  third:\n"
            "    name: Third\n"
            "    provider: test\n"
            "    identifiers:\n"
            "      openai-sdk: third-id\n"
        )
        registry = CapabilityRegistry.load(
            default_path=default_file,
            user_paths=[user_file],
        )
        assert list(registry.models.keys()) == ["first", "second", "third"]


class TestModelEndpoint:
    def test_endpoint_parsed_from_dict(self) -> None:
        model = ModelCapability.from_dict(
            "demo",
            {
                "name": "Demo",
                "provider": "demo",
                "identifiers": {"openai-sdk": "demo-model"},
                "endpoint": {
                    "runtime": "openai-sdk",
                    "base_url": "https://api.demo.com/v1/",
                    "api_key_env": "DEMO_API_KEY",
                },
            },
        )
        assert model.endpoint is not None
        assert model.endpoint.runtime == "openai-sdk"
        assert model.endpoint.base_url == "https://api.demo.com/v1"
        assert model.endpoint.api_key_env == "DEMO_API_KEY"

    def test_endpoint_defaults_to_none(self) -> None:
        model = ModelCapability.from_dict("demo", {"name": "Demo"})
        assert model.endpoint is None

    def test_default_registry_deepseek_endpoint(self) -> None:
        registry = CapabilityRegistry.load()
        model = registry.models["deepseek-flash"]
        assert model.provider == "deepseek"
        assert model.identifier_for("openai-sdk") == "deepseek-flash"
        assert model.endpoint is not None
        assert model.endpoint.base_url == "https://api.deepseek.com/v1"
        assert model.endpoint.api_key_env == "DEEPSEEK_API_KEY"

    def test_model_for_identifier(self) -> None:
        registry = CapabilityRegistry.load()
        entry = registry.model_for_identifier("openai-sdk", "deepseek-flash")
        assert entry is not None
        assert entry.id == "deepseek-flash"
        assert registry.model_for_identifier("openai-sdk", "no-such-model") is None

    def test_user_override_replaces_endpoint(self, tmp_path: Path) -> None:
        override = tmp_path / "capabilities.yaml"
        override.write_text(
            "models:\n"
            "  deepseek-flash:\n"
            "    endpoint:\n"
            "      runtime: openai-sdk\n"
            "      base_url: https://openrouter.ai/api/v1\n"
            "      api_key_env: OPENROUTER_API_KEY\n"
        )
        registry = CapabilityRegistry.load(user_paths=[override])
        model = registry.models["deepseek-flash"]
        assert model.endpoint is not None
        assert model.endpoint.base_url == "https://openrouter.ai/api/v1"
        assert model.endpoint.api_key_env == "OPENROUTER_API_KEY"
        # Capabilities from the default registry survive the override.
        assert model.capabilities.tool_use is True


def _override(path: Path, relative_cost: float) -> Path:
    """Write a project-style override setting claude-haiku's relative_cost."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"models:\n  claude-haiku:\n    capabilities:\n      relative_cost: {relative_cost}\n",
        encoding="utf-8",
    )
    return path


def _haiku_cost(registry: CapabilityRegistry) -> float:
    return registry.models["claude-haiku"].capabilities.relative_cost


class TestLoadPrecedenceCharacterization:
    """Pins ``CapabilityRegistry.load`` precedence before e3 S2 changes it
    (critique F4): packaged < ``user_paths`` < env < home < cwd project file."""

    def test_later_sources_win(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        user = _override(tmp_path / "u" / "caps.yaml", 11.0)
        assert _haiku_cost(CapabilityRegistry.load(user_paths=[user])) == 11.0
        env = _override(tmp_path / "e" / "caps.yaml", 12.0)
        monkeypatch.setenv("OPEN_MAESTRO_CAPABILITIES", str(env))
        assert _haiku_cost(CapabilityRegistry.load(user_paths=[user])) == 12.0
        _override(Path.home() / ".open-maestro" / "capabilities.yaml", 13.0)
        assert _haiku_cost(CapabilityRegistry.load(user_paths=[user])) == 13.0
        _override(Path.cwd() / ".open-maestro" / "capabilities.yaml", 14.0)
        assert _haiku_cost(CapabilityRegistry.load(user_paths=[user])) == 14.0

    def test_user_paths_lose_to_the_cwd_project_file(self, tmp_path: Path) -> None:
        """Why ``user_paths=[candidate]`` cannot validate a candidate (critique #4)."""
        _override(Path.cwd() / ".open-maestro" / "capabilities.yaml", 14.0)
        candidate = _override(tmp_path / "candidate.yaml", 0.5)
        assert _haiku_cost(CapabilityRegistry.load(user_paths=[candidate])) == 14.0

    def test_bad_yaml_raises_runtime_error(self) -> None:
        bad = Path.cwd() / ".open-maestro" / "capabilities.yaml"
        bad.parent.mkdir(parents=True)
        bad.write_text("models: [\n", encoding="utf-8")
        with pytest.raises(RuntimeError, match="capabilities.yaml"):
            CapabilityRegistry.load()


_PROJECT = Path(".open-maestro") / "capabilities.yaml"


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


class TestProjectPathAndOverride:
    """e3 S2 (DN-e3.3): admin readers name the project file; a candidate is
    validated in memory as that file's contents."""

    def test_project_path_replaces_the_cwd_file(self, tmp_path: Path) -> None:
        _override(Path.cwd() / _PROJECT, 14.0)
        other = _override(tmp_path / "other" / _PROJECT, 7.0)
        assert _haiku_cost(CapabilityRegistry.load(project_path=other)) == 7.0

    def test_project_override_replaces_the_file_contents(self) -> None:
        project = _override(Path.cwd() / _PROJECT, 14.0)
        candidate = {"models": {"claude-haiku": {"capabilities": {"relative_cost": 0.5}}}}
        registry = CapabilityRegistry.load(project_path=project, project_override=candidate)
        assert _haiku_cost(registry) == 0.5

    def test_project_override_wins_over_home(self) -> None:
        _override(Path.home() / _PROJECT, 13.0)
        candidate = {"models": {"claude-haiku": {"capabilities": {"relative_cost": 0.5}}}}
        assert _haiku_cost(CapabilityRegistry.load(project_override=candidate)) == 0.5

    def test_invalid_override_names_the_project_file(self) -> None:
        project = Path.cwd() / _PROJECT
        candidate = {"models": {"claude-haiku": {"capabilities": {"tier": "galactic"}}}}
        with pytest.raises(CapabilityFileError) as info:
            CapabilityRegistry.load(project_path=project, project_override=candidate)
        assert info.value.path == project
        assert "galactic" in str(info.value)


class TestLoadChecked:
    """``load_checked`` never raises on a bad override file (critique #2)."""

    def test_good_config_has_no_error(self) -> None:
        _override(Path.cwd() / _PROJECT, 14.0)
        registry, error = CapabilityRegistry.load_checked()
        assert error is None
        assert _haiku_cost(registry) == 14.0

    def test_bad_yaml_gives_the_packaged_registry_and_the_file(self) -> None:
        _override(Path.home() / _PROJECT, 13.0)
        bad = _write(Path.cwd() / _PROJECT, "models:\n  x: [\n")
        registry, error = CapabilityRegistry.load_checked()
        assert error is not None
        assert bad.is_file()
        assert error.file == ".open-maestro/capabilities.yaml"  # project-relative (L2)
        assert error.line == 3
        assert error.message and "/" not in error.message  # no path in the message
        packaged = CapabilityRegistry.load(default_path=None, project_path=Path("/nonexistent"))
        assert registry.models.keys() == packaged.models.keys()
        assert _haiku_cost(registry) != 13.0  # packaged only: the home file is not applied

    @pytest.mark.parametrize(
        "text",
        [
            "models: 5\n",
            "- a list\n",
            "models:\n  claude-haiku: 3\n",
            "models:\n  claude-haiku:\n    capabilities:\n      relative_cost: cheap\n",
            "models:\n  claude-haiku:\n    capabilities: [1]\n",
            "models:\n  new-model:\n    endpoint:\n      runtime: openai-sdk\n",
            "models:\n  claude-haiku:\n    capabilities:\n      relative_cost: .nan\n",
            "models:\n  claude-haiku:\n    capabilities:\n      relative_cost: .inf\n",
            "models:\n  claude-haiku:\n    capabilities:\n      relative_cost: -5\n",
            "models:\n  qwen-plus:\n    capabilities:\n      price_input_per_million: -1\n",
        ],
    )
    def test_bad_shapes_name_the_file(self, text: str) -> None:
        _write(Path.cwd() / _PROJECT, text)
        with pytest.raises(CapabilityFileError):
            CapabilityRegistry.load()
        registry, error = CapabilityRegistry.load_checked()
        assert error is not None and error.file == ".open-maestro/capabilities.yaml"
        assert "claude-haiku" in registry.models

    @pytest.mark.parametrize("value", [".nan", ".inf", "-5"])
    def test_a_bad_number_names_the_field_and_line(self, value: str) -> None:
        """Why: critique M3: .nan sorted first in the router with no error.
        What: a non-finite or negative relative_cost degrades with the line."""
        text = (
            f"# header\nmodels:\n  claude-haiku:\n    capabilities:\n      relative_cost: {value}\n"
        )
        _write(Path.cwd() / _PROJECT, text)
        registry, error = CapabilityRegistry.load_checked()
        assert error is not None and error.line == 5
        assert "relative_cost must be a finite number >= 0" in error.message
        assert registry.models["claude-haiku"].capabilities.relative_cost == 2.0

    def test_an_invalid_file_is_logged_once_per_version(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Why: critique L8: load_checked runs per request; a corrupt file
        must not flood the log. What: one WARNING per file version."""
        _write(Path.cwd() / _PROJECT, "models: [\n")
        with caplog.at_level("DEBUG"):
            for _ in range(3):
                CapabilityRegistry.load_checked()
        levels = [r.levelname for r in caplog.records if "is invalid" in r.message]
        assert levels == ["WARNING", "DEBUG", "DEBUG"]

    def test_a_bad_home_file_is_named(self) -> None:
        home_file = _write(Path.home() / _PROJECT, "models: [\n")
        _, error = CapabilityRegistry.load_checked(project_path=Path("/nonexistent") / _PROJECT)
        assert home_file.is_file()
        assert error is not None and error.file == "~/.open-maestro/capabilities.yaml"

    def test_the_message_is_redacted(self) -> None:
        secret = "sk-ant-api03-" + "A" * 40
        _write(
            Path.cwd() / _PROJECT,
            f"models:\n  claude-haiku:\n    capabilities:\n      tier: {secret}\n",
        )
        _, error = CapabilityRegistry.load_checked()
        assert error is not None
        assert secret not in error.message


# --- e3 S6 (MAE-298, scan V4-01): a served config error never quotes a file value --------


@pytest.mark.parametrize(
    ("entry", "kept"),
    [
        ("capabilities:\n      tier: zqPLANT-tier-1", "Invalid Tier value: [REDACTED]"),
        ("capabilities:\n      relative_cost: zqPLANT-cost-2", "float: [REDACTED]"),
        (
            "capabilities:\n      cost_level: https://zqPLANT-user-3@h.invalid/x?t=zqPLANT-query-4",
            "Invalid CostLevel value: [REDACTED]",
        ),
    ],
    ids=["tier", "relative-cost", "url"],
)
def test_entry_errors_never_quote_the_value(tmp_path: Path, entry: str, kept: str) -> None:
    path = tmp_path / "capabilities.yaml"
    path.write_text(f"models:\n  claude-haiku:\n    {entry}\n", encoding="utf-8")
    _registry, error = CapabilityRegistry.load_checked(project_path=path)
    assert error is not None
    assert error.message.startswith("model 'claude-haiku': ")
    assert kept in error.message
    assert "zqPLANT" not in json.dumps(error.as_dict())
    with pytest.raises(CapabilityFileError, match="zqPLANT"):  # the local log keeps it
        CapabilityRegistry.load(project_path=path)


def test_entry_problem_names_a_missing_field_only() -> None:
    from open_maestro.config.capability_files import entry_problem

    assert entry_problem(KeyError("api_key_env")) == "missing 'api_key_env'"
    assert entry_problem(KeyError("sk-test-zqPLANT")) == "missing [REDACTED]"
    assert entry_problem(ValueError("bad 'a' and \"b\"")) == "bad [REDACTED] and [REDACTED]"


def test_a_url_in_a_yaml_error_is_masked(tmp_path: Path) -> None:
    """A parser message never carries values, but whatever reaches ``message``
    goes through ``mask_text`` (DN-e3.10)."""
    served = CapabilityFileError(
        tmp_path / "c.yaml", "x https://zqPLANT-u@h.invalid/p?k=zqPLANT-q"
    ).error(tmp_path)
    assert "zqPLANT" not in served.message
    assert "https://h.invalid/p" in served.message


def test_an_oversized_capability_file_is_a_config_error(tmp_path: Path) -> None:
    """Scan V4-06 (critique #9): a 3.9 MB file took 12 s per ``load_checked``;
    a file over 64 KiB (the ``safe_write`` bound) is now refused unparsed."""
    import time

    from open_maestro.config.capability_files import MAX_FILE_BYTES

    project = tmp_path / ".open-maestro" / "capabilities.yaml"
    project.parent.mkdir()
    project.write_text("models:\n" + "# pad\n" * (MAX_FILE_BYTES // 6 + 1), encoding="utf-8")
    start = time.perf_counter()
    _registry, error = CapabilityRegistry.load_checked(project_path=project)
    assert time.perf_counter() - start < 0.5
    assert error is not None and error.message.startswith("too_large")
    assert error.line is None

    project.write_text("models: {}\n" + "#" * (MAX_FILE_BYTES - 20) + "\n", encoding="utf-8")
    assert CapabilityRegistry.load_checked(project_path=project)[1] is None
