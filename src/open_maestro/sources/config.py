"""Configuration/registry for agent and skill sources."""

from __future__ import annotations

import datetime
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from open_maestro.fsutil import atomic_write_text
from open_maestro.sources.sync import GitSource, sync_source

logger = logging.getLogger(__name__)

# Default MIT-licensed skill source shipped with Open Maestro.
CLAUDE_MPM_SKILLS_URL = "https://github.com/bobmatnyc/claude-mpm-skills"
DEFAULT_SKILL_SOURCE_NAME = "claude-mpm-skills"
DEFAULT_SKILL_SOURCE_EXCLUDES = [
    "docs/**/*.md",
    ".bundles/**/*.md",
    ".github/**/*.md",
    "scripts/**/*.md",
    "**/README.md",
    "**/CLAUDE.md",
    "**/BUNDLE.md",
]


def sources_file() -> Path:
    """What: ``~/.open-maestro/sources.yaml``, the registry file."""
    return Path.home() / ".open-maestro" / "sources.yaml"


def _default_skill_source() -> GitSource:
    return GitSource(
        name=DEFAULT_SKILL_SOURCE_NAME,
        url=CLAUDE_MPM_SKILLS_URL,
        kind="skills",
        exclude=list(DEFAULT_SKILL_SOURCE_EXCLUDES),
    )


#: ``config_error`` when ``sources.yaml`` does not parse (critique #3).
UNPARSABLE = "sources.yaml could not be parsed; no source is loaded and the file is not rewritten."
#: ``config_error`` when it parses but is not ``{sources: [...]}`` (critique #3).
BAD_SHAPE = (
    "sources.yaml must be a mapping whose 'sources' is a list; "
    "no source is loaded and the file is not rewritten."
)
#: ``config_error`` when some entries were skipped (critique #4).
SKIPPED = (
    "{count} invalid source entries (name, kind or url) were skipped; "
    "they are kept in sources.yaml as written."
)


class SourceConfigError(ValueError):
    """Why: a registry loaded from a file it could not read must not overwrite
    that file (critique #3). What: raised by :meth:`SourceRegistry.save` while
    ``load_error`` is set. Test: test_sources.py::TestRegistryShape."""


@dataclass
class SourceRegistry:
    """User's configured agent and skill sources.

    ``rejected`` holds each entry the loader skipped, with its index, and
    ``other`` every top-level key besides ``sources``: :meth:`save` writes both
    back as read, so a start-up or Sync now save never erases what it could
    not load (critique #4). ``load_error`` is set when the file could not be
    loaded at all; :meth:`save` then refuses to write (critique #3).
    """

    sources: list[GitSource] = field(default_factory=list)
    rejected: list[tuple[int, Any]] = field(default_factory=list)
    other: dict[str, Any] = field(default_factory=dict)
    load_error: str | None = None

    @classmethod
    def load(
        cls,
        path: Path | None = None,
    ) -> SourceRegistry:
        """Why: a hand-edited file must never stop the console or a route
        (critique #3, as scan V4-04 for ``mcp.json``).
        What: the registry in ``path`` (default ``~/.open-maestro/sources.yaml``;
        the default skill source when absent). A file that does not parse or is
        not ``{sources: [...]}`` gives an empty registry with ``load_error``
        set (bare ``sources:`` is an empty list); an invalid entry is skipped
        with a warning and kept in ``rejected``.
        Test: tests/test_sources.py::TestRegistryShape.
        """
        path = (path or sources_file()).expanduser()

        if not path.exists():
            return cls([_default_skill_source()])

        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
        except Exception as exc:
            logger.warning("Failed to load source registry %s: %s", path, exc)
            return cls(load_error=UNPARSABLE)
        data = {} if data is None else data
        items = data.get("sources") if isinstance(data, dict) else None
        if not isinstance(data, dict) or not isinstance(items, list | None):
            logger.warning("Source registry %s: %s", path, BAD_SHAPE)
            return cls(load_error=BAD_SHAPE)

        registry = cls(other={k: v for k, v in data.items() if k != "sources"})
        for index, item in enumerate(items or []):
            try:
                registry.sources.append(_source_from_dict(item))
            except Exception as exc:
                logger.warning("Skipping invalid source entry %d: %s", index, exc)
                registry.rejected.append((index, item))
        return registry

    def save(self, path: Path | None = None) -> None:
        """Why: start-up, Sync now and the CLI rewrite the file (critique #4).
        What: writes ``sources`` with each rejected entry back at its index and
        the other top-level keys unchanged, atomically; raises
        :class:`SourceConfigError` when the file could not be loaded.
        Test: tests/test_sources.py::TestRegistryShape.
        """
        path = (path or sources_file()).expanduser()
        if self.load_error is not None:
            raise SourceConfigError(f"{path}: {self.load_error}")
        path.parent.mkdir(parents=True, exist_ok=True)

        entries: list[Any] = [_source_to_dict(source) for source in self.sources]
        for index, raw in self.rejected:
            entries.insert(min(index, len(entries)), raw)
        data = {**self.other, "sources": entries}
        try:
            # Atomic (MAE-294): a reader or a crash never sees a half-written file.
            atomic_write_text(path, yaml.safe_dump(data, sort_keys=False))
        except OSError as exc:
            logger.warning("Failed to save source registry %s: %s", path, exc)
            raise

    @property
    def config_error(self) -> str | None:
        """What: the fixed message Admin › Sources shows for this file: the
        load error, else how many entries were skipped, else None."""
        if self.load_error is None and self.rejected:
            return SKIPPED.format(count=len(self.rejected))
        return self.load_error

    def list(self, kind: str | None = None) -> list[GitSource]:
        """Return sources, optionally filtered by kind."""
        if kind is None:
            return list(self.sources)
        return [s for s in self.sources if s.kind == kind]

    def add(self, source: GitSource) -> None:
        """Add or replace a source by name and kind."""
        self.sources = [
            s for s in self.sources if not (s.name == source.name and s.kind == source.kind)
        ]
        self.sources.append(source)

    def remove(self, name: str, kind: str) -> GitSource | None:
        """Remove a source by name and kind, returning it if found."""
        for idx, source in enumerate(self.sources):
            if source.name == name and source.kind == kind:
                return self.sources.pop(idx)
        return None

    def get(self, name: str, kind: str) -> GitSource | None:
        """Return a source by name and kind."""
        for source in self.sources:
            if source.name == name and source.kind == kind:
                return source
        return None


