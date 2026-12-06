"""Typed, drift-guarded mutations of a project's milestone plan.

Why: the maestro MCP server (and any other out-of-band writer) mutates
``milestones.yaml`` through this module so the invariants the
milestones-authoring skill documents as prose — dated one-line state deltas,
stable blocker ids, summary recomputed from the milestone tree — are enforced
in code, not by discipline.

Every mutation follows the same three-step shape:

1. :func:`open_session` — load the plan and remember the file's mtime.
2. mutate the plan through the typed helpers below;
3. :func:`commit` — refuse to save if the file changed on disk since step 1
   (another maestro session or editor wrote in between), else recompute the
   summary and save.

Each helper returns a result dict that includes a ``memory`` line — a compact,
dated narrative suitable for the project memory store — so state and story can
advance together from a single call.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from open_maestro.events.redact import redact_text
from open_maestro.milestones.auto_populate import build_work_epic
from open_maestro.milestones.models import Blocker, Milestone, MilestonePlan, MilestoneStatus
from open_maestro.milestones.store import MilestoneStore
from open_maestro.timeutil import to_utc

# Mirrors the ``Epic.id`` field pattern in models.py; checked up front so the
# caller gets a one-line reason instead of a pydantic dump.
_EPIC_ID_RE = re.compile(r"^[a-z0-9_-]+$")


class DriftError(RuntimeError):
    """The plan file changed on disk between load and save."""


class NoPlanError(RuntimeError):
    """The project has no milestone plan to mutate."""


class UnknownRefError(ValueError):
    """An epic, milestone, or blocker id did not resolve."""


class InvalidEpicError(ValueError):
    """A new epic was rejected: bad id/name, duplicate id, or duplicate order."""


class UnknownCriterionError(ValueError):
    """An exit criterion that the milestone does not define."""


@dataclass
class MutationSession:
    """A loaded plan plus the disk state it was loaded from."""

    store: MilestoneStore
    plan: MilestonePlan
    baseline_mtime: float

    @property
    def project_path(self) -> Path:
        return self.store.project_path


def open_session(project_path: str | Path, *, fallback: bool = False) -> MutationSession:
    """Load the plan for mutation, snapshotting the file mtime.

    Unlike :meth:`MilestoneStore.load` with its defaults, this does NOT
    create a default plan when none exists — out-of-band writers should not
    bootstrap a project.

    MAE-228: an unreadable plan raises ``PlanUnreadableError`` rather than
    loading the backup, so an edit cannot silently replace the bad file; a
    caller that only reads may pass ``fallback=True`` to get the last good plan.
    """
    store = MilestoneStore(Path(project_path))
    try:
        mtime = store.file_path.stat().st_mtime
        plan = store.load(create_if_missing=False, fallback=fallback)
    except FileNotFoundError as exc:  # includes MilestoneNotInitialized
        raise NoPlanError(
            f"No milestone plan at {store.file_path}. "
            "Run maestro in the project first to initialize one."
        ) from exc
    return MutationSession(store=store, plan=plan, baseline_mtime=mtime)


def commit(session: MutationSession, *, auto_populate: bool = True) -> None:
    """Save the plan unless the file drifted on disk since the session opened.

    ``auto_populate`` is passed to :meth:`MilestoneStore.update`; the console
    API passes False so a status change has no epic/dashboard side effects
    (MAE-205). The REPL and MCP keep the default.
    """
    current = session.store.file_path.stat().st_mtime
    if current != session.baseline_mtime:
        raise DriftError(
            f"{session.store.file_path} changed on disk since it was read "
            "(another maestro session or editor saved in between). "
            "Re-open the session and retry."
        )
    # recomputes summary, then saves
    session.store.update(session.plan, auto_populate=auto_populate)
    session.baseline_mtime = session.store.file_path.stat().st_mtime


def _parse_day(when: str | date | None) -> datetime:
    if when is None:
        return datetime.combine(date.today(), datetime.min.time())
    if isinstance(when, datetime):
        return when
    if isinstance(when, date):
        return datetime.combine(when, datetime.min.time())
    return datetime.combine(date.fromisoformat(when), datetime.min.time())


def _find_blocker(plan: MilestonePlan, blocker_id: str) -> tuple[str, Any, Blocker] | None:
    for epic in plan.epics:
        for milestone in epic.milestones:
            for blocker in milestone.blockers:
                if blocker.id == blocker_id:
                    return epic.id, milestone, blocker
    return None


def active_blockers(session: MutationSession) -> list[dict[str, Any]]:
    """Flattened active blockers in dashboard order."""
    rows: list[dict[str, Any]] = []
    for epic in session.plan.epics:
        for milestone in epic.milestones:
            for blocker in milestone.blockers:
                if blocker.resolved_at is None:
                    rows.append(
                        {
                            "id": blocker.id,
                            "epic": epic.id,
                            "milestone": milestone.id,
                            "description": blocker.description,
                            "created_at": blocker.created_at.astimezone().date().isoformat(),
                        }
                    )
    return rows


def compact_state(session: MutationSession) -> str:
    """A context-cheap project summary for agent prompts."""
    plan = session.plan
    lines = [
        f"project: {plan.project_name or plan.project_id} "
        f"({plan.summary.overall_completion}% complete, {len(plan.epics)} epic(s))"
    ]
    if plan.summary.current_milestone_ids:
        lines.append("current: " + ", ".join(plan.summary.current_milestone_ids))
    if plan.summary.next_milestone_ids:
        lines.append("next: " + ", ".join(plan.summary.next_milestone_ids))
    for epic in plan.epics:
        parts = []
        for m in epic.milestones:
            mark = {
                MilestoneStatus.COMPLETED: "done",
                MilestoneStatus.IN_PROGRESS: "active",
                MilestoneStatus.BLOCKED: "blocked",
                MilestoneStatus.SKIPPED: "skipped",
                MilestoneStatus.NOT_STARTED: "todo",
            }[m.status]
            parts.append(f"{m.id}({mark})")
        lines.append(f"- {epic.id}: " + " ".join(parts))
    blockers = active_blockers(session)
    lines.append(f"active blockers ({len(blockers)}):")
    for b in blockers:
        lines.append(f"- [{b['epic']}/{b['milestone']}] {b['id']}: {b['description']}")
    return "\n".join(lines)


def add_blocker(
    session: MutationSession,
    epic_id: str,
    milestone_id: str,
    description: str,
) -> dict[str, Any]:
    """Record a new active blocker on a milestone (summary mirrors on commit)."""
    epic = session.plan.get_epic(epic_id)
    if epic is None:
        raise UnknownRefError(f"Unknown epic '{epic_id}'.")
    milestone = session.plan.get_milestone(epic_id, milestone_id)
    if milestone is None:
        raise UnknownRefError(f"Unknown milestone '{milestone_id}' in epic '{epic_id}'.")
    blocker = Blocker(description=description.strip(), epic_id=epic_id, milestone_id=milestone_id)
    milestone.blockers.append(blocker)
    if milestone.status == MilestoneStatus.NOT_STARTED:
        milestone.status = MilestoneStatus.BLOCKED
    day = date.today().isoformat()
    return {
        "blocker_id": blocker.id,
        "location": f"{epic_id}/{milestone_id}",
        "memory": (
            f"{session.plan.project_id}: blocker added on {epic_id}/{milestone_id} "
            f"({day}): {description.strip()}"
        ),
    }


def resolve_blocker(
    session: MutationSession,
    blocker_id: str,
    resolution: str,
    when: str | date | None = None,
) -> dict[str, Any]:
    """Mark a blocker resolved, appending the dated resolution to its description."""
    found = _find_blocker(session.plan, blocker_id)
    if found is None:
        known = sorted(b["id"] for b in active_blockers(session))
        raise UnknownRefError(f"No blocker with id '{blocker_id}'. Active blocker ids: {known}")
    epic_id, _milestone, blocker = found
    if blocker.resolved_at is not None:
        raise UnknownRefError(
            f"Blocker '{blocker_id}' is already resolved "
            f"({blocker.resolved_at.astimezone().date().isoformat()})."
        )
    resolved_at = _parse_day(when)
    blocker.resolved_at = to_utc(resolved_at, naive_as="local")
    day = resolved_at.date().isoformat()
    note = resolution.strip()
    blocker.description = f"{blocker.description} Resolved {day}: {note}"
    return {
        "blocker_id": blocker.id,
        "location": f"{epic_id}/{blocker.milestone_id}",
        "resolved_at": day,
        "memory": (
            f"{session.plan.project_id}: blocker {blocker_id} on "
            f"{epic_id}/{blocker.milestone_id} resolved ({day}): {note}"
        ),
    }


def _append_note(milestone: Milestone, day: str, text: str) -> None:
    """What: appends ``[day] text`` to ``milestone.notes`` (space-separated)."""
    sep = " " if milestone.notes else ""
    milestone.notes = f"{milestone.notes}{sep}[{day}] {text}"


def add_milestone_note(
    session: MutationSession,
    epic_id: str,
    milestone_id: str,
    text: str,
    when: str | date | None = None,
) -> dict[str, Any]:
    """Append a dated one-line note to a milestone.

    Why: MAE-234 review: skills told agents to add dated ``notes:`` entries by
    editing ``milestones.yaml``; agents may not write ``.open-maestro/``, so
    the MCP server needs a typed way to record a note (validated, drift-guarded,
    backed up like every other mutation).
    What: appends ``[YYYY-MM-DD] <text>`` to the milestone's ``notes``; raises
    ``UnknownRefError`` for an unknown epic/milestone and ``ValueError`` for an
    empty or multi-line text.
    Test: add_milestone_note(s, "default", "build-planning", "v1.2 frozen",
    when="2026-10-24"); commit -> reloaded notes end with "[2026-10-24] v1.2 frozen".
    """
    note_text = text.strip()
    if not note_text or "\n" in note_text:
        raise ValueError("A milestone note is one non-empty line.")
    milestone = session.plan.get_milestone(epic_id, milestone_id)
    if milestone is None:
        raise UnknownRefError(f"Unknown milestone '{milestone_id}' in epic '{epic_id}'.")
    day = _parse_day(when).date().isoformat()
    _append_note(milestone, day, note_text)
    return {
        "epic": epic_id,
        "milestone": milestone_id,
        "day": day,
        "memory": (
            f"{session.plan.project_id}: note on {epic_id}/{milestone_id} ({day}): {note_text}"
        ),
    }


def set_exit_criterion(
    session: MutationSession,
    epic_id: str,
    milestone_id: str,
    criterion: str,
    met: bool,
) -> dict[str, Any]:
    """Tick or untick one exit criterion of a milestone.

    Why: DN-e2.1-2 / MAE-275: a criterion is a human claim with nothing to
    detect, so it counts as verified only when the operator ticks it.
    What: adds *criterion* to (or removes it from) ``exit_criteria_met``;
    raises ``UnknownRefError`` for an unknown milestone and
    ``UnknownCriterionError`` for a criterion the milestone does not define.
    The caller commits (drift-guarded).
    Test: tests/test_milestones.py::TestExitCriteriaMet round trip.
    """
    milestone = session.plan.get_milestone(epic_id, milestone_id)
    if milestone is None:
        raise UnknownRefError(f"Unknown milestone '{milestone_id}' in epic '{epic_id}'.")
    if criterion not in milestone.exit_criteria:
        raise UnknownCriterionError(
            f"'{epic_id}/{milestone_id}' has no exit criterion '{criterion}'."
        )
    others = [c for c in milestone.exit_criteria_met if c != criterion]
    ticked = [*others, criterion] if met else others
    milestone.exit_criteria_met = milestone.known_criteria_met(ticked)
    day = date.today().isoformat()
    return {
        "epic": epic_id,
        "milestone": milestone_id,
        "criterion": criterion,
        "met": met,
        "exit_criteria_met": list(milestone.exit_criteria_met),
        "memory": (
            f"{session.plan.project_id}: exit criterion on {epic_id}/{milestone_id} "
            f"{'ticked' if met else 'unticked'} ({day}): {criterion}"
        ),
    }


def unverified_note(milestone: Milestone) -> str:
    """Why: DN-e2.1-2: completing with unticked criteria is allowed, but the
    plan must say so rather than imply every criterion holds.
    What: "completed with N of M exit criteria unverified" (N unticked), or ""
    when every criterion is ticked or none is defined.
    Test: 3 criteria, 1 ticked -> "completed with 2 of 3 exit criteria unverified".
    """
    unticked = len(milestone.unverified_criteria())
    if not unticked:
        return ""
    total = len(dict.fromkeys(milestone.exit_criteria))  # a duplicated criterion counts once
    return f"completed with {unticked} of {total} exit criteria unverified"


def note_completion(milestone: Milestone, day: str, reason: str | None = None) -> list[str]:
    """Why: the console, the REPL and the MCP server must record a completion
    the same way (MAE-275/AC4, MAE-242/AC2).
    What: appends the dated ``unverified_note`` and, given a *reason* (a
    force-complete), "force-completed: <reason>" with secrets redacted
    (MAE-282: the plan is not a place for a pasted key); returns the texts
    appended.
    Test: tests/test_milestones.py::TestExitCriteriaMet note cases.
    """
    texts = [t for t in (unverified_note(milestone),) if t]
    reason_text = redact_text(" ".join((reason or "").split()))
    if reason_text:
        texts.append(f"force-completed: {reason_text}")
    for text in texts:
        _append_note(milestone, day, text)
    return texts


def set_milestone_status(
    session: MutationSession,
    epic_id: str,
    milestone_id: str,
    status: str,
    note: str | None = None,
    when: str | date | None = None,
    reason: str | None = None,
) -> dict[str, Any]:
    """Flip a milestone status, appending an optional dated one-line note.

    A transition to completed also records ``note_completion`` (the
    unverified exit criteria and a force *reason*).
    """
    try:
        new_status = MilestoneStatus(status)
    except ValueError as exc:
        allowed = ", ".join(s.value for s in MilestoneStatus)
        raise UnknownRefError(f"Invalid status '{status}'. Use one of: {allowed}") from exc
    milestone = session.plan.get_milestone(epic_id, milestone_id)
    if milestone is None:
        raise UnknownRefError(f"Unknown milestone '{milestone_id}' in epic '{epic_id}'.")
    day_dt = _parse_day(when)
    day = day_dt.date().isoformat()
    old_status = milestone.status
    milestone.status = new_status
    if new_status == MilestoneStatus.IN_PROGRESS and milestone.started_at is None:
        milestone.started_at = day_dt.date()
    if new_status == MilestoneStatus.COMPLETED:
        milestone.completed_at = day_dt.date()
    note_text = note.strip() if note else ""
    if note_text:
        _append_note(milestone, day, note_text)
    if new_status == MilestoneStatus.COMPLETED and old_status != MilestoneStatus.COMPLETED:
        recorded = note_completion(milestone, day, reason)
        note_text = "; ".join([t for t in (note_text,) if t] + recorded)
    epic = session.plan.get_epic(epic_id)
    if (
        epic is not None
        and new_status == MilestoneStatus.IN_PROGRESS
        and epic.status == MilestoneStatus.NOT_STARTED
    ):
        epic.status = MilestoneStatus.IN_PROGRESS
    return {
        "epic": epic_id,
        "milestone": milestone_id,
        "old_status": old_status.value,
        "status": new_status.value,
        "memory": (
            f"{session.plan.project_id}: milestone {epic_id}/{milestone_id} "
            f"{old_status.value} -> {new_status.value} ({day})"
            + (f": {note_text}" if note_text else "")
        ),
    }


def add_epic(
    session: MutationSession,
    epic_id: str,
    name: str,
    order: int | None = None,
    skip_intake: bool = True,
    description: str | None = None,
) -> dict[str, Any]:
    """Append a work epic scaffolded with the 8 standard lifecycle milestones.

    Why: phase epics (e0..e3 in the operator-console build plan) were only
    addable by hand-editing ``milestones.yaml``; this makes it a typed,
    drift-guarded mutation shared by the MCP server and the REPL.
    What: validates ``epic_id`` against ``^[a-z0-9_-]+$`` and uniqueness,
    auto-assigns ``order = max(existing) + 1`` when None, rejects a duplicate
    or < 1 order, builds the epic via ``auto_populate.build_work_epic`` (with
    ``intake-discovery``/``execution-planning`` SKIPPED when ``skip_intake``),
    stores ``description`` as the epic notes, and re-validates the whole plan.
    The summary is recomputed by :func:`commit`.
    Test: open a session on a 1-epic plan, ``add_epic(s, "e1-x", "X")``,
    ``commit(s)``; the reloaded plan has 2 epics, the new one with order 2 and
    8 milestones; a second call with ``"e1-x"`` raises InvalidEpicError.
    """
    epic_id = epic_id.strip()
    name = name.strip()
    if not _EPIC_ID_RE.match(epic_id):
        raise InvalidEpicError(
            f"Invalid epic id '{epic_id}': use lowercase letters, digits, '-' or '_' "
            "(pattern ^[a-z0-9_-]+$)."
        )
    if not name:
        raise InvalidEpicError("Epic name must not be empty.")
    plan = session.plan
    if plan.get_epic(epic_id) is not None:
        raise InvalidEpicError(f"Epic '{epic_id}' already exists.")
    taken = {e.order for e in plan.epics}
    if order is None:
        order = max(taken, default=0) + 1
    elif order < 1:
        raise InvalidEpicError(f"Invalid epic order {order}: must be >= 1.")
    elif order in taken:
        holder = next(e.id for e in plan.epics if e.order == order)
        raise InvalidEpicError(f"Epic order {order} is already used by '{holder}'.")

    epic = build_work_epic(
        epic_id,
        name,
        order,
        skip_intake=skip_intake,
        notes=description.strip() if description else "",
    )
    plan.epics.append(epic)
    try:
        # List appends bypass field validators; re-run the full plan validation.
        MilestonePlan.model_validate(plan.model_dump())
    except ValidationError as exc:
        plan.epics.remove(epic)
        raise InvalidEpicError(f"Plan invalid after adding '{epic_id}': {exc}") from exc

    day = date.today().isoformat()
    skipped = [m.id for m in epic.milestones if m.status == MilestoneStatus.SKIPPED]
    return {
        "epic": epic.id,
        "name": epic.name,
        "order": epic.order,
        "milestones": [{"id": m.id, "status": m.status.value} for m in epic.milestones],
        "memory": (
            f"{plan.project_id}: epic {epic.id} ('{epic.name}', order {epic.order}) "
            f"added ({day})" + (f"; skipped: {', '.join(skipped)}" if skipped else "")
        ),
    }
