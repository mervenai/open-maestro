"""Capability override files: loading, error reporting, merging (e3 S2).

Why: ``capabilities.py`` grew past the 800-line limit with the e3 S2 degrade
path; the file-level helpers (parse, shape check, number check, error and its
display path, deep merge) live here and ``capabilities`` re-exports the public
names. Test: tests/test_capabilities.py::TestLoadChecked.
"""

from __future__ import annotations

import logging
import math
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from open_maestro.ui.safe_write import STATE_FILE_MAX_BYTES

logger = logging.getLogger(__name__)


def project_capabilities_path(root: Path | None = None) -> Path:
    """Why/What: the project override file of ``root`` (default: the current
    working directory, which ``load`` reads when no ``project_path`` is given).
    Test: project_capabilities_path(Path("/p")) == Path("/p/.open-maestro/capabilities.yaml")."""
    return (root if root is not None else Path.cwd()) / ".open-maestro" / "capabilities.yaml"


#: Errors a malformed model entry raises from ``ModelCapability.from_dict``.
_ENTRY_ERRORS = (ValueError, TypeError, KeyError, AttributeError)


@dataclass(frozen=True)
class ConfigError:
    """Why: the Admin table and the pickers name a broken capability file
    instead of failing (e3 S2, DN-e3.3).
    What: the file, its 1-based line when the parser knows it, and a redacted
    message. Test: tests/test_capabilities.py::TestLoadChecked.
    """

    file: str
    message: str
    line: int | None = None

    def as_dict(self) -> dict[str, Any]:
        return {"file": self.file, "line": self.line, "message": self.message}


class CapabilityFileError(RuntimeError):
    """Why: a load failure must name the file at fault so callers can degrade
    and say which file to fix. What: ``path``, ``line`` (or None) and
    ``reason`` (the local log and CLI text, which may quote the bad value);
    ``served`` is the reason without file values that :meth:`error` serves
    (V4-01; defaults to ``reason``). A ``RuntimeError`` as before.
    Test: TestLoadChecked."""

    def __init__(
        self, path: str | Path, reason: str, line: int | None = None, *, served: str | None = None
    ) -> None:
        self.path = Path(path)
        self.reason = reason
        self.served = reason if served is None else served
        self.line = line
        super().__init__(f"Failed to load capabilities from {self.path}: {reason}")

    def error(self, root: Path | None = None) -> ConfigError:
        """What: the :class:`ConfigError` to serve: ``file`` shown relative to
        ``root`` (the project) or as ``~/...`` (critique L2; the absolute path
        stays in the log only), the reason redacted."""
        from open_maestro.ui.masking import mask_text

        return ConfigError(
            file=display_path(self.path, root or Path.cwd()),
            message=mask_text(self.served),  # DN-e3.10: redact_text + url_text (V4-01)
            line=self.line,
        )


def display_path(path: Path, root: Path) -> str:
    """Why: a served error must not expose ``/Users/<name>/...`` (critique L2).
    What: ``path`` relative to ``root``, else ``~/...`` under the home
    directory, else as given. Test: (/p/.open-maestro/c.yaml, /p) ->
    ".open-maestro/c.yaml"; ~/.open-maestro/c.yaml -> "~/.open-maestro/c.yaml".
    """
    for base, prefix in ((root, ""), (Path.home(), "~/")):
        for candidate, anchor in ((path, base), (path.resolve(), base.resolve())):
            if candidate.is_relative_to(anchor):
                return prefix + str(candidate.relative_to(anchor))
    return str(path)


#: A quoted literal in an exception message: the value a file held (V4-01).
_QUOTED_RE = re.compile(r"'(?:[^'\\\n]|\\.)*'|\"(?:[^\"\\\n]|\\.)*\"")
#: A ``KeyError`` that names a field the code reads (snake_case), shown as is.
_FIELD_RE = re.compile(r"^[a-z][a-z0-9_]{0,39}$")


def entry_problem(exc: BaseException) -> str:
    """Why: ``Invalid Tier value: '<value>'`` and ``could not convert string to
    float: '<value>'`` quote whatever the file held, which may be a pasted key
    (e3 S6 scan V4-01, MAE-298 AC1).
    What: the message with every quoted literal replaced by ``[REDACTED]``; a
    ``KeyError`` reads ``missing '<field>'`` when the key is a snake_case
    field name, else ``missing [REDACTED]``.
    Test: tests/test_capabilities.py::test_entry_errors_never_quote_the_value.
    """
    from open_maestro.events.redact import REDACTED

    if isinstance(exc, KeyError) and exc.args:
        key = exc.args[0]
        shown = repr(key) if isinstance(key, str) and _FIELD_RE.match(key) else REDACTED
        return f"missing {shown}"
    return _QUOTED_RE.sub(REDACTED, str(exc))


#: ``(path, mtime_ns)`` already logged as invalid: ``load_checked`` runs per
#: request, so a corrupt file is logged once per version (critique L8).
_WARNED: set[tuple[str, int]] = set()


def _warn_once(path: Path) -> None:
    """What: WARNING the first time a file version is found invalid, DEBUG after."""
    try:
        key = (str(path), path.stat().st_mtime_ns)
    except OSError:
        key = (str(path), -1)
    level = logging.DEBUG if key in _WARNED else logging.WARNING
    _WARNED.add(key)
    logger.log(level, "capability file %s is invalid; using the packaged catalogue", path)


