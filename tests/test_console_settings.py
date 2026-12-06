"""``ui/console_settings.py``: load and save ``.open-maestro/console.yaml`` (e3 S1, MAE-290).

DN-e3.1: the console's default model is a pin persisted per project; ``--model``
wins (source ``cli``), else the file (``file``), else nothing (``none``). Only
catalogue ids are accepted; ``model_not_on_runtime`` is skipped on the demo and
on a scripted console.
"""

from __future__ import annotations

import argparse
import logging
import subprocess
from pathlib import Path

import pytest
import yaml

from open_maestro.config.capabilities import CapabilityRegistry
from open_maestro.config.capability_files import display_path
from open_maestro.ui.console_settings import (
    MODEL_NOT_ON_RUNTIME,
    UNKNOWN_PIN,
    USE_MODEL_ID,
    CatalogueError,
    current_source,
    initial_default,
    read_settings,
    render_settings,
    save_default,
    saved_default,
    settings_path,
    validate_default,
    validated_default,
)
from open_maestro.ui.safe_write import UNCONDITIONAL, DriftError, etag_of

NO_FLAG = argparse.Namespace(model=None)


def _write(root: Path, text: str) -> Path:
    path = settings_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_settings_path_is_under_the_state_dir(tmp_path: Path) -> None:
    assert settings_path(tmp_path) == tmp_path / ".open-maestro" / "console.yaml"


def test_read_settings_of_a_missing_file(tmp_path: Path) -> None:
    """What: no file -> no default and the etag of empty bytes."""
    assert read_settings(tmp_path) == (None, "missing", etag_of(None), None)


def test_the_flag_wins_over_the_file(tmp_path: Path) -> None:
    """MAE-290 AC3: ``--model`` wins and the source says so."""
    _write(tmp_path, "default_model: claude-haiku\n")
    flagged = argparse.Namespace(model="claude-sonnet")
    assert initial_default(flagged, tmp_path) == ("claude-sonnet", "cli")
    assert initial_default(NO_FLAG, tmp_path) == ("claude-haiku", "file")
    assert initial_default(argparse.Namespace(), tmp_path) == ("claude-haiku", "file")


def test_no_file_and_no_flag_is_none(tmp_path: Path) -> None:
    assert initial_default(NO_FLAG, tmp_path) == (None, "none")


@pytest.mark.parametrize(
    "text",
    [
        "default_model: [unclosed\n",  # not YAML
        "- a list\n",  # not a mapping
        "default_model: 3\n",  # not a string
        "default_model: '  '\n",  # blank
        "version: 1\n",  # cleared
        "",  # empty
    ],
)
def test_an_unusable_file_is_ignored_at_start(tmp_path: Path, text: str) -> None:
    """Why: a hand-edited file must never stop the console from starting."""
    _write(tmp_path, text)
    assert initial_default(NO_FLAG, tmp_path) == (None, "none")


@pytest.mark.parametrize(
    ("saved", "args"),
    [
        ("fast", NO_FLAG),  # an alias: ambiguous
        ("no-such-model", NO_FLAG),  # a typo
        ("claude-haiku", argparse.Namespace(model=None, runtime="openai-sdk")),
    ],
)
def test_a_value_the_patch_would_refuse_is_ignored_at_start(
    tmp_path: Path, saved: str, args: argparse.Namespace
) -> None:
    """Why: a hand edit must not become a pin the PATCH would have refused."""
    _write(tmp_path, f"default_model: {saved}\n")
    assert initial_default(args, tmp_path) == (None, "none")


def test_the_runtime_check_is_skipped_at_start_on_demo_and_scripted(tmp_path: Path) -> None:
    _write(tmp_path, "default_model: claude-haiku\n")
    scripted = argparse.Namespace(model=None, runtime="scripted")
    demo = argparse.Namespace(model=None, runtime="openai-sdk", demo=True)
    assert initial_default(scripted, tmp_path) == ("claude-haiku", "file")
    assert initial_default(demo, tmp_path) == ("claude-haiku", "file")


