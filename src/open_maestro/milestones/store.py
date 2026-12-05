"""YAML-backed persistence for milestone plans."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from open_maestro.milestones.models import MilestonePlan
from open_maestro.milestones.templates import default_software_template
from open_maestro.project_state import ensure_state_gitignore
from open_maestro.timeutil import iso_z, utc_now

logger = logging.getLogger(__name__)

# MAE-234 (b): the load warning for a valid plan that Maestro did not write.
EXTERNALLY_MODIFIED = "plan_externally_modified"


class NothingToAcknowledgeError(RuntimeError):
    """``acknowledge_external`` was called but the plan has no outside change."""


def _text_hash(text: str) -> str:
    """What: the sha256 hex digest of *text* as UTF-8."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _normalize_project_id(name: str) -> str:
    """Convert a folder name to a valid milestone project_id."""
    normalized = name.lower()
    # Replace spaces and dots with hyphens; keep alphanumerics, hyphens, underscores.
    import re

    normalized = re.sub(r"[^a-z0-9_-]+", "-", normalized)
    normalized = re.sub(r"-+", "-", normalized).strip("-")
    return normalized or "project"


def _normalize_legacy_milestones(raw: dict[str, Any]) -> dict[str, Any]:
    """Coerce hand-edited or agent-written YAML into schema v2.0 shape.

    Early milestone files stored artifacts and blockers as plain strings. The
    Pydantic models require ``Artifact`` and ``Blocker`` objects, so this
    normalizer converts strings into the minimal valid dicts before validation.
    The stored ``summary`` is recomputed on load, so it is dropped.
    """
    raw = dict(raw)
    raw.pop("summary", None)

    status_aliases = {
        "complete": "completed",
        "done": "completed",
        "in-progress": "in_progress",
        "not-started": "not_started",
    }

    def _normalize_status(value: Any) -> Any:
        if isinstance(value, str):
            return status_aliases.get(value.lower(), value)
        return value

    for epic in raw.get("epics", []):
        if "status" in epic:
            epic["status"] = _normalize_status(epic["status"])
        epic_id = epic.get("id", "unknown")
        for milestone in epic.get("milestones", []):
            milestone_id = milestone.get("id", "unknown")
            if "status" in milestone:
                milestone["status"] = _normalize_status(milestone["status"])
            artifacts = milestone.get("artifacts", [])
            normalized_artifacts: list[dict[str, Any]] = []
            for artifact in artifacts:
                if isinstance(artifact, str):
                    normalized_artifacts.append(
                        {"path": artifact, "required": True, "detected": False}
                    )
                elif isinstance(artifact, dict):
                    normalized_artifacts.append(artifact)
            milestone["artifacts"] = normalized_artifacts

            blockers = milestone.get("blockers", [])
            normalized_blockers: list[dict[str, Any]] = []
            for blocker in blockers:
                if isinstance(blocker, str):
                    normalized_blockers.append(
                        {
                            "description": blocker,
                            "epic_id": epic_id,
                            "milestone_id": milestone_id,
                        }
                    )
                elif isinstance(blocker, dict):
                    normalized_blockers.append(blocker)
            milestone["blockers"] = normalized_blockers

    return raw


class MilestoneNotInitialized(FileNotFoundError):  # noqa: N818 -- name fixed by MAE-115 spec
    """No milestone plan exists and the caller asked not to create one.

    Why: read-only consumers (MCP read tools, dashboard/API GETs) must tell
    "not initialised" apart from "empty plan" without writing to disk.
    What: raised by ``MilestoneStore.load(create_if_missing=False)``; a
    ``FileNotFoundError`` so generic missing-file handlers still catch it.
    Test: load(create_if_missing=False) on an empty tmp dir raises this and
    leaves the dir empty.
    """


class PlanUnreadableError(RuntimeError):
    """The plan file cannot be read or does not validate (MAE-228).

    Why: callers (the console API, the REPL) must tell an unreadable plan
    apart from other failures and show *why* it is unreadable.
    What: a ``RuntimeError`` (so existing handlers still catch it) carrying
    ``detail`` (the YAML or validation error) and ``path``.
    Test: a plan whose blocker lacks ``description``, with no backup ->
    ``load()`` raises this and ``detail`` names ``description``.
    """

    def __init__(self, path: Path, detail: str) -> None:
        super().__init__(f"Failed to load milestone plan from {path}: {detail}")
        self.path = path
        self.detail = detail


