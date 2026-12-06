"""Safe edits of the project capabilities.yaml (e3 S2, MAE-292 AC1-AC3, AC6; DN-e3.3)."""

from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path

import pytest
import yaml

from open_maestro.config.capabilities import CapabilityRegistry, CostLevel, TaskProfiler
from open_maestro.config.capability_writer import (
    CapabilityEditError,
    edit_capability,
    has_comments,
    prices_editable,
    render,
)
from open_maestro.runtime import factory
from open_maestro.ui.safe_write import DriftError, PreconditionRequiredError, TrackedByGitError

#: The demo fixture's file (S0): a comment above the one override.
DEMO = (
    "# Demo project capability overrides.\n"
    "models:\n"
    "  claude-haiku:\n"
    "    capabilities:\n"
    "      # Same value as the packaged default.\n"
    "      relative_cost: 2.0\n"
)


def _file(root: Path) -> Path:
    return root / ".open-maestro" / "capabilities.yaml"


def _seed(root: Path, text: str = DEMO) -> Path:
    path = _file(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _tag(path: Path) -> str:
    return hashlib.sha256(path.read_bytes() if path.exists() else b"").hexdigest()


def _edit(root: Path, model_id: str, **changes: object):
    return edit_capability(root, model_id, changes, if_match=_tag(_file(root)))


def _caps(root: Path, model_id: str):
    registry = CapabilityRegistry.load(project_path=_file(root))
    return registry.models[model_id].capabilities


# --- round trip and comments ----------------------------------------------


def test_replace_keeps_comments_and_backs_up_the_original(tmp_path: Path) -> None:
    path = _seed(tmp_path)
    result = _edit(tmp_path, "claude-haiku", relative_cost=0.9)
    text = path.read_text(encoding="utf-8")
    assert result.changed and result.comments_preserved
    assert "relative_cost: 0.9" in text and "# Same value as the packaged default." in text
    assert text.startswith("# Demo project capability overrides.\n")
    assert result.etag == _tag(path)
    assert (path.parent / "capabilities.yaml.bak").read_text(encoding="utf-8") == DEMO
    assert _caps(tmp_path, "claude-haiku").relative_cost == 0.9


def test_insert_under_an_existing_mapping_keeps_comments(tmp_path: Path) -> None:
    path = _seed(tmp_path)
    result = _edit(tmp_path, "claude-haiku", tier="standard", cost_level="medium")
    text = path.read_text(encoding="utf-8")
    assert result.comments_preserved and "# Same value" in text
    assert "      tier: standard\n" in text and "      cost_level: medium\n" in text
    caps = _caps(tmp_path, "claude-haiku")
    assert (caps.tier.value, caps.cost_level.value, caps.relative_cost) == ("standard", "medium", 2)


def test_a_new_model_block_keeps_comments(tmp_path: Path) -> None:
    path = _seed(tmp_path)
    result = _edit(tmp_path, "openai-gpt4o-mini", price_input_per_million=0.2)
    text = path.read_text(encoding="utf-8")
    assert result.comments_preserved
    assert "  openai-gpt4o-mini:\n    capabilities:\n      price_input_per_million: 0.2\n" in text
    assert "relative_cost: 2.0" in text and "# Same value" in text
    assert _caps(tmp_path, "openai-gpt4o-mini").price_input_per_million == 0.2


def test_flow_style_falls_back_to_a_rewrite(tmp_path: Path) -> None:
    path = _seed(tmp_path, "# note\nmodels: {claude-haiku: {capabilities: {tier: fast}}}\n")
    replaced = _edit(tmp_path, "claude-haiku", tier="premium")
    assert replaced.comments_preserved  # an existing scalar is replaced even in flow style
    inserted = _edit(tmp_path, "claude-haiku", cost_level="high")
    assert inserted.changed and not inserted.comments_preserved
    assert yaml.safe_load(path.read_text()) == {
        "models": {"claude-haiku": {"capabilities": {"tier": "premium", "cost_level": "high"}}}
    }


def test_a_missing_file_is_created(tmp_path: Path) -> None:
    result = edit_capability(
        tmp_path,
        "claude-haiku",
        {"relative_cost": 1.5},
        if_match=hashlib.sha256(b"").hexdigest(),
    )
    path = _file(tmp_path)
    assert result.changed and result.comments_preserved
    assert (path.parent / ".gitignore").exists()
    assert not (path.parent / "capabilities.yaml.bak").exists()
    assert _caps(tmp_path, "claude-haiku").relative_cost == 1.5


def test_second_edit_keeps_bak_and_adds_a_stamped_backup(tmp_path: Path) -> None:
    path = _seed(tmp_path)
    _edit(tmp_path, "claude-haiku", relative_cost=0.9)
    _edit(tmp_path, "claude-haiku", relative_cost=0.8)
    assert (path.parent / "capabilities.yaml.bak").read_text(encoding="utf-8") == DEMO
    stamped = list(path.parent.glob("capabilities.yaml.bak.*"))
    assert len(stamped) == 1 and "relative_cost: 0.9" in stamped[0].read_text()


def test_same_value_writes_nothing(tmp_path: Path) -> None:
    path = _seed(tmp_path)
    assert not _edit(tmp_path, "claude-haiku", relative_cost=2.0).changed
    assert not (path.parent / "capabilities.yaml.bak").exists()


def test_only_capabilities_are_written(tmp_path: Path) -> None:
    """MAE-292 AC6: identifiers, aliases, endpoints and the home file are never written."""
    path = _seed(tmp_path)
    home = Path.home() / ".open-maestro" / "capabilities.yaml"
    _edit(tmp_path, "deepseek-flash", price_output_per_million=1.5, relative_cost=0.4)
    data = yaml.safe_load(path.read_text())
    for entry in data["models"].values():
        assert set(entry) == {"capabilities"}
    assert not home.exists()


# --- refusals: the file stays byte-identical -------------------------------


@pytest.mark.parametrize(
    ("model_id", "changes", "code", "field"),
    [
        ("claude-haiku", {"tier": "galactic"}, "invalid_capability", "tier"),
        ("claude-haiku", {"cost_level": 3}, "invalid_capability", "cost_level"),
        ("claude-haiku", {"relative_cost": -1}, "invalid_capability", "relative_cost"),
        ("claude-haiku", {"relative_cost": float("inf")}, "invalid_capability", "relative_cost"),
        ("claude-haiku", {"relative_cost": True}, "invalid_capability", "relative_cost"),
        ("claude-haiku", {"relative_cost": "cheap"}, "invalid_capability", "relative_cost"),
        ("claude-haiku", {"relative_cost": 1001}, "invalid_capability", "relative_cost"),
        ("deepseek-flash", {"price_input_per_million": -0.1}, "invalid_capability", None),
        ("claude-haiku", {"price_input_per_million": 1.0}, "field_not_editable", None),
        ("claude-haiku", {"identifiers": {"claude-cli": "x"}}, "field_not_editable", None),
        ("claude-haiku", {}, "invalid_capability", None),
    ],
)
def test_invalid_edits_are_refused(
    tmp_path: Path, model_id: str, changes: dict, code: str, field: str | None
) -> None:
    path = _seed(tmp_path)
    before = path.read_bytes()
    with pytest.raises(CapabilityEditError) as info:
        edit_capability(tmp_path, model_id, changes, if_match=_tag(path))
    assert (info.value.code, info.value.http_status) == (code, 422)
    if field is not None:
        assert info.value.field == field
    assert path.read_bytes() == before
    assert not (path.parent / "capabilities.yaml.bak").exists()


@pytest.mark.parametrize("model_id", ["no-such-model", "../claude-haiku", "claude-haiku/x"])
def test_unknown_model_is_404(tmp_path: Path, model_id: str) -> None:
    path = _seed(tmp_path)
    with pytest.raises(CapabilityEditError) as info:
        edit_capability(tmp_path, model_id, {"relative_cost": 1}, if_match=_tag(path))
    assert (info.value.code, info.value.http_status) == ("unknown_model", 404)


def test_drift_and_missing_if_match(tmp_path: Path) -> None:
    path = _seed(tmp_path)
    with pytest.raises(DriftError):
        edit_capability(tmp_path, "claude-haiku", {"relative_cost": 1}, if_match="0" * 64)
    with pytest.raises(PreconditionRequiredError):
        edit_capability(tmp_path, "claude-haiku", {"relative_cost": 1}, if_match=None)
    assert path.read_text() == DEMO


def test_a_corrupt_file_must_be_fixed_by_hand(tmp_path: Path) -> None:
    path = _seed(tmp_path, "models: [\n")
    with pytest.raises(CapabilityEditError) as info:
        edit_capability(tmp_path, "claude-haiku", {"relative_cost": 1}, if_match=_tag(path))
    assert (info.value.code, info.value.http_status) == ("config_error", 422)
    assert path.read_text() == "models: [\n"


def test_a_tracked_file_needs_confirmation(tmp_path: Path) -> None:
    path = _seed(tmp_path)
    git = ["git", "-C", str(tmp_path), "-c", "user.email=t@t", "-c", "user.name=t"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "add", "-f", str(path)], check=True)
    subprocess.run([*git, "commit", "-qm", "track"], check=True)
    with pytest.raises(TrackedByGitError):
        _edit(tmp_path, "claude-haiku", relative_cost=0.9)
    assert path.read_text() == DEMO
    result = edit_capability(
        tmp_path,
        "claude-haiku",
        {"relative_cost": 0.9},
        if_match=_tag(path),
        confirm_tracked=True,
    )
    assert result.changed


