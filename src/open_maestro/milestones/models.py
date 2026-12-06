"""Pydantic models for milestone-guided project lifecycle.

Taxonomy (schema version 2.0):

    MilestonePlan
    └── epics: list[Epic]          # workstreams / features / tracks
        └── milestones: list[Milestone]   # 8 standard lifecycle milestones

A project has one or more epics. Each epic contains the same lifecycle
milestones (e.g. Intake & Discovery, Implementation, QA & Integration, etc.).
There are no project-level milestones.
"""

from __future__ import annotations

from datetime import MAXYEAR, UTC, date, datetime
from enum import Enum
from typing import Annotated, Any

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    field_serializer,
    field_validator,
    model_validator,
)

from open_maestro.timeutil import parse_stored, utc_now


def _plan_time(value: datetime) -> datetime:
    """Why: MAE-280 (V3-01): ``9999-12-31T23:59:59-05:00`` has no UTC form, and
    the OverflowError it raised escaped validation: one such value in
    ``milestones.yaml`` made the board and Launch answer 500.
    What: *value* as aware UTC (naive read as local, DN-e2.1-3); a value
    beyond the calendar's edge is clamped to that edge.
    Test: _plan_time(datetime.fromisoformat("9999-12-31T23:59:59-05:00")) ==
    datetime.max.replace(tzinfo=UTC)."""
    parsed = parse_stored(value, naive_as="local")
    if parsed is not None:
        return parsed
    return (datetime.max if value.year == MAXYEAR else datetime.min).replace(tzinfo=UTC)


#: A plan timestamp: written as UTC ``Z``; a naive value stored before e2.1 is
#: local time (DN-e2.1-3), so every loaded value is aware UTC.
PlanTime = Annotated[datetime, AfterValidator(_plan_time)]


class MilestoneStatus(str, Enum):  # noqa: UP042 - StrEnum changes str()/format() output
    """Allowed milestone/epic statuses."""

    NOT_STARTED = "not_started"
    IN_PROGRESS = "in_progress"
    BLOCKED = "blocked"
    COMPLETED = "completed"
    SKIPPED = "skipped"


class Artifact(BaseModel):
    """A deliverable or document associated with a milestone."""

    #: Response schema (console contract, DN-e2-10): defaulted fields are always sent.
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    path: str
    required: bool = True
    detected: bool = False
    description: str = ""


class Blocker(BaseModel):
    """A recorded impediment to milestone/epic progress."""

    #: Response schema (console contract, DN-e2-10): defaulted fields are always sent.
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    id: str = Field(default_factory=lambda: datetime.now().isoformat())
    description: str
    epic_id: str
    milestone_id: str | None = None
    created_at: PlanTime = Field(default_factory=utc_now)
    resolved_at: PlanTime | None = None


