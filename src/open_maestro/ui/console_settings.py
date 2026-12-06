"""Console settings: the persisted default model (e3 S1, MAE-290, DN-e3.1).

S0 (MAE-288) created this module and calls :func:`initial_default` from
``ui/bootstrap.py``, so S1 never edits the bootstrap. The default lives in
``<project>/.open-maestro/console.yaml``::

    version: 1
    default_model: claude-haiku   # a catalogue id; the key is absent when cleared

It is a **pin** with the semantics of ``--model``: it binds every chain step,
critic and swarm worker and bypasses the router's cost ceiling, prefer-local
and quota skipping (``turns/service.py:420-428,620``). Only catalogue ids are
accepted (aliases are ambiguous: ``fast`` names two models). ``--model`` wins
over the file. Writes go through ``ui/safe_write.py`` (DN-e3.3 writer rules).
"""

from __future__ import annotations

import argparse
import logging
from pathlib import Path
from typing import Any, Literal, NamedTuple

import yaml

from open_maestro.config.capabilities import CapabilityRegistry
from open_maestro.project_state import STATE_DIRNAME
from open_maestro.runtime.factory import runtime_for_model
from open_maestro.runtime.scripted import RUNTIME_NAME as SCRIPTED_RUNTIME
from open_maestro.ui.contract import ECHO_MAX_CHARS
from open_maestro.ui.safe_write import (
    UnconditionalWrite,
    WriteResult,
    read_state_file,
    write_state_file,
)

logger = logging.getLogger(__name__)

#: Where the console's default model came from: ``--model`` (``cli``), the
#: project's ``console.yaml`` (``file``) or nowhere (``none``).
SettingsSource = Literal["cli", "file", "none"]
SOURCE_CLI: SettingsSource = "cli"
SOURCE_FILE: SettingsSource = "file"
SOURCE_NONE: SettingsSource = "none"

CONSOLE_FILE = "console.yaml"
#: The project-relative path shown to the operator (GET ``file``).
CONSOLE_FILE_LABEL = f"{STATE_DIRNAME}/{CONSOLE_FILE}"
SCHEMA_VERSION = 1
VERSION_KEY = "version"
DEFAULT_MODEL_KEY = "default_model"

# Refusal codes (DN-e3.1). ``unknown_pin`` is the launch routes' code.
UNKNOWN_PIN = "unknown_pin"
USE_MODEL_ID = "use_model_id"
MODEL_NOT_ON_RUNTIME = "model_not_on_runtime"
PINNED_BY_FLAG = "pinned_by_flag"


class PinRefusal(NamedTuple):
    """Why: the route maps one refusal to one 422 without knowing the rules.
    What: ``code``, an operator sentence and extra envelope keys.
    Test: validate_default("fast", None, demo=False).code == "use_model_id".
    """

    code: str
    detail: str
    extra: dict[str, str]


def settings_path(project_root: Path) -> Path:
    """Why/What: ``<root>/.open-maestro/console.yaml``, the one file S1 writes.
    Test: settings_path(Path("/p")) == Path("/p/.open-maestro/console.yaml")."""
    return project_root / STATE_DIRNAME / CONSOLE_FILE


def _parse(data: bytes | None) -> dict[str, Any]:
    """What: the file's mapping; ``{}`` when absent, empty, unparsable or not a
    mapping (a warning is logged for the last two, so start-up never fails on
    a hand-edited file)."""
    if not data:
        return {}
    try:
        loaded = yaml.safe_load(data)
    except yaml.YAMLError:
        logger.warning("%s is not valid YAML; ignoring it", CONSOLE_FILE_LABEL)
        return {}
    if loaded is None:
        return {}
    if not isinstance(loaded, dict):
        logger.warning("%s is not a mapping; ignoring it", CONSOLE_FILE_LABEL)
        return {}
    return loaded


def saved_default(data: bytes | None) -> str | None:
    """Why: start-up and GET read the same key the same way.
    What: ``default_model`` of the file's bytes when it is a non-empty string,
    else None. Test: saved_default(b"default_model: claude-haiku\\n") == "claude-haiku";
    saved_default(b"default_model: 3\\n") is None; saved_default(None) is None.
    """
    value = _parse(data).get(DEFAULT_MODEL_KEY)
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        logger.warning("%s: default_model is not a model id; ignoring it", CONSOLE_FILE_LABEL)
        return None
    return value.strip()


def read_settings(project_root: Path) -> tuple[str | None, str]:
    """Why: GET answers the saved default and the etag a PATCH must send back.
    What: ``(saved default model or None, sha256 etag of the file's bytes)``;
    a missing file has the etag of ``b""``.
    Test: tests/test_console_settings.py::test_read_settings_of_a_missing_file.
    """
    data, etag = read_state_file(settings_path(project_root))
    return saved_default(data), etag