# --- routing (MAE-292 AC2) --------------------------------------------------


def test_lowering_routing_order_flips_the_router(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Why: "Routing order" is the router's primary sort key (factory.py:417-425)."""
    monkeypatch.setattr(factory, "list_runtimes", lambda: {"claude-cli": True})
    monkeypatch.setattr(factory, "is_model_available", lambda runtime, model: True)
    profile = TaskProfiler.from_prompt("summarize this file")

    def pick() -> tuple[str, str | None]:
        # As TurnService: no cost floor (turns/service.py).
        return factory.select_runtime_for_task(profile, min_cost_level=CostLevel.LOW)

    assert pick() == ("claude-cli", "claude-haiku-4-5-20251001")  # relative_cost 2.0 < 4.0
    _seed(tmp_path)  # the router reads the cwd project file (tmp_path is the cwd)
    _edit(tmp_path, "claude-sonnet", relative_cost=0.5)
    assert pick() == ("claude-cli", "claude-sonnet-5-5")


# --- helpers ----------------------------------------------------------------


def test_helpers() -> None:
    registry = CapabilityRegistry.load()
    assert prices_editable(registry.models["deepseek-flash"])
    assert not prices_editable(registry.models["claude-haiku"])
    assert has_comments(DEMO) and has_comments("a: 1  # c")
    assert not has_comments("a: 'x#y'\n") and not has_comments(None)
    text, patched = render(None, "m", {"tier": "fast"}, {"models": {"m": {"capabilities": {}}}})
    assert not patched and text.startswith("models:")


# --- review findings (anchors, CRLF, float form) ----------------------------


@pytest.mark.parametrize(
    "text",
    [
        # The edited model owns the anchor.
        "models:\n  claude-haiku:\n    capabilities: &shared\n      tier: fast\n"
        "  claude-sonnet:\n    capabilities: *shared\n",
        # The edited model reaches it through an alias.
        "models:\n  claude-sonnet:\n    capabilities: &shared\n      tier: fast\n"
        "  claude-haiku:\n    capabilities: *shared\n",
    ],
)
def test_a_shared_anchor_is_not_edited_for_its_other_users(tmp_path: Path, text: str) -> None:
    path = _seed(tmp_path, "# c\n" + text)
    _edit(tmp_path, "claude-haiku", tier="premium")
    data = yaml.safe_load(path.read_text())
    assert data["models"]["claude-haiku"]["capabilities"]["tier"] == "premium"
    assert data["models"]["claude-sonnet"]["capabilities"]["tier"] == "fast"


def test_crlf_files_keep_crlf(tmp_path: Path) -> None:
    path = _seed(tmp_path)
    path.write_bytes(DEMO.replace("\n", "\r\n").encode())
    result = _edit(tmp_path, "claude-haiku", tier="standard")
    data = path.read_bytes()
    assert result.comments_preserved
    assert b"tier: standard\r\n" in data and b"\n" not in data.replace(b"\r\n", b"")


def test_tiny_prices_are_patched_in_place(tmp_path: Path) -> None:
    path = _seed(tmp_path)
    result = _edit(tmp_path, "deepseek-flash", price_input_per_million=1e-07)
    assert result.comments_preserved and "# Same value" in path.read_text()
    assert _caps(tmp_path, "deepseek-flash").price_input_per_million == 1e-07


# --- critique L5 / L10 (2026-12-07) -------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "# Project capability overrides.\n",  # comments only: the usual fresh file
        "# header\nrouting:\n  fallback_order: [claude-haiku]\n",  # a mapping without models
        "# header\nmodels:\n",  # an empty models key
        "# header\nmodels:\n# keep me too\n",
    ],
)
def test_comments_survive_a_file_without_a_models_block(tmp_path: Path, text: str) -> None:
    """Critique L5: these used to take the safe_dump fallback and drop comments."""
    path = _seed(tmp_path, text)
    result = _edit(tmp_path, "claude-haiku", tier="premium")
    written = path.read_text(encoding="utf-8")
    assert result.changed and result.comments_preserved, written
    assert written.startswith("# ") and all(
        line in written for line in text.splitlines() if line.startswith("#")
    )
    assert _caps(tmp_path, "claude-haiku").tier.value == "premium"


