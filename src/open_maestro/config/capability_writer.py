"""Safe edits of the project ``.open-maestro/capabilities.yaml`` (e3 S2, MAE-292, DN-e3.3).

Admin > Models edits five fields of an existing model: ``relative_cost`` (the
router's primary sort key, "Routing order"), ``tier`` and ``cost_level``
(floors, ceiling, score) and, on rows an openai-sdk runtime serves, the two
prices (claude-cli and kimi-cli report their own cost). Identifiers, aliases,
endpoints, new models, ``routing`` and the home file are never written.

One edit: the If-Match tag (``428`` without it) -> the model must be in the
merged registry (``404 unknown_model``) -> per-field checks
(``422 field_not_editable`` / ``422 invalid_capability {field}``) -> the file
must still be the one read (``409 drift``) -> the candidate file is validated
in memory as the project file (``CapabilityRegistry.load(project_override=)``)
-> ``ui.safe_write.write_state_file`` (gitignore, tracked-by-git, symlinks,
backups, lock, atomic replace). An invalid override file anywhere is
``422 config_error``: fix it by hand first.

Comments: PyYAML (the repo's only YAML library) drops comments on a dump, so
the writer edits the text in place where it can (replace an existing scalar,
or insert the missing keys under the deepest existing block mapping), checks
the result parses to exactly the candidate, and only otherwise rewrites the
file with ``yaml.safe_dump``. ``comments_preserved`` says which happened; the
first ``capabilities.yaml.bak`` keeps the original either way.
"""

from __future__ import annotations

import copy
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from open_maestro.config.capabilities import (
    CapabilityFileError,
    CapabilityRegistry,
    CostLevel,
    ModelCapability,
    Tier,
    project_capabilities_path,
)
from open_maestro.ui.safe_write import (
    DriftError,
    read_state_file,
    require_if_match,
    write_state_file,
)

INVALID_CAPABILITY = "invalid_capability"
FIELD_NOT_EDITABLE = "field_not_editable"
UNKNOWN_MODEL = "unknown_model"
CONFIG_ERROR = "config_error"

RELATIVE_COST = "relative_cost"
TIER = "tier"
COST_LEVEL = "cost_level"
PRICE_FIELDS = ("price_input_per_million", "price_output_per_million")
#: Every field the editor may write, in the order the file lists them.
EDITABLE_FIELDS = (RELATIVE_COST, TIER, COST_LEVEL, *PRICE_FIELDS)
#: The runtime whose cost estimates use the catalogue prices (``openai_sdk.py``).
PRICED_RUNTIME = "openai-sdk"
MAX_RELATIVE_COST = 1000.0
MAX_PRICE = 10000.0

_PLAIN_KEY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_COMMENT_RE = re.compile(r"(^|\s)#")
_INDENT = 2


class CapabilityEditError(Exception):
    """Why: a refused edit reaches the browser as a stable code and status.
    What: ``code``, ``http_status``, ``detail`` and the offending ``field`` (or None).
    Test: tests/test_capability_writer.py.
    """

    def __init__(self, code: str, http_status: int, detail: str, field: str | None = None):
        super().__init__(detail)
        self.code = code
        self.http_status = http_status
        self.detail = detail
        self.field = field


@dataclass(frozen=True)
class EditResult:
    """The file's etag after the edit, whether bytes changed, whether comments survived."""

    etag: str
    changed: bool
    comments_preserved: bool


def prices_editable(model: ModelCapability) -> bool:
    """Why: only openai-sdk estimates cost from the catalogue price (DN-e3.3).
    What: True when an openai-sdk runtime serves ``model``.
    Test: deepseek-flash -> True; claude-haiku -> False."""
    return PRICED_RUNTIME in model.identifiers


def has_comments(text: str | None) -> bool:
    """Why: the edit sheet warns before a rewrite could drop comments (OQ-e3-4).
    What: True when a line holds a ``#`` at its start or after whitespace (a
    YAML comment; a ``#`` inside a quoted value may also count, erring towards a warning).
    Test: "a: 1  # c" -> True; "a: 'x#y'" -> False."""
    return bool(text) and any(_COMMENT_RE.search(line) for line in text.splitlines())


def overridden_fields(data: Any, model_id: str) -> list[str]:
    """What: the capability keys ``data`` (a parsed project file) sets for ``model_id``.
    Test: {"models": {"m": {"capabilities": {"tier": "fast"}}}} -> ["tier"]."""
    models = data.get("models") if isinstance(data, dict) else None
    entry = models.get(model_id) if isinstance(models, dict) else None
    caps = entry.get("capabilities") if isinstance(entry, dict) else None
    return list(caps) if isinstance(caps, dict) else []


def _finite(field: str, value: Any, upper: float) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise CapabilityEditError(INVALID_CAPABILITY, 422, f"{field} must be a number.", field)
    number = float(value)
    if not math.isfinite(number) or not 0 <= number <= upper:
        raise CapabilityEditError(
            INVALID_CAPABILITY, 422, f"{field} must be between 0 and {upper:g}.", field
        )
    return number


