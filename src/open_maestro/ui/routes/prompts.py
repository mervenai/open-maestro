"""``GET /api/prompts?milestone=``: the Launch screen's prompt cards (MAE-123).

Read-only: the plan is loaded with ``create_if_missing=False`` (an uninitialised
project answers ``404 not_initialized`` and nothing is written), and the target
milestone comes from ``milestones.commands.next_milestone_target``, the pure
part of ``/next``. Unlike ``/next``, gated prompts are listed too, with
``after_satisfied: false``, so the operator sees what unlocks next.

Each prompt carries its declared inputs (``key``, ``label``, the template
``default`` and the ``remembered`` answer from ``prompt_inputs.yaml``) and a
``history`` summary: ``last_run_at`` from ``prompt_history.yaml`` (else the
newest run record), and ``status``/``cost`` from the newest run record with that
``prompt_id``.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from open_maestro.milestones.commands import (
    list_milestone_prompts,
    next_milestone_target,
    resolve_milestone_ref,
)
from open_maestro.milestones.models import MilestonePlan
from open_maestro.milestones.playbook import PromptTemplate, get_prompts_for_milestone
from open_maestro.milestones.prompt_history import PromptHistoryStore, PromptRunHistory
from open_maestro.milestones.store import MilestoneNotInitialized, MilestoneStore
from open_maestro.timeutil import iso_z
from open_maestro.turns.flows import load_prompt_inputs
from open_maestro.turns.records import RunRecord, RunRecordStore
from open_maestro.ui.auth import error_response
from open_maestro.ui.contract import PromptList
from open_maestro.ui.routes.milestones import NOT_INITIALIZED, PLAN_UNREADABLE

router = APIRouter(prefix="/api")

UNKNOWN_MILESTONE = "unknown_milestone"
_RECORDS_SCANNED = 200


class PromptNotFound(LookupError):  # noqa: N818 - reads as a status
    """Why/What: no milestone of the plan offers this prompt id (404 unknown_prompt).
    Test: find_prompt(root, "nope") raises it."""


@dataclass(frozen=True)
class FoundPrompt:
    """Why/What: a playbook prompt resolved against the plan: its template, the
    rendered text and where it lives. Test: find_prompt(root, "design-001").epic_id."""

    template: PromptTemplate
    rendered: str
    epic_id: str
    milestone_id: str


def _load_plan(root: Path) -> MilestonePlan:
    """What: the plan without creating it (MilestoneNotInitialized when absent)."""
    return MilestoneStore(root).load(create_if_missing=False)


def find_prompt(root: Path, prompt_id: str) -> FoundPrompt:
    """Why: ``POST /api/runs {prompt_id}`` needs the rendered text and milestone.
    What: searches the /next target milestone first, then every milestone in
    plan order; raises PromptNotFound when none offers ``prompt_id``.
    Raises MilestoneNotInitialized for a project without a plan.
    Test: the bundled playbook's "design-001" resolves to the design milestone.
    """
    plan = _load_plan(root)
    order: list[tuple[str, str]] = []
    target = next_milestone_target(plan)
    if target is not None:
        order.append((target[0], target[1].id))
    for epic in sorted(plan.epics, key=lambda e: e.order):
        for milestone in sorted(epic.milestones, key=lambda m: m.order):
            if (epic.id, milestone.id) not in order:
                order.append((epic.id, milestone.id))
    for epic_id, milestone_id in order:
        for template, rendered in get_prompts_for_milestone(
            root, milestone_id, plan=plan, epic_id=epic_id
        ):
            if template.id == prompt_id:
                return FoundPrompt(template, rendered, epic_id, milestone_id)
    raise PromptNotFound(f"No milestone in this project's playbook offers prompt {prompt_id!r}.")


def _latest_records(root: Path) -> dict[str, RunRecord]:
    """Why/What: newest run record per ``prompt_id`` (one directory scan).
    Test: two runs of design-001 -> the later one."""
    latest: dict[str, RunRecord] = {}
    for record in RunRecordStore(root).list_recent(limit=_RECORDS_SCANNED):
        if record.prompt_id and record.prompt_id not in latest:
            latest[record.prompt_id] = record
    return latest


def _history(
    history: PromptRunHistory,
    record: RunRecord | None,
    epic_id: str,
    milestone_id: str,
    prompt_id: str,
) -> dict[str, Any] | None:
    """Why/What: ``{last_run_at, status, cost, run_count}`` or None when never run.
    Test: prompt history only -> status None, run_count from the history."""
    ran = history.get(epic_id, milestone_id, prompt_id)
    if ran is None and record is None:
        return None
    when = ran.last_run_at if ran is not None else record.started if record is not None else None
    last_run_at = iso_z(when) if when is not None else None
    return {
        "last_run_at": last_run_at,
        "status": str(record.status) if record is not None else None,
        "cost": record.cost if record is not None else None,
        "run_count": ran.run_count if ran is not None else 1,
    }


def _inputs(template: PromptTemplate, remembered: dict[str, str]) -> list[dict[str, Any]]:
    """Why/What: the Launch form fields for a prompt's declared inputs.
    Test: an input with a stored answer -> remembered == that answer."""
    fields: list[dict[str, Any]] = []
    for item in template.inputs or []:
        name = item.get("name", "")
        if not name:
            continue
        fields.append(
            {
                "key": name,
                # Raw YAML: encode as FastAPI did before PromptList (a date
                # becomes its ISO string), so the response model accepts it.
                "label": jsonable_encoder(item.get("question", name)),
                "default": jsonable_encoder(item.get("default", "")),
                "remembered": remembered.get(name),
            }
        )
    return fields


@router.get("/prompts", response_model=PromptList)
def prompts(request: Request, milestone: str | None = None) -> dict[str, Any] | JSONResponse:
    """Why: the Launch screen lists the milestone's prompts with history (MAE-123).
    What: ``{milestone: {id, name, epic_id} | null, prompts: [...]}`` for
    ``milestone`` (``<milestone_id>`` or ``<epic_id>/<milestone_id>``) or, when
    omitted, the milestone ``/next`` would focus on. 404 ``not_initialized``
    (nothing written) or ``unknown_milestone``; 500 ``plan_unreadable``.
    Test: tests/test_ui_prompts.py.
    """
    root: Path = request.app.state.project_root
    try:
        plan = _load_plan(root)
    except MilestoneNotInitialized:
        path = str(MilestoneStore(root).file_path)
        return error_response(
            404,
            NOT_INITIALIZED,
            "No milestone plan yet; initialise the project first.",
            code=NOT_INITIALIZED,
            path=path,
        )
    except (RuntimeError, ValidationError) as exc:
        return error_response(500, PLAN_UNREADABLE, str(exc))
    target = resolve_milestone_ref(plan, milestone) if milestone else next_milestone_target(plan)
    if target is None:
        if milestone:
            return error_response(404, UNKNOWN_MILESTONE, f"No milestone {milestone!r}.")
        return {"milestone": None, "prompts": []}
    epic_id, target_milestone = target
    history_store = PromptHistoryStore(root)
    try:
        history = history_store.load()
    except RuntimeError:
        history = PromptRunHistory()
    stored = load_prompt_inputs(root)
    latest = _latest_records(root)
    items = []
    for template, rendered, satisfied in list_milestone_prompts(
        root, plan, epic_id, target_milestone.id, prompt_history=history_store
    ):
        items.append(
            {
                "id": template.id,
                "title": template.title,
                "agent_hint": template.agent_hint or None,
                "read_only": template.read_only,
                "after": template.after,
                "after_satisfied": satisfied,
                "tags": list(template.tags or []),
                "artifact_target": template.artifact_target or None,
                "text": rendered,
                "inputs": _inputs(template, stored.get(template.id, {})),
                "history": _history(
                    history, latest.get(template.id), epic_id, target_milestone.id, template.id
                ),
            }
        )
    return {
        "milestone": {
            "id": target_milestone.id,
            "name": target_milestone.name,
            "epic_id": epic_id,
        },
        "prompts": items,
    }