def initial_default(
    args: argparse.Namespace, project_root: Path
) -> tuple[str | None, SettingsSource]:
    """Why: the console's default model is read once at start-up (DN-e3.1);
    a console spawned from the Projects picker gets no ``--model`` and must
    still use the project's saved default.
    What: ``(model, source)``: ``--model`` wins with ``cli``; else the saved
    ``console.yaml`` default with ``file``; else ``(None, "none")``. An
    unreadable file, or a saved value the PATCH would refuse (an alias, a
    typo, a model the console's ``--runtime`` cannot serve: a hand edit), is
    ignored with a warning: it never fails start-up and never becomes a pin.
    Test: tests/test_console_settings.py (flag wins, file, none, restart twice).
    """
    model = getattr(args, "model", None)
    if model:
        return model, SOURCE_CLI
    try:
        saved, _etag = read_settings(project_root)
    except OSError:
        logger.warning("could not read %s; no saved default", CONSOLE_FILE_LABEL, exc_info=True)
        return None, SOURCE_NONE
    if saved is None:
        return None, SOURCE_NONE
    runtime = getattr(args, "runtime", None)
    refused = validate_default(saved, runtime, demo=bool(getattr(args, "demo", False)))
    if refused is not None:
        logger.warning("%s: ignoring default_model (%s)", CONSOLE_FILE_LABEL, refused.code)
        return None, SOURCE_NONE
    return saved, SOURCE_FILE


def current_source(cli_source: SettingsSource, model: str | None) -> SettingsSource:
    """Why: a PATCH assigns only ``ctx.default_model`` (one atomic assignment,
    DN-e3.1), so the source is derived rather than stored twice.
    What: ``cli`` when the console was started with ``--model``; else ``file``
    when a default is set, ``none`` when not.
    Test: current_source("cli", "x") == "cli"; ("none", "x") == "file"; ("file", None) == "none".
    """
    if cli_source == SOURCE_CLI:
        return SOURCE_CLI
    return SOURCE_FILE if model else SOURCE_NONE


def validate_default(
    model: str | None, console_runtime: str | None, *, demo: bool
) -> PinRefusal | None:
    """Why: a saved default pins every step, so a value the catalogue does not
    name, or an ambiguous alias, must be refused before it is written.
    What: None for ``None`` (clear) or a catalogue id the console can serve;
    ``use_model_id`` for an alias, a runtime identifier or vendor shorthand
    (``extra.model_id`` names the catalogue id when one entry matches);
    ``unknown_pin`` for anything else; ``model_not_on_runtime`` when the
    console was started with ``--runtime`` and that runtime cannot serve the
    model, skipped on the demo or a scripted console (the script serves any
    model, critique #1).
    Test: tests/test_console_settings.py::test_validate_default_*.
    """
    if model is None:
        return None
    registry = CapabilityRegistry.load()
    entry = registry.models.get(model)
    if entry is None:
        return _not_an_id(registry, model)
    if demo or console_runtime in (None, SCRIPTED_RUNTIME):
        return None
    if not entry.supports_runtime(console_runtime):
        return PinRefusal(
            MODEL_NOT_ON_RUNTIME,
            f"This console was started with --runtime {console_runtime}, "
            f"which cannot serve {model}.",
            {"model": model, "runtime": console_runtime},
        )
    return None


def _not_an_id(registry: CapabilityRegistry, model: str) -> PinRefusal:
    """What: ``use_model_id`` when ``model`` resolves to a catalogue entry
    some other way (alias, per-runtime identifier, vendor shorthand), else
    ``unknown_pin``."""
    shown = {"model": model[:ECHO_MAX_CHARS]}  # echoed once, cut, never in ``detail``
    matches = {m.id for m in registry.models_for_alias(model)}
    matches |= {entry.id for entry in registry.list_models() if model in entry.identifiers.values()}
    if matches or runtime_for_model(model) is not None:
        if len(matches) == 1:
            shown["model_id"] = next(iter(matches))
        return PinRefusal(
            USE_MODEL_ID,
            "That is an alias or a runtime identifier; choose a model id from the catalogue.",
            shown,
        )
    return PinRefusal(UNKNOWN_PIN, "Unknown model; choose one from the catalogue.", shown)


def render_settings(current: bytes | None, model: str | None) -> bytes:
    """Why: a save changes one key and keeps anything else a person wrote.
    What: the YAML for ``current``'s mapping with ``version`` set and
    ``default_model`` set to ``model`` (removed when None).
    Test: render_settings(None, "m") parses to {"version": 1, "default_model": "m"};
    render_settings(that, None) parses to {"version": 1}.
    """
    data = {k: v for k, v in _parse(current).items() if k != DEFAULT_MODEL_KEY}
    data[VERSION_KEY] = SCHEMA_VERSION
    if model is not None:
        data[DEFAULT_MODEL_KEY] = model
    return yaml.safe_dump(data, sort_keys=False).encode("utf-8")


def save_default(
    project_root: Path,
    model: str | None,
    *,
    expected_etag: str | UnconditionalWrite,
    confirm_tracked: bool = False,
) -> WriteResult:
    """Why: the only writer of ``console.yaml`` (DN-e3.1, DN-e3.3).
    What: renders the file with ``default_model`` = ``model`` and writes it
    through :func:`~open_maestro.ui.safe_write.write_state_file` (gitignore
    first, drift check against ``expected_etag``, backups, atomic replace).
    Raises a ``WriteRefusedError`` subclass with the file unchanged.
    Test: tests/test_console_settings.py::test_save_then_restart_twice.
    """
    path = settings_path(project_root)
    current, _etag = read_state_file(path)
    return write_state_file(
        path,
        render_settings(current, model),
        state_dir=path.parent,
        expected_etag=expected_etag,
        confirm_tracked=confirm_tracked,
    )