def _choice(field: str, value: Any, allowed: list[str]) -> str:
    if not isinstance(value, str) or value.lower() not in allowed:
        raise CapabilityEditError(
            INVALID_CAPABILITY, 422, f"{field} must be one of {', '.join(allowed)}.", field
        )
    return value.lower()


def validate_changes(model: ModelCapability, changes: dict[str, Any]) -> dict[str, Any]:
    """Why: a refusal must name the field before anything is read or written.
    What: the normalised changes (floats, lowercase enums; a price may be None);
    raises :class:`CapabilityEditError` (``invalid_capability`` or
    ``field_not_editable``) for the first bad field.
    Test: {"tier": "galactic"} -> invalid_capability/tier;
    a claude-haiku price -> field_not_editable.
    """
    if not changes:
        raise CapabilityEditError(INVALID_CAPABILITY, 422, "No editable field was given.")
    clean: dict[str, Any] = {}
    for field, value in changes.items():
        if field not in EDITABLE_FIELDS:
            raise CapabilityEditError(
                FIELD_NOT_EDITABLE, 422, f"{field} is not editable here.", field
            )
        if field in PRICE_FIELDS:
            if not prices_editable(model):
                raise CapabilityEditError(
                    FIELD_NOT_EDITABLE,
                    422,
                    f"{field} is read-only for {model.id}: its runtime reports its own cost.",
                    field,
                )
            clean[field] = None if value is None else _finite(field, value, MAX_PRICE)
        elif field == RELATIVE_COST:
            clean[field] = _finite(field, value, MAX_RELATIVE_COST)
        elif field == TIER:
            clean[field] = _choice(field, value, [t.value for t in Tier])
        else:
            clean[field] = _choice(field, value, [c.value for c in CostLevel])
    return clean


def _candidate(data: Any, model_id: str, changes: dict[str, Any]) -> dict[str, Any]:
    """What: a copy of the parsed file with ``changes`` set under
    ``models.<id>.capabilities`` (creating the mappings it needs). The path is
    copied level by level, so a mapping the file shares through a YAML alias
    keeps its value for its other users."""
    candidate = copy.deepcopy(data) if isinstance(data, dict) else {}
    models = candidate.get("models")
    models = candidate["models"] = dict(models) if isinstance(models, dict) else {}
    entry = models.get(model_id)
    entry = models[model_id] = dict(entry) if isinstance(entry, dict) else {}
    caps = entry.get("capabilities")
    entry["capabilities"] = {**(caps if isinstance(caps, dict) else {}), **changes}
    return candidate


def _scalar(value: Any) -> str:
    """What: ``value`` as a YAML scalar: enums plain, null, and numbers in
    YAML's own float form (``1e-07`` would read back as a string)."""
    if isinstance(value, str):
        return value
    if value is None:
        return "null"
    return yaml.safe_dump(value, default_flow_style=True).splitlines()[0]


def _pair(node: yaml.Node | None, key: str) -> tuple[yaml.Node, yaml.Node] | None:
    if not isinstance(node, yaml.MappingNode):
        return None
    return next(((k, v) for k, v in node.value if getattr(k, "value", None) == key), None)


def _is_empty(node: yaml.Node | None) -> bool:
    """What: True for an empty value (``models:`` with nothing after it)."""
    return isinstance(node, yaml.ScalarNode) and node.tag.endswith(":null") and not node.value


def _aliased(text: str, node: yaml.Node) -> bool:
    """What: True when ``node`` was reached through an alias (``*name``): its
    marks then point at the anchored node, so the text there is not this key's."""
    return text[node.start_mark.index : node.start_mark.index + 1] == "&"


def _last_end(node: yaml.Node) -> int:
    """What: the end index of the last scalar under ``node`` (its last line)."""
    while isinstance(node, yaml.MappingNode | yaml.SequenceNode) and node.value:
        last = node.value[-1]
        node = last[1] if isinstance(last, tuple) else last
    return node.end_mark.index