def test_an_unreadable_file_is_ignored_at_start(tmp_path: Path) -> None:
    settings_path(tmp_path).mkdir(parents=True)  # a directory: read fails
    assert initial_default(NO_FLAG, tmp_path) == (None, "none")


def test_saved_default_strips_and_reads_only_the_key() -> None:
    assert saved_default(b"default_model: ' claude-haiku '\nother: 1\n") == "claude-haiku"
    assert saved_default(None) is None


def test_current_source_is_derived_from_the_model() -> None:
    assert current_source("cli", "x") == "cli"
    assert current_source("cli", None) == "cli"
    assert current_source("none", "x") == "file"
    assert current_source("file", None) == "none"


def test_render_keeps_other_keys_and_clear_removes_the_key() -> None:
    first = render_settings(None, "claude-haiku")
    assert yaml.safe_load(first) == {"version": 1, "default_model": "claude-haiku"}
    hand = b"note: keep me\ndefault_model: claude-sonnet\n"
    assert yaml.safe_load(render_settings(hand, "claude-haiku")) == {
        "note": "keep me",
        "version": 1,
        "default_model": "claude-haiku",
    }
    assert yaml.safe_load(render_settings(first, None)) == {"version": 1}


def test_save_then_restart_twice(tmp_path: Path) -> None:
    """MAE-290 AC2 (X-1b in-process): the saved default is read by every later
    start, the state dir is self-ignoring, and a picker-spawned console (no
    ``--model``) uses it too."""
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    result = save_default(tmp_path, "claude-haiku", expected_etag=etag_of(None))
    assert result.changed
    path = settings_path(tmp_path)
    assert yaml.safe_load(path.read_text(encoding="utf-8"))["default_model"] == "claude-haiku"
    assert (tmp_path / ".open-maestro" / ".gitignore").is_file()
    for _restart in range(2):
        assert initial_default(NO_FLAG, tmp_path) == ("claude-haiku", "file")
    assert read_settings(tmp_path)[:3] == ("claude-haiku", "ok", result.etag)


def test_save_refuses_a_stale_etag_and_leaves_the_file(tmp_path: Path) -> None:
    save_default(tmp_path, "claude-haiku", expected_etag=UNCONDITIONAL)
    before = settings_path(tmp_path).read_bytes()
    with pytest.raises(DriftError):
        save_default(tmp_path, "claude-sonnet", expected_etag=etag_of(b"old"))
    assert settings_path(tmp_path).read_bytes() == before


def test_clear_removes_the_key(tmp_path: Path) -> None:
    first = save_default(tmp_path, "claude-haiku", expected_etag=UNCONDITIONAL)
    save_default(tmp_path, None, expected_etag=first.etag)
    assert yaml.safe_load(settings_path(tmp_path).read_text(encoding="utf-8")) == {"version": 1}
    assert initial_default(NO_FLAG, tmp_path) == (None, "none")


def test_validate_default_accepts_a_catalogue_id_and_null() -> None:
    assert validate_default("claude-haiku", None, demo=False) is None
    assert validate_default(None, "openai-sdk", demo=False) is None
    assert validate_default("claude-haiku", "claude-cli", demo=False) is None


@pytest.mark.parametrize(
    ("value", "model_id"),
    [
        ("claude-haiku-4-5-20251001", "claude-haiku"),  # a runtime identifier
        ("claude-opus", "claude-opus-5-5"),  # an alias with one model
        ("fast", None),  # an alias with several models: no suggestion
    ],
)
def test_validate_default_refuses_aliases_and_identifiers(value: str, model_id: str | None) -> None:
    """DN-e3.1: aliases are ambiguous (``fast`` names several models)."""
    refusal = validate_default(value, None, demo=False)
    assert refusal is not None and refusal.code == USE_MODEL_ID
    assert refusal.extra.get("model_id") == model_id


def test_validate_default_refuses_an_unknown_model() -> None:
    refusal = validate_default("no-such-model", None, demo=False)
    assert refusal is not None and refusal.code == UNKNOWN_PIN