def _yaml_reason(exc: yaml.MarkedYAMLError) -> str:
    """What: the parser's problem and position without its ``in "<path>"``
    snippet (critique L2). Test: TestLoadChecked::test_message_has_no_path."""
    parts = [p for p in (exc.context, exc.problem) if p]
    mark = exc.problem_mark or exc.context_mark
    where = f" (line {mark.line + 1}, column {mark.column + 1})" if mark else ""
    return "; ".join(parts) + where


#: A capability file larger than a console state file is not parsed (scan
#: V4-06, critique #9): the 64 KiB bound ``safe_write`` reads and writes under.
MAX_FILE_BYTES = STATE_FILE_MAX_BYTES
TOO_LARGE = "too_large: the file is larger than {limit} bytes and was not read"


def _load_yaml(path: str | Path) -> dict[str, Any]:
    """Why: ``load_checked`` runs per request; a multi-MB file cost seconds each
    time (critique #9). What: the parsed mapping ({} when absent);
    :class:`CapabilityFileError` (``too_large``) past :data:`MAX_FILE_BYTES`,
    on a parse error or an I/O error.
    Test: tests/test_capabilities.py::test_an_oversized_capability_file_is_a_config_error.
    """
    path = Path(path)
    if not path.exists():
        return {}
    try:
        with path.open("rb") as f:
            raw = f.read(MAX_FILE_BYTES + 1)
        if len(raw) > MAX_FILE_BYTES:
            raise CapabilityFileError(path, TOO_LARGE.format(limit=MAX_FILE_BYTES))
        data = yaml.safe_load(raw.decode("utf-8"))
    except CapabilityFileError:
        raise
    except yaml.MarkedYAMLError as exc:
        mark = exc.problem_mark or exc.context_mark
        raise CapabilityFileError(path, _yaml_reason(exc), mark.line + 1 if mark else None) from exc
    except OSError as exc:
        raise CapabilityFileError(path, exc.strerror or type(exc).__name__) from exc
    except Exception as exc:
        raise CapabilityFileError(path, str(exc)) from exc
    return data if data is not None else {}


def _models_section(data: Any, path: Path) -> dict[str, Any]:
    """What: ``data["models"]`` checked to be a mapping of mappings ({} when
    absent); :class:`CapabilityFileError` otherwise."""
    if not isinstance(data, dict):
        raise CapabilityFileError(path, "the file must be a mapping with a 'models' key")
    models = data.get("models") or {}
    if not isinstance(models, dict):
        raise CapabilityFileError(path, "'models' must be a mapping of model ids")
    for model_id, entry in models.items():
        if not isinstance(entry, dict):
            raise CapabilityFileError(path, f"model {model_id!r} must be a mapping")
    return models


#: Capability numbers the router sorts or prices by: finite and >= 0 (M3).
_NUMBERS = ("relative_cost", "price_input_per_million", "price_output_per_million")


def _line_of(path: Path, keys: tuple[str, ...]) -> int | None:
    """What: the 1-based line of the value at ``keys`` in ``path`` (None when
    the file cannot be composed or has no such key)."""
    try:
        node = yaml.compose(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return None
    for key in keys:
        if not isinstance(node, yaml.MappingNode):
            return None
        node = next((v for k, v in node.value if getattr(k, "value", None) == key), None)
        if node is None:
            return None
    return node.start_mark.line + 1


def _deep_merge_models(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Merge user model definitions over defaults.

    Aliases and identifiers are replaced outright; capabilities are merged
    field-by-field so users can override a single flag without restating the
    whole model.
    """
    result: dict[str, Any] = {}
    # Preserve insertion order: base entries first, then new override entries.
    for key in base:
        if key in override:
            merged = dict(base[key])
            user = dict(override[key])
            for field_name, value in user.items():
                if field_name == "capabilities" and isinstance(value, dict):
                    merged["capabilities"] = {
                        **(merged.get("capabilities") or {}),
                        **value,
                    }
                else:
                    merged[field_name] = value
            result[key] = merged
        else:
            result[key] = dict(base[key])
    for key in override:
        if key not in base:
            result[key] = dict(override[key])
    return result


def merge_checked(
    merged: dict[str, Any],
    data: Any,
    path: Path,
    build: Callable[[str, dict[str, Any]], Any],
    *,
    locate: bool = True,
) -> dict[str, Any]:
    """What: ``merged`` with ``path``'s models merged on top; every entry the
    file touches must still build, with a finite, non-negative
    ``relative_cost`` and prices (critique M3: ``.nan`` broke router order),
    else :class:`CapabilityFileError` names it (and, when ``locate``, the
    line of the bad number in ``path``). ``build(model_id, entry)`` is
    ``ModelCapability.from_dict`` (injected: this module is imported by it)."""
    section = _models_section(data, path)
    result = _deep_merge_models(merged, section)
    for model_id in section:
        try:
            caps = build(model_id, result[model_id]).capabilities
        except _ENTRY_ERRORS as exc:
            served = f"model {model_id!r}: {entry_problem(exc)}"
            raise CapabilityFileError(path, f"model {model_id!r}: {exc}", served=served) from exc
        for name in _NUMBERS:
            value = getattr(caps, name)
            if value is not None and not (math.isfinite(value) and value >= 0):
                line = (
                    _line_of(path, ("models", model_id, "capabilities", name)) if locate else None
                )
                reason = f"model {model_id!r}: {name} must be a finite number >= 0"
                raise CapabilityFileError(path, reason, line)
    return result