def _patch_one(text: str, path: list[str], value: Any) -> str | None:
    """What: ``text`` with the scalar at key ``path`` replaced, or the missing
    keys inserted as block lines after the last line of the deepest existing
    block mapping on ``path``; None when the shape does not allow it."""
    try:
        node: yaml.Node | None = yaml.compose(text)
    except yaml.YAMLError:
        return None
    depth, column = 0, 0
    while depth < len(path) and (pair := _pair(node, path[depth])) is not None:
        column, node, depth = pair[0].start_mark.column + _INDENT, pair[1], depth + 1
        if getattr(node, "anchor", None) or _aliased(text, node):
            return None  # a shared node: an in-place edit would change every user of it
    newline = "\r\n" if "\r\n" in text else "\n"
    keys = path[depth:]
    if depth == len(path):
        if not isinstance(node, yaml.ScalarNode):
            return None
        start, stop = node.start_mark.index, node.end_mark.index
        return text[:start] + _scalar(value) + text[stop:]
    if node is None or _is_empty(node):
        # Critique L5: a comments-only file, or ``models:`` with no value: the
        # block goes after the last line (the key, or the end of the file).
        if node is None and text.strip() and not text.lstrip().startswith("#"):
            return None
        end = text.find(newline, node.start_mark.index) if node is not None else -1
        end = len(text.rstrip("\r\n")) if end < 0 else end
    elif isinstance(node, yaml.MappingNode) and not node.flow_style and node.value:
        column = node.value[0][0].start_mark.column
        end = text.find(newline, _last_end(node))
        end = len(text) if end < 0 else end
    else:
        return None
    lines = [" " * (column + _INDENT * i) + f"{key}:" for i, key in enumerate(keys)]
    lines[-1] += f" {_scalar(value)}"
    return text[:end] + newline + newline.join(lines) + text[end:]


def _patch_text(text: str, model_id: str, changes: dict[str, Any]) -> str | None:
    """Why: keep the operator's comments (PyYAML cannot round-trip them).
    What: ``text`` with each change applied in place (:func:`_patch_one` on
    ``models.<id>.capabilities.<field>``); None when the file's shape does not
    allow it (flow style, no ``models`` block, an unusual model id), so the
    caller rewrites the file.
    Test: tests/test_capability_writer.py (comments kept on replace and insert).
    """
    if not _PLAIN_KEY_RE.match(model_id):
        return None
    patched: str | None = text
    for field, value in changes.items():
        patched = _patch_one(patched, ["models", model_id, "capabilities", field], value)
        if patched is None:
            return None
    return patched if patched.endswith("\n") else patched + ("\r\n" if "\r\n" in text else "\n")


def render(
    current: str | None, model_id: str, changes: dict[str, Any], candidate: Any
) -> tuple[str, bool]:
    """What: ``(new file text, patched in place)``: an in-place patch that
    parses to exactly ``candidate``, else a ``yaml.safe_dump`` of it (comments
    dropped). Test: tests/test_capability_writer.py."""
    if current:
        patched = _patch_text(current, model_id, changes)
        if patched is not None:
            try:
                if yaml.safe_load(patched) == candidate:
                    return patched, True
            except yaml.YAMLError:
                pass
    return yaml.safe_dump(candidate, sort_keys=False, allow_unicode=True), False


def edit_capability(
    project_root: Path,
    model_id: str,
    changes: dict[str, Any],
    *,
    if_match: str | None,
    confirm_tracked: bool = False,
) -> EditResult:
    """Why: the one way Admin writes the project capability file (DN-e3.3).
    What: see the module docstring. Raises :class:`CapabilityEditError` or a
    ``ui.safe_write.WriteRefusedError`` (``drift``, ``tracked_by_git``,
    ``symlink_refused``...); the file is byte-identical after any refusal.
    Test: tests/test_capability_writer.py.
    """
    path = project_capabilities_path(project_root)
    expected = require_if_match(if_match, path)
    registry, error = CapabilityRegistry.load_checked(project_path=path)
    if error is not None:
        raise CapabilityEditError(
            CONFIG_ERROR, 422, f"Capability file {error.file} is invalid; fix it by hand first."
        )
    model = registry.models.get(model_id)
    if model is None:
        raise CapabilityEditError(UNKNOWN_MODEL, 404, "Unknown model.")
    clean = validate_changes(model, changes)
    current, etag = read_state_file(path)
    if etag != expected:
        raise DriftError(path)
    text = current.decode("utf-8") if current is not None else None
    try:
        parsed = yaml.safe_load(text or "") or {}
    except yaml.YAMLError as exc:
        raise CapabilityEditError(
            CONFIG_ERROR, 422, f"Capability file {path.name} is invalid; fix it by hand first."
        ) from exc
    candidate = _candidate(parsed, model_id, clean)
    try:
        CapabilityRegistry.load(project_path=path, project_override=candidate)
    except CapabilityFileError as exc:
        raise CapabilityEditError(
            INVALID_CAPABILITY, 422, exc.error().message, next(iter(clean))
        ) from exc
    rendered, patched = render(text, model_id, clean, candidate)
    result = write_state_file(
        path,
        rendered.encode("utf-8"),
        state_dir=path.parent,
        expected_etag=expected,
        confirm_tracked=confirm_tracked,
    )
    preserved = patched or not has_comments(text)
    return EditResult(etag=result.etag, changed=result.changed, comments_preserved=preserved)


__all__ = [
    "CONFIG_ERROR",
    "EDITABLE_FIELDS",
    "FIELD_NOT_EDITABLE",
    "INVALID_CAPABILITY",
    "PRICE_FIELDS",
    "UNKNOWN_MODEL",
    "CapabilityEditError",
    "EditResult",
    "edit_capability",
    "has_comments",
    "overridden_fields",
    "prices_editable",
    "validate_changes",
]
