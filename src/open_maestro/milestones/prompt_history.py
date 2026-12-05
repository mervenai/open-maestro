"""Persistent run history for suggested playbook prompts.

Why: ``/next`` suggests reusable milestone prompts. Users want to see which
prompts they have already run (and when) while still being able to rerun them.
What: A small YAML-backed store keyed by ``epic_id/milestone_id/prompt_id``.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from open_maestro.timeutil import iso_z, parse_stored, utc_now

logger = logging.getLogger(__name__)


def _read_time(value: object) -> datetime:
    """Why: DN-e2.1-3: prompt history written before e2.1 holds naive local times.
    What: the stored ``last_run_at`` as aware UTC (naive read as local);
    ``ValueError`` when it is missing or not a time, as before.
    Test: tests/test_time_tz.py::test_naive_prompt_history_reads_as_local."""
    parsed = parse_stored(value, naive_as="local")
    if parsed is None:
        raise ValueError(f"last_run_at is not a timestamp: {value!r}")
    return parsed


@dataclass
class PromptRunRecord:
    """One prompt's run history."""

    epic_id: str
    milestone_id: str
    prompt_id: str
    prompt_title: str
    last_run_at: datetime
    run_count: int = 1
    edited: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "epic_id": self.epic_id,
            "milestone_id": self.milestone_id,
            "prompt_id": self.prompt_id,
            "prompt_title": self.prompt_title,
            "last_run_at": iso_z(self.last_run_at, naive_as="local"),
            "run_count": self.run_count,
            "edited": self.edited,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PromptRunRecord:
        return cls(
            epic_id=str(data.get("epic_id", "")),
            milestone_id=str(data.get("milestone_id", "")),
            prompt_id=str(data.get("prompt_id", "")),
            prompt_title=str(data.get("prompt_title", "")),
            last_run_at=_read_time(data.get("last_run_at")),
            run_count=int(data.get("run_count", 1)),
            edited=bool(data.get("edited", False)),
        )


@dataclass
class PromptRunHistory:
    """YAML-backed collection of prompt run records."""

    runs: dict[str, PromptRunRecord] = field(default_factory=dict)

    @staticmethod
    def _key(epic_id: str, milestone_id: str, prompt_id: str) -> str:
        return f"{epic_id}/{milestone_id}/{prompt_id}"

    def record(
        self,
        epic_id: str,
        milestone_id: str,
        prompt_id: str,
        prompt_title: str,
        edited: bool = False,
    ) -> PromptRunRecord:
        """Record that a prompt was run. Updates run_count and last_run_at."""
        key = self._key(epic_id, milestone_id, prompt_id)
        now = utc_now()
        if key in self.runs:
            existing = self.runs[key]
            existing.run_count += 1
            existing.last_run_at = now
            existing.edited = existing.edited or edited
            return existing

        record = PromptRunRecord(
            epic_id=epic_id,
            milestone_id=milestone_id,
            prompt_id=prompt_id,
            prompt_title=prompt_title,
            last_run_at=now,
            run_count=1,
            edited=edited,
        )
        self.runs[key] = record
        return record

    def get(self, epic_id: str, milestone_id: str, prompt_id: str) -> PromptRunRecord | None:
        return self.runs.get(self._key(epic_id, milestone_id, prompt_id))

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": "1.0",
            "runs": [r.to_dict() for r in self.runs.values()],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PromptRunHistory:
        """Why: MAE-280 (V3-01): one unreadable entry (a ``last_run_at`` that is
        not a time, or has no UTC form) made ``/api/prompts`` answer 500.
        What: the history of every readable entry; an unreadable one is
        logged and skipped.
        Test: tests/test_stored_time_routes.py (prompt history case)."""
        runs: dict[str, PromptRunRecord] = {}
        for item in data.get("runs", []):
            try:
                r = PromptRunRecord.from_dict(item)
            except (AttributeError, TypeError, ValueError) as exc:
                logger.warning("Skipping unreadable prompt history entry: %s", exc)
                continue
            runs[cls._key(r.epic_id, r.milestone_id, r.prompt_id)] = r
        return cls(runs=runs)