class Milestone(BaseModel):
    """A single lifecycle milestone inside an epic."""

    #: Response schema (console contract, DN-e2-10): defaulted fields are always sent.
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    id: str = Field(..., pattern=r"^[a-z0-9_-]+$")
    name: str
    order: int = Field(..., ge=1)
    weight: int = Field(..., ge=0, le=100)
    client_visible: bool = True
    status: MilestoneStatus = MilestoneStatus.NOT_STARTED
    progress: int | None = Field(None, ge=0, le=100)
    started_at: date | None = None
    completed_at: date | None = None
    artifacts: list[Artifact] = Field(default_factory=list)
    exit_criteria: list[str] = Field(default_factory=list)
    #: The criteria the operator ticked (DN-e2.1-2): only these show ✓. A plan
    #: written before e2.1 has none, so nothing reads as verified (MAE-275).
    exit_criteria_met: list[str] = Field(default_factory=list)
    blockers: list[Blocker] = Field(default_factory=list)
    notes: str = ""

    @model_validator(mode="after")
    def _dates_consistent(self) -> Milestone:
        if self.completed_at and self.started_at and self.completed_at < self.started_at:
            raise ValueError("completed_at cannot be before started_at")
        known = self.known_criteria_met(self.exit_criteria_met)
        if known != self.exit_criteria_met:  # assign only on change: keeps fields_set exact
            self.exit_criteria_met = known
        return self

    def known_criteria_met(self, met: list[str]) -> list[str]:
        """Why: a tick must name a criterion the milestone still defines (a
        criterion renamed or removed by hand would otherwise count as verified).
        What: the entries of *met* that are in ``exit_criteria``, once each, in
        criteria order. Test: test_milestones.py
        ``test_unknown_entries_are_dropped_on_read_and_write``.
        """
        ticked = set(met)
        return [c for c in dict.fromkeys(self.exit_criteria) if c in ticked]

    @field_serializer("exit_criteria_met")
    def _serialize_met(self, met: list[str]) -> list[str]:
        """What: drops unknown ticks on write too (``to_dict``, API bodies)."""
        return self.known_criteria_met(met)

    def unverified_criteria(self) -> list[str]:
        """Why/What: the exit criteria the operator has not ticked (DN-e2.1-2).
        Test: 3 criteria with 1 ticked -> the other 2."""
        ticked = set(self.exit_criteria_met)
        return [c for c in dict.fromkeys(self.exit_criteria) if c not in ticked]

    def completion(self) -> int:
        """Return 0-100 completion for this milestone.

        Why: a flat 50% for any started milestone overstates early work.
        What: completed=100, not_started/skipped=0; otherwise the explicit
        ``progress`` when set, else 50 (back-compat for plans without it).
        Test: in_progress with progress=12 -> 12; without progress -> 50;
        completed with a stale progress=30 -> 100.
        """
        if self.status == MilestoneStatus.COMPLETED:
            return 100
        if self.status in (MilestoneStatus.NOT_STARTED, MilestoneStatus.SKIPPED):
            return 0
        return 50 if self.progress is None else self.progress


def weighted_completion(milestones: list[Milestone]) -> int:
    """Return the weight-weighted 0-100 completion of non-skipped milestones.

    Why: epic and overall percentages must use one rule, or they disagree.
    What: floor(sum(weight * completion) / sum(weight)) over non-skipped
    milestones, flooring once; plain mean when all weights are 0; 0 if none.
    Test: weights 10 (completed) + 30 (not started) -> 25; all skipped -> 0.
    """
    active = [m for m in milestones if m.status != MilestoneStatus.SKIPPED]
    if not active:
        return 0
    total_weight = sum(m.weight for m in active)
    if total_weight == 0:
        return sum(m.completion() for m in active) // len(active)
    return sum(m.weight * m.completion() for m in active) // total_weight


class Epic(BaseModel):
    """A parallel workstream / feature track containing lifecycle milestones."""

    #: Response schema (console contract, DN-e2-10): defaulted fields are always sent.
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    id: str = Field(..., pattern=r"^[a-z0-9_-]+$")
    name: str
    order: int = Field(..., ge=1)
    status: MilestoneStatus = MilestoneStatus.NOT_STARTED
    milestones: list[Milestone] = Field(default_factory=list)
    notes: str = ""

    @field_validator("milestones")
    @classmethod
    def _milestone_orders_unique(cls, milestones: list[Milestone]) -> list[Milestone]:
        orders = [m.order for m in milestones]
        if len(orders) != len(set(orders)):
            raise ValueError("Milestone orders must be unique within an epic")
        return milestones

    def completion(self) -> int:
        """Return 0-100 completion weighted by milestone weight (skipped excluded)."""
        return weighted_completion(self.milestones)

    def get_milestone(self, milestone_id: str) -> Milestone | None:
        """Return a milestone by ID within this epic."""
        for milestone in self.milestones:
            if milestone.id == milestone_id:
                return milestone
        return None