def sync_registry(registry: SourceRegistry, *, force: bool, warn: Callable[[str], None]) -> None:
    """Why: the CLI, the REPL and console start-up refresh sources the same way.
    What: syncs every source (a failure is passed to ``warn``), then saves the
    registry; a file that could not be loaded is reported through ``warn``
    and neither synced nor rewritten (critique #3, #4).
    Test: tests/test_sources.py::TestRegistryShape.
    """
    if registry.load_error is not None:
        warn(f"sources not synced: {registry.load_error}")
        return
    for source in registry.sources:
        try:
            sync_source(source, force=force)
        except Exception as exc:
            warn(f"failed to sync source '{source.name}': {exc}")
    registry.save()


def _source_from_dict(data: dict[str, Any]) -> GitSource:
    return GitSource(
        name=str(data["name"]),
        url=str(data["url"]),
        kind=str(data["kind"]),
        # An absent ``ref`` follows the remote default branch (MAE-151).
        ref=str(data["ref"]) if data.get("ref") else None,
        subdir=str(data.get("subdir", "")),
        exclude=list(data.get("exclude", [])),
        last_sync=_parse_datetime(data.get("last_sync")),
        last_remote_head=data.get("last_remote_head"),
        extra=dict(data.get("extra", {})),
    )


def _source_to_dict(source: GitSource) -> dict[str, Any]:
    result: dict[str, Any] = {
        "name": source.name,
        "url": source.url,
        "kind": source.kind,
    }
    if source.ref:
        result["ref"] = source.ref
    if source.subdir:
        result["subdir"] = source.subdir
    if source.exclude:
        result["exclude"] = list(source.exclude)
    if source.last_sync is not None:
        result["last_sync"] = source.last_sync.isoformat()
    if source.last_remote_head:
        result["last_remote_head"] = source.last_remote_head
    if source.extra:
        result["extra"] = source.extra
    return result


def _parse_datetime(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime.datetime):
        return value
    try:
        return datetime.datetime.fromisoformat(str(value))
    except ValueError:
        return None


def default_source_name(url: str, kind: str) -> str:
    """Derive a short source name from a Git URL (``GitSource`` validates it,
    so a URL ending ``/..`` is refused there, critique #7)."""
    # Strip .git suffix and trailing slashes.
    base = url.rstrip("/").removesuffix(".git")
    # Take the last path component.
    name = base.split("/")[-1] or "source"
    # If the repo is the generic claude-mpm-skills/agents, namespace by kind.
    if name in ("claude-mpm-skills", "claude-mpm-agents"):
        return name.replace("claude-mpm-", "")
    return name
