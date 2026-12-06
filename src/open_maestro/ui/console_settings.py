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

A save rewrites the file with ``yaml.safe_dump``: other keys are kept, YAML
comments are not (PyYAML drops them); the first write's ``console.yaml.bak``
keeps the original. A file that is not valid YAML or not a mapping is
``file_state: invalid`` and is replaced only on an explicit ``confirm_replace``.
"""

from __future__ import annotations

import argparse
import logging
from pathlib import Path
from typing import Any, Literal, NamedTuple

import yaml

from open_maestro.config.capabilities import CapabilityRegistry, project_capabilities_path
from open_maestro.project_state import STATE_DIRNAME
from open_maestro.runtime.factory import runtime_for_model
from open_maestro.runtime.scripted import RUNTIME_NAME as SCRIPTED_RUNTIME
from open_maestro.ui.contract import ECHO_MAX_CHARS
from open_maestro.ui.safe_write import (
    UnconditionalWrite,
    WriteRefusedError,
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

#: What the file on disk is: ``ok`` (a mapping), ``invalid`` (not YAML or not
#: a mapping: ignored, and replaced only on ``confirm_replace``) or ``missing``.
FileState = Literal["ok", "invalid", "missing"]
FILE_OK: FileState = "ok"
FILE_INVALID: FileState = "invalid"
FILE_MISSING: FileState = "missing"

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
CONFIG_ERROR = "config_error"
STALE_FILE = "stale_file"
INVALID_FILE = "invalid_file"

#: Etags already warned about, so a GET per second logs a bad file once (critique #11).
_warned: set[str] = set()
_WARNED_MAX = 64


class CatalogueError(Exception):
    """Why: a corrupt ``capabilities.yaml`` must neither stop start-up nor turn
    a PATCH into a 500 (critique HIGH-1); callers map it once.
    What: the catalogue could not be loaded; ``file`` names the file (never
    its content). Test: tests/test_console_settings.py::test_a_corrupt_catalogue_*.
    """

    def __init__(self, file: str) -> None:
        self.file = file
        super().__init__(f"{file} could not be loaded")


class SettingsFile(NamedTuple):
    """``console.yaml`` as read: the saved ``default_model`` (unvalidated,
    stripped; None when absent or unusable), its :data:`FileState`, the sha256
    etag and the raw bytes (None when missing)."""

    saved: str | None
    state: FileState
    etag: str
    data: bytes | None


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


def _warn_once(etag: str, message: str) -> None:
    """What: logs ``message`` (a fixed sentence, no file content) once per etag."""
    if etag not in _warned:
        if len(_warned) >= _WARNED_MAX:  # bounded: a long-lived console sees many edits
            _warned.clear()
        _warned.add(etag)
        logger.warning(message, CONSOLE_FILE_LABEL)


def _parse(data: bytes | None) -> tuple[dict[str, Any], FileState, str | None]:
    """What: ``(mapping, state, problem)``: ``{}`` when absent, empty,
    unparsable or not a mapping; ``problem`` is the warning to log for the
    last two (the caller logs it once per etag)."""
    if data is None:
        return {}, FILE_MISSING, None
    try:
        loaded = yaml.safe_load(data) if data else None
    except yaml.YAMLError:
        return {}, FILE_INVALID, "%s is not valid YAML; ignoring it"
    if loaded is None:
        return {}, FILE_OK, None
    if not isinstance(loaded, dict):
        return {}, FILE_INVALID, "%s is not a mapping; ignoring it"
    return loaded, FILE_OK, None


def _saved(mapping: dict[str, Any]) -> tuple[str | None, str | None]:
    """What: ``(default_model stripped, or None; the warning when unusable)``."""
    value = mapping.get(DEFAULT_MODEL_KEY)
    if value is None:
        return None, None
    if not isinstance(value, str) or not value.strip():
        return None, "%s: default_model is not a model id; ignoring it"
    return value.strip(), None


def saved_default(data: bytes | None) -> str | None:
    """Why: start-up and GET read the same key the same way.
    What: ``default_model`` of the file's bytes when it is a non-empty string,
    else None. Test: saved_default(b"default_model: claude-haiku\\n") == "claude-haiku";
    saved_default(b"default_model: 3\\n") is None; saved_default(None) is None.
    """
    return _saved(_parse(data)[0])[0]


def read_settings(project_root: Path) -> SettingsFile:
    """Why: GET answers the saved default, the file's state and the etag a
    PATCH must send back; start-up reads the same way.
    What: a :class:`SettingsFile` (a missing file has the etag of ``b""``); a
    bad file is warned about once per etag. Raises the reader's
    ``WriteRefusedError`` (a link, a directory or FIFO, an oversized file).
    Test: tests/test_console_settings.py::test_read_settings_of_a_missing_file.
    """
    data, etag = read_state_file(settings_path(project_root))
    mapping, state, problem = _parse(data)
    saved, bad_value = _saved(mapping)
    if problem or bad_value:
        _warn_once(etag, problem or bad_value or "")
    return SettingsFile(saved, state, etag, data)


def load_registry(project_root: Path | None = None) -> CapabilityRegistry:
    """Why: one place turns a corrupt catalogue into :class:`CatalogueError`;
    e3 S2 (critique M5): the console's own project file is the one checked,
    through the same ``load_checked`` as Launch and Admin > Models.
    What: the checked registry for ``project_root`` (the working directory when
    None); ``CatalogueError(file)`` when an override file is invalid.
    Test: tests/test_ui_admin_models.py::test_default_model_patch_on_a_corrupt_file_is_config_error.
    """
    registry, error = CapabilityRegistry.load_checked(
        project_path=project_capabilities_path(project_root)
    )
    if error is not None:
        raise CatalogueError(error.file)
    return registry


def derived_runtime(model: str | None) -> str | None:
    """Why: the card must render (GET 200) with a corrupt catalogue (HIGH-1).
    What: ``runtime_for_model(model)``; None for None or when the catalogue
    cannot be loaded. Test: derived_runtime("claude-haiku") == "claude-cli".
    """
    if not model:
        return None
    try:
        return runtime_for_model(model)
    except Exception:  # the loader's RuntimeError/ValueError; logged by start-up and PATCH
        return None


def validated_default(
    saved: str | None,
    console_runtime: str | None,
    *,
    demo: bool,
    registry: CapabilityRegistry | None = None,
) -> str | None:
    """Why: start-up and the GET ``stale`` flag must agree on which saved
    value would become the pin (critique HIGH-2 compares validated values only).
    What: ``saved`` when :func:`validate_default` accepts it, else None.
    Raises :class:`CatalogueError`. Test: ("fast", None, demo=False) -> None.
    """
    if saved is None or validate_default(saved, console_runtime, demo=demo, registry=registry):
        return None
    return saved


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
    A catalogue that cannot be loaded (a corrupt ``capabilities.yaml``,
    critique HIGH-1) is warned about once and the saved default ignored.
    Test: tests/test_console_settings.py (flag wins, file, none, restart twice,
    corrupt catalogue).
    """
    model = getattr(args, "model", None)
    if model:
        return model, SOURCE_CLI
    try:
        saved = read_settings(project_root).saved
    except (OSError, WriteRefusedError) as exc:
        logger.warning("could not read %s (%s); no saved default", CONSOLE_FILE_LABEL, exc)
        return None, SOURCE_NONE
    if saved is None:
        return None, SOURCE_NONE
    runtime = getattr(args, "runtime", None)
    try:
        refused = validate_default(
            saved,
            runtime,
            demo=bool(getattr(args, "demo", False)),
            registry=load_registry(project_root),
        )
    except CatalogueError as exc:
        logger.warning(
            "%s could not be loaded; ignoring default_model in %s", exc.file, CONSOLE_FILE_LABEL
        )
        return None, SOURCE_NONE
    if refused is not None:
        logger.warning("%s: ignoring default_model (%s)", CONSOLE_FILE_LABEL, refused.code)
        return None, SOURCE_NONE
    # Critique #13: a committed console.yaml can pin a cloned project; say so.
    logger.info("default model %s from %s (pins every step)", saved, CONSOLE_FILE_LABEL)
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
    model: str | None,
    console_runtime: str | None,
    *,
    demo: bool,
    registry: CapabilityRegistry | None = None,
) -> PinRefusal | None:
    """Why: a saved default pins every step, so a value the catalogue does not
    name, or an ambiguous alias, must be refused before it is written.
    What: None for ``None`` (clear) or a catalogue id the console can serve;
    ``use_model_id`` for an alias, a runtime identifier or vendor shorthand
    (``extra.model_id`` names the catalogue id when one entry matches);
    ``unknown_pin`` for anything else; ``model_not_on_runtime`` when the
    console was started with ``--runtime`` and that runtime cannot serve the
    model, skipped on the demo or a scripted console (the script serves any
    model, critique #1). ``registry`` is injectable (S2 passes its checked
    catalogue); by default :func:`load_registry`, which raises
    :class:`CatalogueError` for a corrupt ``capabilities.yaml``.
    Test: tests/test_console_settings.py::test_validate_default_*.
    """
    if model is None:
        return None
    registry = registry if registry is not None else load_registry()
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
    data = {k: v for k, v in _parse(current)[0].items() if k != DEFAULT_MODEL_KEY}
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