def test_validate_default_model_not_on_runtime_and_its_skips() -> None:
    """Critique #1: the check is skipped on the demo and on a scripted console."""
    refusal = validate_default("claude-haiku", "openai-sdk", demo=False)
    assert refusal is not None and refusal.code == MODEL_NOT_ON_RUNTIME
    assert refusal.extra == {"model": "claude-haiku", "runtime": "openai-sdk"}
    assert validate_default("claude-haiku", "openai-sdk", demo=True) is None
    assert validate_default("claude-haiku", "scripted", demo=False) is None


@pytest.mark.parametrize(
    ("text", "state"),
    [
        ("default_model: [unclosed\n", "invalid"),
        ("- a list\n", "invalid"),
        ("default_model: 3\n", "ok"),  # a mapping; the value is ignored
        ("", "ok"),
    ],
)
def test_read_settings_reports_the_file_state(tmp_path: Path, text: str, state: str) -> None:
    """Critique #4: an unusable file is ``invalid`` so a save can ask first."""
    _write(tmp_path, text)
    assert read_settings(tmp_path).state == state


def test_a_bad_file_is_warned_about_once_per_content(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Critique #11: a GET per poll must not log the same warning each time."""
    _write(tmp_path, "- warned once\n")
    with caplog.at_level(logging.WARNING, logger="open_maestro.ui.console_settings"):
        for _ in range(3):
            read_settings(tmp_path)
        _write(tmp_path, "- warned once more\n")
        read_settings(tmp_path)
    assert [r.getMessage() for r in caplog.records] == [
        ".open-maestro/console.yaml is not a mapping; ignoring it"
    ] * 2


@pytest.fixture
def corrupt_catalogue(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Why/What: a ``capabilities.yaml`` the loader cannot parse (HIGH-1). Test: fixture."""
    bad = tmp_path / "catalogue" / "capabilities.yaml"
    bad.parent.mkdir()
    bad.write_text("{{\n", encoding="utf-8")
    monkeypatch.setenv("OPEN_MAESTRO_CAPABILITIES", str(bad))
    return bad


def test_a_corrupt_catalogue_never_stops_start_up(
    tmp_path: Path, corrupt_catalogue: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Critique HIGH-1: a saved default plus a corrupt catalogue used to raise
    at start-up; now the default is ignored with one warning naming the file."""
    _write(tmp_path, "default_model: claude-haiku\n")
    shown = display_path(corrupt_catalogue, Path.cwd())  # e3 S2: never an absolute home path
    with caplog.at_level(logging.WARNING, logger="open_maestro.ui.console_settings"):
        assert initial_default(NO_FLAG, tmp_path) == (None, "none")
    assert [r.getMessage() for r in caplog.records if r.name.endswith("console_settings")] == [
        f"{shown} could not be loaded; ignoring default_model in .open-maestro/console.yaml"
    ]
    with pytest.raises(CatalogueError) as refused:
        validate_default("claude-haiku", None, demo=False)
    assert refused.value.file == shown
    assert validate_default(None, None, demo=False) is None  # clearing needs no catalogue


def test_validate_default_takes_an_injected_registry() -> None:
    """Critique HIGH-1/#8: S2 passes its checked catalogue without editing S1 logic."""
    empty = CapabilityRegistry({})
    assert validate_default("claude-haiku", None, demo=False, registry=empty) is not None
    assert validated_default("claude-haiku", None, demo=False, registry=empty) is None
    assert validated_default("claude-haiku", None, demo=False) == "claude-haiku"
    assert validated_default("fast", None, demo=False) is None


def test_start_up_logs_the_saved_default_it_applies(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Critique #13: a (possibly committed) console.yaml pin is never silent."""
    _write(tmp_path, "default_model: claude-haiku\n")
    with caplog.at_level(logging.INFO, logger="open_maestro.ui.console_settings"):
        initial_default(NO_FLAG, tmp_path)
    assert "default model claude-haiku from .open-maestro/console.yaml (pins every step)" in [
        r.getMessage() for r in caplog.records
    ]