class InvalidPlanError(RuntimeError):
    """A save was refused because the plan does not validate (MAE-228).

    Why: a plan Maestro cannot read back must never replace a good one.
    What: raised by ``MilestoneStore.save`` before anything is written.
    Test: save a plan holding a blocker built with ``model_construct`` and no
    ``description`` -> raises this; the file on disk is unchanged.
    """


def _plan_from_raw(raw: Any, path: Path) -> MilestonePlan:
    """What: the validated plan for a parsed YAML document, or ``PlanUnreadableError``.
    Old schema files keep their regenerate hint as the detail."""
    if not isinstance(raw, dict):
        raise PlanUnreadableError(path, "the file is not a YAML mapping")
    schema_version = str(raw.get("schema_version", "1.0"))
    if schema_version != "2.0" or "milestones" in raw:
        raise PlanUnreadableError(
            path,
            f"Old milestone schema ({schema_version}) detected. "
            "Run `maestro --sync-milestones` to regenerate from Merven, "
            "or delete the file to create a fresh schema v2.0 plan.",
        )
    try:
        return MilestonePlan(**_normalize_legacy_milestones(raw))
    except (ValidationError, TypeError, ValueError) as exc:
        raise PlanUnreadableError(path, str(exc)) from exc


def _read_plan_file(path: Path) -> tuple[MilestonePlan, str]:
    """What: ``(plan, file text)`` for *path*, or ``PlanUnreadableError``."""
    try:
        text = path.read_text(encoding="utf-8")
        raw = yaml.safe_load(text)
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
        raise PlanUnreadableError(path, str(exc)) from exc
    if raw is None:
        raise PlanUnreadableError(path, "the file is empty")
    return _plan_from_raw(raw, path), text


def _atomic_write_text(path: Path, text: str) -> None:
    """Why: a crash or a concurrent reader (the console reads the plan from
    several worker threads) must never see a half-written plan.
    What: writes *text* to a temp file of its own (``mkstemp`` in the same
    directory), fsyncs it, keeps *path*'s permission bits, then ``os.replace``s
    it over *path*; on failure only that temp file is removed.
    Test: after a save no ``*.tmp`` file is left; two threads saving at once
    both succeed and the file holds one of the two texts.
    """
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        if path.exists():
            shutil.copymode(path, tmp)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