class PromptHistoryStore:
    """Load and save prompt run history to ``.open-maestro/prompt_history.yaml``."""

    FILENAME = "prompt_history.yaml"

    def __init__(self, project_path: str | Path):
        self.project_path = Path(project_path)
        self.file_path = self.project_path / ".open-maestro" / self.FILENAME

    def exists(self) -> bool:
        return self.file_path.exists()

    def load(self) -> PromptRunHistory:
        if not self.exists():
            return PromptRunHistory()
        try:
            raw = yaml.safe_load(self.file_path.read_text(encoding="utf-8")) or {}
        except Exception as exc:
            raise RuntimeError(
                f"Failed to load prompt history from {self.file_path}: {exc}"
            ) from exc
        return PromptRunHistory.from_dict(raw)

    def save(self, history: PromptRunHistory) -> None:
        self.file_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self.file_path.write_text(
                yaml.safe_dump(history.to_dict(), sort_keys=False, allow_unicode=True),
                encoding="utf-8",
            )
        except Exception as exc:
            raise RuntimeError(f"Failed to save prompt history to {self.file_path}: {exc}") from exc

    def record(
        self,
        epic_id: str,
        milestone_id: str,
        prompt_id: str,
        prompt_title: str,
        edited: bool = False,
    ) -> PromptRunRecord:
        """Load, record a run, and save atomically."""
        history = self.load()
        record = history.record(
            epic_id=epic_id,
            milestone_id=milestone_id,
            prompt_id=prompt_id,
            prompt_title=prompt_title,
            edited=edited,
        )
        self.save(history)
        return record

    def backfill_from_artifacts(self) -> int:
        """Create history records for prompts whose artifact files already exist.

        This lets ``/next`` show ``[Ran]`` for prompts that were executed before
        the run-history feature existed, or when the record was lost.  The
        artifact's modification time is used as the run timestamp.

        Returns the number of records added.
        """
        # Lazy imports avoid circular dependencies during package init.
        from open_maestro.milestones.models import MilestoneStatus
        from open_maestro.milestones.playbook import get_prompts_for_milestone
        from open_maestro.milestones.store import MilestoneStore

        history = self.load()
        added = 0
        try:
            store = MilestoneStore(self.project_path)
            if not store.exists():
                return 0
            plan = store.load()
        except Exception:
            return 0

        for epic in plan.epics:
            for milestone in epic.milestones:
                if milestone.status not in (
                    MilestoneStatus.IN_PROGRESS,
                    MilestoneStatus.COMPLETED,
                ):
                    continue
                try:
                    prompt_pairs = get_prompts_for_milestone(
                        self.project_path,
                        milestone.id,
                        plan=plan,
                        epic_id=epic.id,
                    )
                except Exception:
                    continue
                for template, _rendered in prompt_pairs:
                    if not template.artifact_target:
                        continue
                    target = self._resolve_artifact_glob(
                        template.artifact_target, epic.id, epic.name
                    )
                    matches = list(self.project_path.glob(target))
                    if not matches:
                        matches = list(self.project_path.rglob(target.lstrip("/")))
                    if matches:
                        mtime = max(m.stat().st_mtime for m in matches)
                        run_at = datetime.fromtimestamp(mtime, UTC)
                        key = PromptRunHistory._key(epic.id, milestone.id, template.id)
                        if key not in history.runs:
                            history.runs[key] = PromptRunRecord(
                                epic_id=epic.id,
                                milestone_id=milestone.id,
                                prompt_id=template.id,
                                prompt_title=template.title,
                                last_run_at=run_at,
                                run_count=1,
                                edited=False,
                            )
                            added += 1
        if added:
            self.save(history)
        return added

    @staticmethod
    def _resolve_artifact_glob(target: str, epic_id: str, epic_name: str) -> str:
        """Turn an artifact target with placeholders into a glob pattern."""
        # Replace known placeholders with wildcards so existing files are found
        # regardless of when they were created.
        result = target.replace("{date}", "*")
        result = result.replace("{epic_id}", epic_id or "*")
        result = result.replace("{epic_name}", "*")
        return result


def format_run_indicator(record: PromptRunRecord | None) -> str:
    """Return a short human-readable 'Ran' label for a prompt."""
    if record is None:
        return ""
    # A terminal label: local wall time (stored values are UTC, DN-e2.1-3).
    when = record.last_run_at.astimezone().strftime("%Y-%m-%d %H:%M")
    if record.run_count > 1:
        return f" [Ran {record.run_count}x, last {when}]"
    return f" [Ran {when}]"