@pytest.mark.parametrize(
    ("raw", "refused"),
    [
        (
            b"models:\n  claude-haiku:\n    capabilities:\n"
            b"      tier: fast\n      tier: standard\n",
            False,
        ),
        (b'"models":\n  "claude-haiku":\n    "capabilities":\n      "tier": fast\n', False),
        (
            b"base: &b\n  tier: fast\nmodels:\n  claude-haiku:\n    capabilities:\n"
            b"      <<: *b\n      cost_level: low\n",
            False,
        ),
        (b"\xef\xbb\xbf# bom\nmodels:\n  claude-haiku:\n    capabilities: {tier: fast}\n", False),
        (b"models: {}\n---\nmodels: {}\n", True),
        (b"# latin-1 \xe9\nmodels: {}\n", True),
    ],
)
def test_writer_pathological_inputs(tmp_path: Path, raw: bytes, refused: bool) -> None:
    """Critique L10: duplicate, quoted and merge keys, a BOM, multi-document and
    non-UTF-8 files: a refusal leaves the bytes identical; otherwise the written
    file parses to exactly the edited value with every other key kept."""
    path = _seed(tmp_path)
    path.write_bytes(raw)
    if refused:
        with pytest.raises(CapabilityEditError):
            _edit(tmp_path, "claude-haiku", tier="premium")
        assert path.read_bytes() == raw
        return
    before = yaml.safe_load(raw.decode("utf-8-sig"))
    _edit(tmp_path, "claude-haiku", tier="premium")
    after = yaml.safe_load(path.read_text(encoding="utf-8-sig"))
    before["models"]["claude-haiku"]["capabilities"]["tier"] = "premium"
    assert after == before
