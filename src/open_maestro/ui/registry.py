"""User-level project registry (``~/.open-maestro/projects.yaml``, MAE-119).

Pure Python (no FastAPI) so the REPL and the one-shot CLI can register the
projects an operator has used, and the console's Projects picker can list them.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field

from open_maestro.milestones.store import MilestoneStore

logger = logging.getLogger(__name__)

REGISTRY_FILENAME = "projects.yaml"
_PERSISTED_FIELDS = {"id", "name", "path", "last_opened", "pinned"}


class ProjectSummary(BaseModel):
    """Milestone progress of one project, computed on read (never stored)."""

    #: Response schema (console contract, DN-e2-10): defaulted fields are always sent.
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    overall_completion: int
    current_milestone: list[str] = Field(default_factory=list)


class ProjectEntry(BaseModel):
    """One registered project.

    Why: the picker needs a stable id, a display name and live progress.
    What: ``id``/``name``/``path``/``last_opened``/``pinned`` are persisted;
    ``initialized``, ``missing`` and ``summary`` are computed on every read.
    Test: ``ProjectRegistry.list()`` after an upsert returns these fields.
    """

    #: Response schema (console contract, DN-e2-10): defaulted fields are always sent.
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    id: str
    name: str
    path: str
    last_opened: str
    pinned: bool = False
    initialized: bool = False
    missing: bool = False
    summary: ProjectSummary | None = None


def _now() -> str:
    """Why: one UTC ISO format everywhere. What: now as ``...Z``. Test: ends with Z."""
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def project_id_for(path: Path) -> str:
    """Why: ids must be stable, URL-safe and unique per absolute path.
    What: ``<slug of directory name>-<8 hex of sha256(path)>``.
    Test: same path -> same id; two directories named ``app`` -> different ids.
    """
    slug = re.sub(r"-+", "-", re.sub(r"[^a-z0-9_-]+", "-", path.name.lower())).strip("-")
    digest = hashlib.sha256(str(path).encode("utf-8")).hexdigest()[:8]
    return f"{slug or 'project'}-{digest}"


def _inspect(path: Path) -> tuple[bool, str, ProjectSummary | None]:
    """Why: listing must never create files or raise for a bad project.
    What: ``(initialized, name, summary)`` via ``load(create_if_missing=False)``;
    the name is the plan's ``project_name``, else its ``project_id``; any failure
    yields ``(False, <directory name>, None)``.
    Test: empty dir, broken YAML and a real plan (tests/test_project_registry.py).
    """
    try:
        plan = MilestoneStore(path).load(create_if_missing=False)
    except Exception:
        return False, path.name, None
    summary = ProjectSummary(
        overall_completion=int(plan.summary.overall_completion),
        current_milestone=list(plan.summary.current_milestone_ids),
    )
    return True, plan.project_name or plan.project_id or path.name, summary


class ProjectRegistry:
    """Atomic YAML registry of projects the operator has opened.

    Why: the console picker (and the REPL) need to remember projects across runs.
    What: ``list``/``upsert``/``remove``/``pin`` over ``<home>/.open-maestro/projects.yaml``;
    writes go through a temp file and ``os.replace``; a corrupt file is moved to
    ``.bak`` and the registry starts fresh. Last writer wins (best effort).
    Test: tests/test_project_registry.py with a ``tmp_path`` home.
    """

    def __init__(self, home: Path | None = None) -> None:
        base = Path.home() if home is None else Path(home)
        self.path = base / ".open-maestro" / REGISTRY_FILENAME

    def list(self) -> list[ProjectEntry]:
        """Why: the picker shows every project with live progress.
        What: stored entries plus computed fields; pinned first, then newest.
        Test: two upserted projects come back with completion; a deleted dir is ``missing``.
        """
        entries = []
        for entry in self._read():
            path = Path(entry.path)
            if not path.is_dir():
                entry.missing = True
            else:
                entry.initialized, entry.name, entry.summary = _inspect(path)
            entries.append(entry)
        entries.sort(key=lambda e: e.last_opened, reverse=True)
        entries.sort(key=lambda e: not e.pinned)
        return entries

    def upsert(self, path: str | Path, *, touch: bool = True) -> ProjectEntry:
        """Why: one entry per project, however often it is opened.
        What: adds the resolved path, or refreshes its name and (if ``touch``) ``last_opened``.
        Test: upsert twice -> one entry and a newer ``last_opened``.
        """
        resolved = Path(path).expanduser().resolve()
        pid = project_id_for(resolved)
        entries = self._read()
        existing = next((e for e in entries if e.id == pid), None)
        initialized, name, summary = _inspect(resolved)
        if existing is None:
            existing = ProjectEntry(id=pid, name=name, path=str(resolved), last_opened=_now())
            entries.append(existing)
        else:
            existing.name = name
            if touch:
                existing.last_opened = _now()
        self._write(entries)
        return existing.model_copy(update={"initialized": initialized, "summary": summary})

    def remove(self, project_id: str) -> bool:
        """Why: operators prune dead entries.
        What: drops the entry; False if the id is unknown.
        Test: remove then list; remove again returns False.
        """
        entries = self._read()
        kept = [e for e in entries if e.id != project_id]
        if len(kept) == len(entries):
            return False
        self._write(kept)
        return True

    def pin(self, project_id: str, pinned: bool) -> bool:
        """Why: favourites sort first.
        What: sets ``pinned``; False if the id is unknown.
        Test: pin one of two projects, then list shows it first.
        """
        entries = self._read()
        target = next((e for e in entries if e.id == project_id), None)
        if target is None:
            return False
        target.pinned = pinned
        self._write(entries)
        return True

    def _read(self) -> list[ProjectEntry]:
        """Why: a bad registry must never break a run.
        What: parses entries; on corruption moves the file to ``.bak`` and starts fresh.
        Test: write ``{{{`` to the file, then list() -> [] and ``.bak`` exists.
        """
        if not self.path.exists():
            return []
        try:
            raw: Any = yaml.safe_load(self.path.read_text(encoding="utf-8")) or {}
            items = raw.get("projects") if isinstance(raw, dict) else None
            if not isinstance(items, list):
                raise ValueError("expected a mapping with a 'projects' list")
            return [
                ProjectEntry(**{k: v for k, v in item.items() if k in _PERSISTED_FIELDS})
                for item in items
            ]
        except Exception as exc:
            backup = self.path.with_name(self.path.name + ".bak")
            logger.warning(
                "Project registry %s is unreadable (%s); backing up to %s", self.path, exc, backup
            )
            try:
                os.replace(self.path, backup)
            except OSError:
                logger.warning("Could not back up %s", self.path)
            return []

    def _write(self, entries: list[ProjectEntry]) -> None:
        """Why: readers must never see a half-written file.
        What: writes a temp file in the same directory, then ``os.replace``.
        Test: no ``*.tmp`` is left behind after upsert.
        """
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = {"projects": [e.model_dump(include=_PERSISTED_FIELDS) for e in entries]}
        tmp = self.path.with_name(f"{self.path.name}.{os.getpid()}.tmp")
        try:
            tmp.write_text(
                yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8"
            )
            os.replace(tmp, self.path)
        finally:
            tmp.unlink(missing_ok=True)


def register_cwd_if_initialized(project_root: Path | None = None) -> None:
    """Why: REPL and one-shot runs feed the picker without ever affecting a turn (DN-15).
    What: upserts the project only when ``.open-maestro/milestones.yaml`` exists; swallows errors.
    Test: no plan -> no registry file; plan -> one entry; unwritable home -> no exception.
    """
    root = Path.cwd() if project_root is None else project_root
    try:
        if (root / ".open-maestro" / MilestoneStore.FILENAME).exists():
            ProjectRegistry().upsert(root)
    except Exception:
        logger.debug("Project registry upsert failed for %s", root, exc_info=True)