class Summary(BaseModel):
    """Computed rollup of milestone plan state."""

    #: Response schema (console contract, DN-e2-10): defaulted fields are always sent.
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    overall_completion: int = Field(0, ge=0, le=100)
    # Weight of completed / all non-skipped milestones, over the same set as
    # overall_completion, so "N of M weight done" agrees with it (MAE-205).
    completed_weight: int = 0
    total_weight: int = 0
    current_milestone_ids: list[str] = Field(default_factory=list)
    next_milestone_ids: list[str] = Field(default_factory=list)
    active_blockers: list[Blocker] = Field(default_factory=list)
    client_ready: bool = False


class MilestonePlan(BaseModel):
    """Full milestone plan for a project."""

    #: Response schema (console contract, DN-e2-10): defaulted fields are always sent.
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    project_id: str = Field(..., pattern=r"^[a-z0-9_-]+$")
    project_name: str = ""
    project_path: str = ""
    schema_version: str = "2.0"
    last_updated: PlanTime = Field(default_factory=utc_now)
    epics: list[Epic] = Field(default_factory=list)
    summary: Summary = Field(default_factory=Summary)

    @field_validator("epics")
    @classmethod
    def _epic_orders_unique(cls, epics: list[Epic]) -> list[Epic]:
        orders = [e.order for e in epics]
        if len(orders) != len(set(orders)):
            raise ValueError("Epic orders must be unique")
        return epics

    @model_validator(mode="after")
    def _recompute_summary(self) -> MilestonePlan:
        self.summary = self._compute_summary()
        return self

    def _compute_summary(self) -> Summary:
        all_milestones: list[tuple[str, Milestone]] = []
        for epic in self.epics:
            for milestone in epic.milestones:
                all_milestones.append((epic.id, milestone))

        active = [
            (epic_id, m) for epic_id, m in all_milestones if m.status != MilestoneStatus.SKIPPED
        ]
        overall = weighted_completion([m for _, m in active])

        current = [
            f"{epic_id}/{m.id}" for epic_id, m in active if m.status == MilestoneStatus.IN_PROGRESS
        ]

        ordered = sorted(
            active,
            key=lambda item: (
                next((e.order for e in self.epics if e.id == item[0]), 0),
                item[1].order,
            ),
        )
        next_ids: list[str] = []
        for epic_id, m in ordered:
            if m.status == MilestoneStatus.NOT_STARTED:
                next_ids.append(f"{epic_id}/{m.id}")
                break

        active_blockers = [
            b for _, m in all_milestones for b in m.blockers if b.resolved_at is None
        ]

        return Summary(
            overall_completion=overall,
            completed_weight=sum(
                m.weight for _, m in active if m.status == MilestoneStatus.COMPLETED
            ),
            total_weight=sum(m.weight for _, m in active),
            current_milestone_ids=current,
            next_milestone_ids=next_ids,
            active_blockers=active_blockers,
            # Ready only when every non-skipped milestone is completed; derived
            # from statuses, not the floored percentage, and false when empty.
            client_ready=bool(active)
            and all(m.status == MilestoneStatus.COMPLETED for _, m in active),
        )

    def get_epic(self, epic_id: str) -> Epic | None:
        """Return an epic by ID, or None if not found."""
        for epic in self.epics:
            if epic.id == epic_id:
                return epic
        return None

    def get_milestone(self, epic_id: str, milestone_id: str) -> Milestone | None:
        """Return a milestone by epic ID and milestone ID."""
        epic = self.get_epic(epic_id)
        if epic is None:
            return None
        return epic.get_milestone(milestone_id)

    def find_milestone(self, milestone_id: str) -> tuple[Epic, Milestone] | None:
        """Find the first milestone matching *milestone_id* across all epics."""
        for epic in self.epics:
            milestone = epic.get_milestone(milestone_id)
            if milestone is not None:
                return epic, milestone
        return None

    def to_dict(self) -> dict[str, Any]:
        """Serialize to a dictionary."""
        return self.model_dump(mode="json", exclude_none=True)