class MilestoneStore:
    """Load and save milestone plans to ``.open-maestro/milestones.yaml``.

    MAE-228 (qa-003 D-22): a read-only step overwrote the plan with an invalid
    one and the console answered 500 until the YAML was fixed by hand. Every
    save now validates first and writes atomically, then copies the plan to
    ``milestones.yaml.bak`` (the last good plan; a clean load creates it only
    when missing). A load that cannot read the file returns the backup instead
    and records a ``plan_unreadable`` warning in ``load_warnings``;
    :meth:`restore_backup` puts the backup back. A save after such a load is
    refused, and explicit edits (``mutations.open_session``) load with
    ``fallback=False``: nothing but a restore replaces an unreadable file.

    MAE-234 (qa-003 D-25): a writer agent ``Edit``ed the plan directly, past
    all of the above. Whenever Maestro writes the plan it records the text's
    sha256 in ``milestones.yaml.sha256``. A load whose file differs from it
    was changed outside Maestro: a plan that still validates is served with a
    ``plan_externally_modified`` warning (``externally_modified``) until
    Maestro next writes it (a save accepts it, :meth:`restore_backup` reverts
    it to the backup, which an external edit never refreshes); one that does
    not validate takes the unreadable path above. A plan with no hash file
    (saved before MAE-234) gets one on its first clean load.

    MAE-234 review: a Maestro save must not launder such an edit. A save that
    finds the file changed outside Maestro first copies it to
    ``milestones.yaml.external-<timestamp>``, then saves (chains are not
    blocked) and records the copy in ``milestones.state.json``; the warning
    stays until the operator acknowledges it (:meth:`acknowledge_external`,
    "Keep current plan") or restores (:meth:`restore_backup`). While it is
    pending the backup is not refreshed, so Restore still means "the plan
    before the outside change".
    """

    FILENAME = "milestones.yaml"
    BACKUP_SUFFIX = ".bak"
    HASH_SUFFIX = ".sha256"
    UNREADABLE_SUFFIX = ".unreadable"
    EXTERNAL_SUFFIX = ".external"
    STATE_FILENAME = "milestones.state.json"

    def __init__(self, project_path: str | Path):
        self.project_path = Path(project_path)
        self.open_maestro_dir = self.project_path / ".open-maestro"
        self.file_path = self.open_maestro_dir / self.FILENAME
        self.backup_path = self.open_maestro_dir / (self.FILENAME + self.BACKUP_SUFFIX)
        self.hash_path = self.open_maestro_dir / (self.FILENAME + self.HASH_SUFFIX)
        self.state_path = self.open_maestro_dir / self.STATE_FILENAME
        # Set when a restore or save replaced an unreadable plan: the copy kept
        # of it (``milestones.yaml.unreadable-<timestamp>``).
        self.unreadable_copy: Path | None = None
        # Set by load(): the plan file could not be read and the backup was used.
        self.load_warnings: list[str] = []
        self.read_failed = False
        # Set by load(): the file validates but is not what Maestro last wrote.
        self.externally_modified = False

    def exists(self) -> bool:
        """Return True if a milestone plan already exists for this project."""
        return self.file_path.exists()

    def load(self, *, create_if_missing: bool = True, fallback: bool = True) -> MilestonePlan:
        """Load the milestone plan from disk.

        If no plan exists and ``create_if_missing`` is True (the default),
        initialize one from the default software template and save it. With
        ``create_if_missing=False`` nothing is written and
        :class:`MilestoneNotInitialized` is raised instead (MAE-115).

        MAE-228: a missing plan with a readable backup is restored from the
        backup (with a ``plan_restored`` warning), not replaced by the
        template. When the file cannot be read or does not validate, the last
        good plan from the backup is returned and ``load_warnings`` /
        ``read_failed`` say so; with ``fallback=False``, or without a readable
        backup, :class:`PlanUnreadableError` is raised.
        """
        if not self.exists():
            if not create_if_missing:
                raise MilestoneNotInitialized(f"No milestone plan at {self.file_path}")
            restored = self._restore_missing_from_backup()
            if restored is not None:
                return restored
            logger.info("No milestone plan found; creating default template at %s", self.file_path)
            plan = default_software_template(
                project_id=_normalize_project_id(self.project_path.name),
                project_path=str(self.project_path),
            )
            ensure_state_gitignore(self.open_maestro_dir)  # MAE-168 (S-05)
            self.save(plan)
            return plan

        self.load_warnings = []
        self.read_failed = False
        self.externally_modified = False
        try:
            plan, text = _read_plan_file(self.file_path)
        except PlanUnreadableError as exc:
            if not fallback:
                raise
            return self._load_backup(exc)
        # MAE-234 review: hash check first, so an outside edit never seeds the backup.
        self._check_written_by_maestro(text)
        if not self.externally_modified:
            self._refresh_backup(text, only_if_missing=True)
        return plan

    def _check_written_by_maestro(self, text: str) -> None:
        """Why: MAE-234 (b): an agent that edits the plan file directly skips
        validation and the backup; the operator should know the plan changed.
        What: compares *text*'s hash with ``milestones.yaml.sha256``; on a
        mismatch sets ``externally_modified`` and records a
        ``plan_externally_modified`` warning. Without a hash file it writes
        one (baseline for a plan saved before MAE-234). Never raises.
        Test: tests/test_plan_external_edit.py.
        """
        pending = self.pending_external_copies()
        try:
            recorded = self.hash_path.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            self._record_hash(text)
            recorded = _text_hash(text)
        except OSError as exc:
            logger.warning("Could not read milestone plan hash %s: %s", self.hash_path, exc)
            return
        if recorded != _text_hash(text):
            self.externally_modified = True
            self.load_warnings.append(
                f"{EXTERNALLY_MODIFIED}: {self.FILENAME} was changed outside Maestro (an agent "
                "or an editor, not the milestone commands); it still validates, so it is shown "
                "as is. Keep current plan accepts it; Restore puts back the plan from before "
                f"the change ({self.backup_path.name}). A Maestro save before then keeps the "
                f"changed file as {self.FILENAME}{self.EXTERNAL_SUFFIX}-<time>."
            )
            logger.warning("Milestone plan %s was changed outside Maestro", self.file_path)
        elif pending:
            self.externally_modified = True
            self.load_warnings.append(
                f"{EXTERNALLY_MODIFIED}: {self.FILENAME} was changed outside Maestro and Maestro "
                f"has saved over it since; the changed file is kept as {pending[-1]}. Keep "
                "current plan accepts the plan as it is now; Restore puts back the plan from "
                f"before the change ({self.backup_path.name})."
            )

    def _record_hash(self, text: str) -> None:
        """What: writes *text*'s hash to ``milestones.yaml.sha256`` after
        Maestro wrote *text* as the plan. Never raises."""
        try:
            _atomic_write_text(self.hash_path, _text_hash(text) + "\n")
        except OSError as exc:
            logger.warning("Could not write milestone plan hash %s: %s", self.hash_path, exc)

    def _write_plan_text(self, text: str) -> None:
        """Why: MAE-234 review (LOW): a crash between the plan write and the
        hash write must not leave a Maestro save looking like an outside edit
        without a trace.
        What: records *text*'s hash, then atomically writes the plan; when the
        plan write fails the previous hash is put back and the error re-raised.
        Test: a failing plan write leaves the hash file as it was.
        """
        try:
            previous: str | None = self.hash_path.read_text(encoding="utf-8")
        except OSError:
            previous = None
        self._record_hash(text)
        try:
            _atomic_write_text(self.file_path, text)
        except BaseException:
            try:
                if previous is None:
                    self.hash_path.unlink(missing_ok=True)
                else:
                    _atomic_write_text(self.hash_path, previous)
            except OSError as exc:
                logger.warning("Could not roll back plan hash %s: %s", self.hash_path, exc)
            raise

    def _read_state(self) -> dict[str, Any]:
        """What: ``milestones.state.json`` as a dict ({} when missing or bad)."""
        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return raw if isinstance(raw, dict) else {}

    def _write_state(self, state: dict[str, Any]) -> None:
        """What: writes *state* to ``milestones.state.json``; an empty state
        removes the file."""
        if not state:
            self.state_path.unlink(missing_ok=True)
            return
        _atomic_write_text(self.state_path, json.dumps(state, indent=2) + "\n")

    def pending_external_copies(self) -> list[str]:
        """Why: MAE-234 review: the outside-edit warning stays after Maestro
        saves over the edit, until the operator acknowledges or restores.
        What: the file names of the ``milestones.yaml.external-<time>`` copies
        kept since the last acknowledgement ([] when none is pending).
        Test: edit outside, save -> one name; acknowledge_external -> []."""
        external = self._read_state().get("external_edit")
        if not isinstance(external, dict):
            return []
        copies = external.get("copies")
        return [str(c) for c in copies] if isinstance(copies, list) else []

    def _clear_external(self) -> None:
        state = self._read_state()
        if state.pop("external_edit", None) is not None:
            self._write_state(state)

    def _keep_external_edit(self) -> None:
        """Why: MAE-234 review: a Maestro save over an outside edit must not
        launder it.
        What: when the plan file on disk is not what Maestro last wrote (hash
        mismatch), copies it to ``milestones.yaml.external-<time>`` and records
        the copy in ``milestones.state.json``. Without a hash file or a plan
        file nothing is done.
        Test: edit outside, save -> the copy holds the edited text."""
        try:
            recorded = self.hash_path.read_text(encoding="utf-8").strip()
            current = self.file_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return
        if recorded == _text_hash(current):
            return
        stamp = datetime.now().strftime("%Y%m%dT%H%M%S%f")
        copy = self.open_maestro_dir / f"{self.FILENAME}{self.EXTERNAL_SUFFIX}-{stamp}"
        shutil.copyfile(self.file_path, copy)
        state = self._read_state()
        external = state.get("external_edit")
        if not isinstance(external, dict):
            external = {"detected_at": iso_z(), "copies": []}
        external.setdefault("copies", []).append(copy.name)
        state["external_edit"] = external
        self._write_state(state)
        logger.warning(
            "Milestone plan %s was changed outside Maestro; kept it as %s before saving",
            self.file_path,
            copy,
        )

    def acknowledge_external(self) -> MilestonePlan:
        """Why: MAE-234 review: "Keep current plan" on the console banner.
        What: accepts the plan file as it is now: records its hash, refreshes
        the backup from it and clears the pending outside-edit record (the
        ``.external-*`` copies stay). ``PlanUnreadableError`` when the file
        does not validate; ``NothingToAcknowledgeError`` when there is no
        outside change; ``MilestoneNotInitialized`` without a plan.
        Test: edit outside, save, acknowledge -> a fresh load has no warning
        and the backup equals the plan.
        """
        plan = self.load(create_if_missing=False, fallback=False)
        if not self.externally_modified:
            raise NothingToAcknowledgeError(
                f"{self.FILENAME} has no change made outside Maestro to acknowledge."
            )
        text = self.file_path.read_text(encoding="utf-8")
        self._record_hash(text)
        self._refresh_backup(text)
        self._clear_external()
        self.externally_modified = False
        self.load_warnings = []
        return plan

    def _restore_missing_from_backup(self) -> MilestonePlan | None:
        """Why: MAE-228 review: a deleted ``milestones.yaml`` made
        ``load(create_if_missing=True)`` write the default template (and then
        its backup) over the last good plan.
        What: when the plan file is missing and the backup validates, writes
        the backup back as the plan, records a ``plan_restored`` warning and
        returns the plan; None (nothing written) without a readable backup.
        Test: save a plan, delete the file, load -> the saved plan, the file
        equals the backup, one ``plan_restored:`` warning.
        """
        self.load_warnings = []
        self.read_failed = False
        if not self.backup_path.exists():
            return None
        try:
            plan, text = _read_plan_file(self.backup_path)
        except PlanUnreadableError as exc:
            logger.warning("Milestone plan backup %s is unreadable: %s", self.backup_path, exc)
            return None
        self._write_plan_text(text)
        self.load_warnings = [
            f"plan_restored: {self.FILENAME} was missing; restored the last good plan "
            f"from {self.backup_path.name}"
        ]
        logger.warning(
            "Milestone plan %s was missing; restored it from %s", self.file_path, self.backup_path
        )
        return plan

    def _load_backup(self, error: PlanUnreadableError) -> MilestonePlan:
        """What: the backup plan with a ``plan_unreadable`` warning recorded;
        re-raises *error* when there is no readable backup."""
        if not self.backup_path.exists():
            raise error
        try:
            plan, _ = _read_plan_file(self.backup_path)
        except PlanUnreadableError:
            logger.warning("Milestone plan backup %s is unreadable too", self.backup_path)
            raise error from None
        self.read_failed = True
        self.load_warnings = [f"plan_unreadable: {error.detail}"]
        logger.warning(
            "Milestone plan %s is unreadable; using the last good plan from %s: %s",
            self.file_path,
            self.backup_path,
            error.detail,
        )
        return plan

    def _refresh_backup(self, text: str, *, only_if_missing: bool = False) -> None:
        """What: writes *text* (a plan that validated) to the backup; with
        ``only_if_missing`` (a load) only when there is none yet, i.e. a plan
        saved before backups existed, so a read never replaces the last good
        copy. Never raises."""
        try:
            if only_if_missing and self.backup_path.exists():
                return
            _atomic_write_text(self.backup_path, text)
        except OSError as exc:
            logger.warning("Could not write milestone plan backup %s: %s", self.backup_path, exc)

    def _keep_unreadable(self) -> None:
        """What: before an unreadable plan file is replaced, keeps a copy of it
        as ``milestones.yaml.unreadable-<timestamp>`` (a new name per incident,
        so a later one never overwrites it) in ``unreadable_copy``."""
        if not self.file_path.exists():
            return
        stamp = datetime.now().strftime("%Y%m%dT%H%M%S%f")
        copy = self.open_maestro_dir / f"{self.FILENAME}{self.UNREADABLE_SUFFIX}-{stamp}"
        shutil.copyfile(self.file_path, copy)
        self.unreadable_copy = copy

    def restore_backup(self) -> MilestonePlan:
        """Why: MAE-228: the console's recovery path for an unreadable plan.
        What: keeps the current file as ``milestones.yaml.unreadable-<time>``, then
        atomically replaces it with the backup and returns that plan; a pending
        outside-edit record is cleared (MAE-234 review).
        ``FileNotFoundError`` without a backup; ``PlanUnreadableError`` when the
        backup does not validate either (nothing is changed then).
        Test: corrupt the plan, restore -> the file equals the backup and a
        fresh load has no warning.
        """
        if not self.backup_path.exists():
            raise FileNotFoundError(f"No milestone plan backup at {self.backup_path}")
        plan, text = _read_plan_file(self.backup_path)
        self._keep_unreadable()
        self._write_plan_text(text)
        self._clear_external()
        self.load_warnings = []
        self.read_failed = False
        self.externally_modified = False
        return plan

    def save(self, plan: MilestonePlan) -> None:
        """Validate, then atomically save the plan and refresh its backup.

        MAE-228: the serialized plan is parsed back exactly as :meth:`load`
        would; if that fails, ``InvalidPlanError`` is raised and neither the
        plan nor the backup is touched. After a load that fell back to the
        backup (``read_failed``), the save is refused with
        ``PlanUnreadableError``: an automatic update (the after-turn milestone
        advance, a REPL command) must not silently replace the unreadable file
        before the operator sees it; :meth:`restore_backup` is the way back.

        MAE-234 review: a file changed outside Maestro is first kept as
        ``milestones.yaml.external-<time>`` (see :meth:`_keep_external_edit`).
        """
        if self.read_failed:
            raise PlanUnreadableError(
                self.file_path,
                "refusing to overwrite an unreadable plan with an edit of its backup; "
                "restore the last good plan first (POST /api/milestones/restore)",
            )
        self.open_maestro_dir.mkdir(parents=True, exist_ok=True)
        plan.last_updated = utc_now()
        plan.schema_version = "2.0"
        try:
            text = yaml.safe_dump(plan.to_dict(), sort_keys=False, allow_unicode=True)
            _plan_from_raw(yaml.safe_load(text), self.file_path)
        except PlanUnreadableError as exc:
            raise InvalidPlanError(
                f"Refused to save an invalid milestone plan to {self.file_path}: {exc.detail}"
            ) from exc
        except Exception as exc:  # serialization of a model_construct()-ed object, etc.
            raise InvalidPlanError(
                f"Refused to save an invalid milestone plan to {self.file_path}: {exc}"
            ) from exc
        self._keep_external_edit()
        try:
            self._write_plan_text(text)
        except Exception as exc:
            raise RuntimeError(f"Failed to save milestone plan to {self.file_path}: {exc}") from exc
        self.read_failed = False
        self.load_warnings = []
        # MAE-234 review: while an outside edit is unacknowledged the backup
        # keeps the plan from before it, and the warning stays.
        self.externally_modified = bool(self.pending_external_copies())
        if not self.externally_modified:
            self._refresh_backup(text)

    def update(self, plan: MilestonePlan, *, auto_populate: bool = True) -> None:
        """Recompute summary, auto-populate work epics if ready, and save.

        ``auto_populate=False`` (the console API, MAE-205) only recomputes and
        saves: no ``docs/intake/epics.md``, no work epics, no ``dashboard.html``.
        """
        added = False
        if auto_populate:
            from open_maestro.milestones.auto_populate import (
                maybe_create_epics_doc,
                maybe_populate_work_epics,
            )

            maybe_create_epics_doc(plan, self.project_path)
            added, _ = maybe_populate_work_epics(plan, self.project_path)
        plan._recompute_summary()  # noqa: SLF001
        self.save(plan)

        if added:
            from open_maestro.milestones.auto_populate import maybe_export_dashboard

            maybe_export_dashboard(plan, self.project_path)

    def export_dashboard(self, plan: MilestonePlan) -> dict[str, Any]:
        """Return a client-safe dashboard projection."""
        from open_maestro.milestones.dashboard import _milestone_summary

        return {
            "project_id": plan.project_id,
            "project_name": plan.project_name or plan.project_id.replace("-", " ").title(),
            "overall_completion": plan.summary.overall_completion,
            "current_milestone": plan.summary.current_milestone_ids,
            "active_blockers": [
                {
                    "epic": b.epic_id,
                    "milestone": b.milestone_id,
                    "description": b.description,
                }
                for b in plan.summary.active_blockers
            ],
            "epics": [
                {
                    "id": epic.id,
                    "name": epic.name,
                    "completion": epic.completion(),
                    "milestones": [
                        {
                            "id": m.id,
                            "name": m.name,
                            "status": m.status.value,
                            "completion": m.completion(),
                            "summary": _milestone_summary(m),
                        }
                        for m in sorted(epic.milestones, key=lambda x: x.order)
                    ],
                }
                for epic in sorted(plan.epics, key=lambda x: x.order)
            ],
        }
