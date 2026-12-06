"""Milestone board API (MAE-120 read, MAE-122 status, DN-14 blockers; design §6, §7.11).

``GET /api/milestones`` uses ``load(create_if_missing=False)`` so a read never
writes the default plan: an uninitialised project answers ``404
not_initialized``. It adds a read-only, per-milestone ``artifact_check`` (from
:class:`MilestoneDetector`) and ``gate_advisory`` (from
``commands.gate_advisory``), plus an ``etag`` naming the plan file version.

MAE-228 (qa-003 D-22): when the plan file cannot be read, the store serves the
last good plan from ``milestones.yaml.bak``; the GET then answers 200 with
``warnings: ["plan_unreadable: ..."]`` (500 ``plan_unreadable`` only when there
is no readable backup) and ``POST /api/milestones/restore`` puts the backup
back. ``warnings`` is always present (``[]`` when the plan read cleanly).
MAE-234 (qa-003 D-25): a plan changed outside Maestro that still validates is
served as is with ``warnings: ["plan_externally_modified: ..."]``; restore
reverts it to Maestro's last saved plan. A Maestro save over such an edit keeps
it as ``milestones.yaml.external-<time>`` and the warning stays until ``POST
/api/milestones/acknowledge-external`` ("Keep current plan") or a restore.

Mutations go through ``mutations.open_session`` / ``commit`` (drift-guarded)
and accept that ``etag`` (``If-Match`` header or ``etag`` body field), so a
board that loaded before someone else saved gets ``409 drift`` instead of
overwriting. Marking a milestone ``completed`` applies the same artifact and
review gates as the REPL's ``/complete`` (``force`` mirrors ``--force``).

e2.1 S5 (MAE-242, MAE-275, DN-e2.1-2): ``artifact_check.producers`` names the
playbook prompts that write each missing glob; exit criteria count as verified
only when ticked (``PATCH .../criteria``, or ``exit_criteria_met`` with the
status change); a completion records "completed with N of M exit criteria
unverified", and ``force`` needs a ``reason`` (``422 reason_required``).
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

import yaml
from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from open_maestro.events.bus import EventBus
from open_maestro.milestones.commands import gate_advisory
from open_maestro.milestones.detector import DetectionSuggestion, MilestoneDetector
from open_maestro.milestones.models import Milestone, MilestonePlan, MilestoneStatus
from open_maestro.milestones.mutations import (
    DriftError,
    MutationSession,
    NoPlanError,
    UnknownCriterionError,
    add_blocker,
    commit,
    open_session,
    resolve_blocker,
    set_exit_criterion,
    set_milestone_status,
)
from open_maestro.milestones.playbook import (
    PromptPlaybook,
    artifact_producers,
    load_playbook,
    playbook_source,
)
from open_maestro.milestones.store import (
    MilestoneNotInitialized,
    MilestoneStore,
    NothingToAcknowledgeError,
    PlanUnreadableError,
)
from open_maestro.ui.auth import error_response
from open_maestro.ui.contract import (
    ECHO_MAX_CHARS,
    REFUSAL_RESPONSES,
    BlockerAdded,
    BlockerResolution,
    BlockerResolved,
    CriterionChange,
    CriterionChangeResult,
    MilestonePlanView,
    NewBlocker,
    StatusChange,
    StatusChangeResult,
)

router = APIRouter(prefix="/api")

NOT_INITIALIZED = "not_initialized"
PLAN_UNREADABLE = "plan_unreadable"
UNKNOWN_REF = "unknown_ref"
INVALID_STATUS = "invalid_status"
DRIFT = "drift"
ARTIFACT_CHECK_FAILED = "artifact_check_failed"
REVIEW_GATE_FAILED = "review_gate_failed"
ALREADY_RESOLVED = "already_resolved"
NO_BACKUP = "no_backup"
PLAN_READABLE = "plan_readable"
NOTHING_TO_ACKNOWLEDGE = "nothing_to_acknowledge"
REASON_REQUIRED = "reason_required"
UNKNOWN_CRITERION = "unknown_criterion"

EVENT_MILESTONE_UPDATED = "milestone.updated"
EVENT_BLOCKER_ADDED = "blocker.added"
EVENT_BLOCKER_RESOLVED = "blocker.resolved"

DEFAULT_RESOLUTION = "resolved in the console"
_DRIFT_DETAIL = (
    "milestones.yaml changed on disk since the board loaded it; reload and retry. "
    "Nothing was written."
)


class RefusalError(Exception):
    """A mutation refused with a JSON error (raised inside the threadpool)."""

    def __init__(self, status: int, error: str, detail: str, **extra: object) -> None:
        super().__init__(detail)
        self.status = status
        self.error = error
        self.detail = detail
        self.extra = extra

    def response(self) -> JSONResponse:
        """What: the ``error_response`` for this refusal. Test: 409 drift body."""
        return error_response(self.status, self.error, self.detail, **self.extra)


def plan_etag(mtime: float) -> str:
    """Why: the board must send back the version it rendered so a later save
    by another writer is detected (MAE-122 AC). What: a quoted strong ETag of
    the file mtime, the same value ``open_session`` snapshots.
    Test: plan_etag(1.5) == '"1.5"'.
    """
    return f'"{mtime!r}"'


def _milestone_checks(
    root: Path, plan: MilestonePlan
) -> dict[tuple[str, str], DetectionSuggestion]:
    """What: detector suggestions keyed by (epic, milestone); also refreshes
    each artifact's ``detected`` flag in ``plan`` (in memory only)."""
    return {(s.epic_id, s.milestone_id): s for s in MilestoneDetector(root).detect(plan)}


_PRODUCERS_CACHE: dict[tuple[Any, ...], dict[str, list[str]]] = {}
_PRODUCERS_CACHE_MAX = 256


def _producers(
    root: Path,
    plan: MilestonePlan,
    epic_id: str,
    milestone_id: str,
    missing: list[str],
    loaded: list[PromptPlaybook],
) -> dict[str, list[str]]:
    """Why: MAE-242: the gate names the prompt for each missing glob; a broken
    playbook must not take the board down with it, and a board of N milestones
    must not parse the playbook N times. What: ``artifact_producers``, cached by
    (playbook path and mtime, epic, milestone, what the targets render from,
    globs); the playbook is parsed at most once per request (*loaded* holds it),
    or ``[]`` per glob when it cannot be read.
    Test: tests/test_ui_milestones.py::test_board_parses_the_playbook_once.
    """
    try:
        source = playbook_source(root)
        epic = plan.get_epic(epic_id)
        key = (
            str(source), source.stat().st_mtime, epic_id, milestone_id, date.today(),
            plan.project_id, epic.name if epic else "", tuple(missing),
        )  # fmt: skip
        if key not in _PRODUCERS_CACHE:
            if not loaded:
                loaded.append(load_playbook(root, plan=plan))
            if len(_PRODUCERS_CACHE) >= _PRODUCERS_CACHE_MAX:
                _PRODUCERS_CACHE.clear()
            _PRODUCERS_CACHE[key] = artifact_producers(
                root, plan, epic_id, milestone_id, missing, playbook=loaded[0]
            )
        return {glob: list(ids) for glob, ids in _PRODUCERS_CACHE[key].items()}
    except (OSError, ValueError, yaml.YAMLError, KeyError, TypeError, AttributeError):
        return {glob: [] for glob in missing}


def _advisory_lines(root: Path) -> tuple[str, list[str]]:
    text = gate_advisory(root)
    lines = [ln.strip().removeprefix("- ") for ln in text.splitlines() if ln.strip()]
    return text, lines


def _read_plan(root: Path) -> dict[str, Any]:
    """Why: the board needs the live artifact check, not stale ``detected``
    flags. What: plan JSON + per-milestone ``artifact_check``/``gate_advisory``
    (advisory only on in-progress milestones, as ``/next`` shows it) + ``etag``
    + ``warnings`` (``plan_unreadable: ...`` when the last good plan was served,
    MAE-228). Raises ``MilestoneNotInitialized`` / ``RuntimeError`` /
    ``ValidationError``.
    Test: tests/test_ui_milestones.py::test_get_includes_artifact_check.
    """
    store = MilestoneStore(root)
    mtime = store.file_path.stat().st_mtime if store.exists() else 0.0
    plan = store.load(create_if_missing=False)
    return _plan_body(root, plan, mtime, store.load_warnings)


def _plan_body(
    root: Path, plan: MilestonePlan, mtime: float, warnings: list[str]
) -> dict[str, Any]:
    """What: the GET body for *plan* (see :func:`_read_plan`)."""
    checks = _milestone_checks(root, plan)
    advisory_text, advisory = _advisory_lines(root)
    body = plan.model_dump(mode="json")
    loaded: list[PromptPlaybook] = []
    for epic in body["epics"]:
        for ms in epic["milestones"]:
            check = checks.get((epic["id"], ms["id"]))
            missing = list(check.missing_required) if check else []
            ms["artifact_check"] = {
                "required_missing": missing,
                "detected": list(check.detected_artifacts) if check else [],
                "producers": _producers(root, plan, epic["id"], ms["id"], missing, loaded),
            }
            in_progress = ms["status"] == MilestoneStatus.IN_PROGRESS.value
            ms["gate_advisory"] = advisory if in_progress else []
    body["gate_advisory"] = advisory_text
    body["etag"] = plan_etag(mtime)
    body["warnings"] = list(warnings)
    return body


@router.get("/milestones", response_model=MilestonePlanView)
async def milestones(request: Request) -> JSONResponse:
    """Why: the Dashboard KPIs and the board read the plan and its summary.
    What: the ``MilestonePlan`` as JSON (``summary`` included) with
    ``artifact_check``/``gate_advisory`` per milestone, ``warnings`` and an
    ``ETag``; 404 ``not_initialized`` with the expected ``path`` when there is
    no plan. An old-schema or corrupt file answers 200 with the last good plan
    and ``warnings: ["plan_unreadable: <detail>"]`` (MAE-228), or 500
    ``plan_unreadable`` when there is no readable backup.
    Test: empty project -> 404 and the directory stays empty; initialised ->
    body["summary"]["overall_completion"] equals the store's value; corrupt
    file with a backup -> 200 and the warning.
    """
    root: Path = request.app.state.project_root
    store = MilestoneStore(root)
    try:
        body = await run_in_threadpool(_read_plan, root)
    except MilestoneNotInitialized:
        return _not_initialized(store)
    except (RuntimeError, ValidationError) as exc:
        return error_response(500, PLAN_UNREADABLE, str(exc), path=str(store.file_path))
    return JSONResponse(body, headers={"ETag": body["etag"]})


def _restore(root: Path) -> dict[str, Any]:
    """Why/What: the restore body, run in a worker thread: 404 ``no_backup``
    without a backup, 409 ``plan_readable`` when the plan reads cleanly and
    Maestro wrote it (nothing to restore; an externally modified plan, MAE-234,
    is restored), 500 ``plan_unreadable`` when the backup is bad too; else the
    restored plan as the GET body."""
    store = MilestoneStore(root)
    if not store.exists():
        raise RefusalError(404, NOT_INITIALIZED, "No milestone plan yet.", code=NOT_INITIALIZED)
    try:
        store.load(create_if_missing=False, fallback=False)
    except PlanUnreadableError:
        pass
    else:
        # MAE-234: a plan changed outside Maestro is put back too.
        if not store.externally_modified:
            raise RefusalError(
                409, PLAN_READABLE, "The milestone plan is readable; nothing to restore."
            )
    try:
        plan = store.restore_backup()
    except FileNotFoundError as exc:
        raise RefusalError(404, NO_BACKUP, str(exc), path=str(store.backup_path)) from exc
    except PlanUnreadableError as exc:
        raise RefusalError(500, PLAN_UNREADABLE, str(exc), path=str(store.file_path)) from exc
    return _plan_body(root, plan, store.file_path.stat().st_mtime, [])


@router.post("/milestones/restore", response_model=MilestonePlanView)
async def restore_milestones(request: Request) -> JSONResponse:
    """Why: MAE-228: the console's recovery path when the plan file is
    unreadable (an agent wrote invalid YAML), instead of a terminal; MAE-234:
    also when it was changed outside Maestro (``plan_externally_modified``).
    What: replaces ``milestones.yaml`` with ``milestones.yaml.bak`` (the
    replaced file is kept as ``milestones.yaml.unreadable-<time>``), emits
    ``milestone.updated`` (``restored: true``) and answers 200 with the GET body; 404
    ``no_backup``; 409 ``plan_readable``.
    Test: tests/test_ui_milestones.py::test_restore_puts_the_last_good_plan_back.
    """
    root: Path = request.app.state.project_root
    return await _run(
        lambda: _restore(root),
        lambda r: (EVENT_MILESTONE_UPDATED, {"restored": True}),
    )


def _acknowledge(root: Path) -> dict[str, Any]:
    """Why/What: the acknowledge body, run in a worker thread: 404 without a
    plan, 409 ``plan_unreadable`` when the file does not validate (restore
    instead), 409 ``nothing_to_acknowledge`` without an outside change; else
    the accepted plan as the GET body."""
    store = MilestoneStore(root)
    try:
        plan = store.acknowledge_external()
    except MilestoneNotInitialized as exc:
        raise RefusalError(404, NOT_INITIALIZED, str(exc), code=NOT_INITIALIZED) from exc
    except PlanUnreadableError as exc:
        raise RefusalError(
            409,
            PLAN_UNREADABLE,
            f"{exc.detail} Restore the last good plan instead (POST /api/milestones/restore).",
        ) from exc
    except NothingToAcknowledgeError as exc:
        raise RefusalError(409, NOTHING_TO_ACKNOWLEDGE, str(exc)) from exc
    return _plan_body(root, plan, store.file_path.stat().st_mtime, [])


@router.post("/milestones/acknowledge-external", response_model=MilestonePlanView)
async def acknowledge_external(request: Request) -> JSONResponse:
    """Why: MAE-234 review: a plan changed outside Maestro stays flagged
    (``plan_externally_modified``) even after Maestro saves over it; the
    operator decides. This is "Keep current plan" on the console banner.
    What: accepts the plan file as it is now (hash, backup), clears the
    pending flag (``milestones.yaml.external-*`` copies stay), emits
    ``milestone.updated`` (``acknowledged: true``) and answers 200 with the GET
    body; 409 ``nothing_to_acknowledge`` / ``plan_unreadable``.
    Test: tests/test_plan_external_edit.py::test_acknowledge_endpoint_clears_the_warning.
    """
    root: Path = request.app.state.project_root
    return await _run(
        lambda: _acknowledge(root),
        lambda r: (EVENT_MILESTONE_UPDATED, {"acknowledged": True}),
    )


def _not_initialized(store: MilestoneStore) -> JSONResponse:
    return error_response(
        404,
        NOT_INITIALIZED,
        "No milestone plan yet; initialise the project first.",
        code=NOT_INITIALIZED,
        path=str(store.file_path),
    )


def _open(root: Path, etag: str | None) -> MutationSession:
    """What: a drift-guarded session; 404 without a plan, 409 when ``etag``
    (the version the client rendered) no longer matches the file."""
    try:
        session = open_session(root)
    except NoPlanError as exc:
        raise RefusalError(404, NOT_INITIALIZED, str(exc), code=NOT_INITIALIZED) from exc
    except PlanUnreadableError as exc:
        # MAE-228: the board shows the last good plan; editing it would replace
        # the unreadable file behind the operator's back. Restore first.
        raise RefusalError(
            409,
            PLAN_UNREADABLE,
            f"{exc.detail} Restore the last good plan first (POST /api/milestones/restore).",
        ) from exc
    if etag is not None and etag != plan_etag(session.baseline_mtime):
        raise RefusalError(409, DRIFT, _DRIFT_DETAIL)
    return session


def _milestone(session: MutationSession, epic_id: str, milestone_id: str) -> Milestone:
    milestone = session.plan.get_milestone(epic_id, milestone_id)
    if milestone is None:
        raise RefusalError(404, UNKNOWN_REF, f"Unknown milestone '{epic_id}/{milestone_id}'.")
    return milestone


def _commit(session: MutationSession) -> str:
    """What: save or 409 ``drift`` (file left untouched); returns the new etag.
    No auto-population: work epics, ``docs/intake/epics.md`` and
    ``dashboard.html`` are explicit operator actions, never a side effect of a
    board change (MAE-205)."""
    try:
        commit(session, auto_populate=False)
    except DriftError as exc:
        raise RefusalError(409, DRIFT, str(exc)) from exc
    return plan_etag(session.baseline_mtime)


def _completion_gates(root: Path, session: MutationSession, epic_id: str, ms: Milestone) -> None:
    """Why: "Mark complete" must apply the REPL ``/complete`` gates.
    What: 409 ``artifact_check_failed`` listing missing required globs, else
    409 ``review_gate_failed`` listing ``milestone_review_problems``."""
    from open_maestro.review.blueprint import milestone_review_problems

    check = _milestone_checks(root, session.plan).get((epic_id, ms.id))
    if check and check.missing_required:
        raise RefusalError(
            409,
            ARTIFACT_CHECK_FAILED,
            f"Required artifacts missing for '{ms.name}': {', '.join(check.missing_required)}.",
            required_missing=list(check.missing_required),
        )
    problems = milestone_review_problems(root, ms)
    if problems:
        raise RefusalError(
            409,
            REVIEW_GATE_FAILED,
            f"Adversarial review gate not passed for '{ms.name}'; run `maestro --review <doc>`.",
            problems=problems,
        )


def _apply_ticks(milestone: Milestone, ticks: list[str] | None) -> None:
    """What: sets ``exit_criteria_met`` from the Mark complete sheet; 422
    ``unknown_criterion`` names the first entry the milestone does not define
    (cut, MAE-270/282) and counts the rest."""
    if ticks is None:
        return
    unknown = [c for c in ticks if c not in milestone.exit_criteria]
    if unknown:
        more = f" (and {len(unknown) - 1} more)" if len(unknown) > 1 else ""
        raise RefusalError(
            422,
            UNKNOWN_CRITERION,
            f"'{milestone.id}' has no exit criterion {unknown[0][:ECHO_MAX_CHARS]!r}{more}.",
        )
    milestone.exit_criteria_met = milestone.known_criteria_met(ticks)


def _change_status(
    root: Path, epic_id: str, milestone_id: str, body: StatusChange, etag: str | None
) -> dict[str, Any]:
    """Why/What: the PATCH body, run in a worker thread. Order: plan (404),
    milestone (404), status (422), force without a reason (422
    ``reason_required``, MAE-242/AC2), ticks (422 ``unknown_criterion``), etag
    (409 drift), completion gates (409 unless ``force``), mutate (a completion
    records the unverified criteria and the reason), commit (409 drift).
    Test: tests/test_ui_milestones.py PATCH cases.
    """
    session = _open(root, None)
    milestone = _milestone(session, epic_id, milestone_id)
    try:
        new_status = MilestoneStatus(body.status)
    except ValueError as exc:
        allowed = ", ".join(s.value for s in MilestoneStatus)
        raise RefusalError(
            422, INVALID_STATUS, f"Invalid status '{body.status}'. Use one of: {allowed}."
        ) from exc
    completing = new_status == MilestoneStatus.COMPLETED
    # A reason is recorded only on a fresh completion, so only that needs one.
    fresh = completing and milestone.status != MilestoneStatus.COMPLETED
    reason = (body.reason or "").strip() if body.force and fresh else None
    if reason == "":
        raise RefusalError(
            422, REASON_REQUIRED, "Force complete needs a reason; it is recorded on the plan."
        )
    _apply_ticks(milestone, body.exit_criteria_met)  # in memory until the commit
    if etag is not None and etag != plan_etag(session.baseline_mtime):
        raise RefusalError(409, DRIFT, _DRIFT_DETAIL)
    if completing and not body.force:
        _completion_gates(root, session, epic_id, milestone)
    result = set_milestone_status(
        session, epic_id, milestone_id, new_status.value, body.note, reason=reason
    )
    if new_status != MilestoneStatus.COMPLETED:
        milestone.completed_at = None  # reopening: the old completion date no longer holds
    elif milestone.started_at is None:
        milestone.started_at = milestone.completed_at
    if body.progress is not None:
        milestone.progress = body.progress
    new_etag = _commit(session)
    return {
        "milestone": milestone.model_dump(mode="json"),
        "old_status": result["old_status"],
        "summary": session.plan.summary.model_dump(mode="json"),
        "etag": new_etag,
    }


def _set_criterion(
    root: Path, epic_id: str, milestone_id: str, body: CriterionChange, etag: str | None
) -> dict[str, Any]:
    """Why/What: the criterion PATCH, run in a worker thread: plan (404),
    etag (409 drift), milestone (404), criterion (422 ``unknown_criterion``),
    ``mutations.set_exit_criterion``, commit (409 drift).
    Test: tests/test_ui_milestones.py criterion cases."""
    session = _open(root, etag)
    milestone = _milestone(session, epic_id, milestone_id)
    try:
        set_exit_criterion(session, epic_id, milestone_id, body.criterion, body.met)
    except UnknownCriterionError as exc:
        cut = body.criterion[:ECHO_MAX_CHARS]  # MAE-270/282: never the whole value
        detail = f"'{epic_id}/{milestone_id}' has no exit criterion '{cut}'."
        raise RefusalError(422, UNKNOWN_CRITERION, detail) from exc
    new_etag = _commit(session)
    return {"milestone": milestone.model_dump(mode="json"), "etag": new_etag}


def _add_blocker(
    root: Path, epic_id: str, milestone_id: str, body: NewBlocker, etag: str | None
) -> dict[str, Any]:
    """What: appends a blocker via ``mutations.add_blocker`` (the model has no
    owner field, so an owner is folded into the description)."""
    session = _open(root, etag)
    milestone = _milestone(session, epic_id, milestone_id)
    description = body.description.strip()
    if not description:
        raise RefusalError(422, "invalid_blocker", "A blocker needs a description.")
    owner = (body.owner or "").strip()
    if owner:
        description = f"{description} (owner: {owner})"
    result = add_blocker(session, epic_id, milestone_id, description)
    new_etag = _commit(session)
    blocker = next(b for b in milestone.blockers if b.id == result["blocker_id"])
    return {
        "blocker": blocker.model_dump(mode="json"),
        "milestone_status": milestone.status.value,
        "summary": session.plan.summary.model_dump(mode="json"),
        "etag": new_etag,
    }


def _resolve_blocker(
    root: Path,
    epic_id: str,
    milestone_id: str,
    blocker_id: str,
    body: BlockerResolution,
    etag: str | None,
) -> dict[str, Any]:
    """What: resolves a blocker of this milestone via ``mutations.resolve_blocker``
    (history kept: ``resolved_at`` set, resolution appended)."""
    session = _open(root, etag)
    milestone = _milestone(session, epic_id, milestone_id)
    blocker = next((b for b in milestone.blockers if b.id == blocker_id), None)
    if blocker is None:
        raise RefusalError(
            404, UNKNOWN_REF, f"No blocker '{blocker_id}' on '{epic_id}/{milestone_id}'."
        )
    if blocker.resolved_at is not None:
        raise RefusalError(409, ALREADY_RESOLVED, f"Blocker '{blocker_id}' is already resolved.")
    resolve_blocker(session, blocker_id, (body.resolution or "").strip() or DEFAULT_RESOLUTION)
    new_etag = _commit(session)
    return {
        "blocker": blocker.model_dump(mode="json"),
        "summary": session.plan.summary.model_dump(mode="json"),
        "etag": new_etag,
    }


async def _run(
    work: Callable[[], dict[str, Any]],
    event: Callable[[dict[str, Any]], tuple[str, dict[str, Any]]],
    status_code: int = 200,
) -> JSONResponse:
    """Why: one place turns refusals into JSON and announces successes on the
    bus (``milestone.updated``, ``blocker.*``) so SSE consumers refresh.
    What: runs ``work`` in the threadpool, emits ``event(result)``, returns the
    result with its ``ETag``."""
    try:
        result = await run_in_threadpool(work)
    except RefusalError as refusal:
        return refusal.response()
    event_type, payload = event(result)
    await EventBus().emit(event_type, payload)
    return JSONResponse(result, status_code=status_code, headers={"ETag": result["etag"]})


@router.patch(
    "/milestones/{epic_id}/{milestone_id}",
    response_model=StatusChangeResult,
    responses=REFUSAL_RESPONSES,
)
async def patch_milestone(
    request: Request, epic_id: str, milestone_id: str, body: StatusChange
) -> JSONResponse:
    """Why: MAE-122 — change a milestone status from the board, persisted via
    ``mutations.set_milestone_status``.
    What: 200 ``{milestone, old_status, summary, etag}``; 404
    ``not_initialized``/``unknown_ref``; 422 ``invalid_status``,
    ``reason_required`` (``force`` without ``reason``) or ``unknown_criterion``
    (an ``exit_criteria_met`` entry); 409 ``drift``,
    ``artifact_check_failed`` (``required_missing``) or ``review_gate_failed``
    (``problems``) — the gates are skipped with ``force: true``.
    Test: tests/test_ui_milestones.py.
    """
    root: Path = request.app.state.project_root
    etag = request.headers.get("if-match") or body.etag
    return await _run(
        lambda: _change_status(root, epic_id, milestone_id, body, etag),
        lambda r: (
            EVENT_MILESTONE_UPDATED,
            {"epic_id": epic_id, "milestone_id": milestone_id, "status": r["milestone"]["status"]},
        ),
    )


@router.patch(
    "/milestones/{epic_id}/{milestone_id}/criteria",
    response_model=CriterionChangeResult,
    responses=REFUSAL_RESPONSES,
)
async def patch_criterion(
    request: Request, epic_id: str, milestone_id: str, body: CriterionChange
) -> JSONResponse:
    """Why: DN-e2.1-2 / MAE-275/AC2: an exit criterion is verified only when
    the operator ticks it; the tick is stored in ``milestones.yaml``.
    What: 200 ``{milestone, etag}`` (``exit_criteria_met`` updated) and
    ``milestone.updated`` with the criterion; 404 ``not_initialized`` /
    ``unknown_ref``; 422 ``unknown_criterion``; 409 ``drift`` when the plan
    ETag (``If-Match`` or ``etag``) is stale.
    Test: tests/test_ui_milestones.py::test_criterion_round_trip_with_the_plan_etag.
    """
    root: Path = request.app.state.project_root
    etag = request.headers.get("if-match") or body.etag
    return await _run(
        lambda: _set_criterion(root, epic_id, milestone_id, body, etag),
        lambda r: (
            EVENT_MILESTONE_UPDATED,
            {"epic_id": epic_id, "milestone_id": milestone_id, "criterion": body.criterion},
        ),
    )


@router.post(
    "/milestones/{epic_id}/{milestone_id}/blockers",
    status_code=201,
    response_model=BlockerAdded,
    responses=REFUSAL_RESPONSES,
)
async def post_blocker(
    request: Request, epic_id: str, milestone_id: str, body: NewBlocker
) -> JSONResponse:
    """Why: DN-14 — raise a blocker from the board.
    What: 201 ``{blocker, milestone_status, summary, etag}``; errors as PATCH.
    Test: tests/test_ui_milestones.py::test_blocker_round_trip.
    """
    root: Path = request.app.state.project_root
    etag = request.headers.get("if-match") or body.etag
    return await _run(
        lambda: _add_blocker(root, epic_id, milestone_id, body, etag),
        lambda r: (
            EVENT_BLOCKER_ADDED,
            {"epic_id": epic_id, "milestone_id": milestone_id, "blocker_id": r["blocker"]["id"]},
        ),
        status_code=201,
    )


@router.delete(
    "/milestones/{epic_id}/{milestone_id}/blockers/{blocker_id}", response_model=BlockerResolved
)
async def delete_blocker(
    request: Request,
    epic_id: str,
    milestone_id: str,
    blocker_id: str,
    body: BlockerResolution | None = None,
) -> JSONResponse:
    """Why: DN-14 — resolve a blocker from the board (history is kept).
    What: 200 ``{blocker, summary, etag}``; 404 unknown blocker; 409
    ``already_resolved``/``drift``.
    Test: tests/test_ui_milestones.py::test_blocker_round_trip.
    """
    root: Path = request.app.state.project_root
    payload = body or BlockerResolution()
    etag = request.headers.get("if-match") or payload.etag
    return await _run(
        lambda: _resolve_blocker(root, epic_id, milestone_id, blocker_id, payload, etag),
        lambda r: (
            EVENT_BLOCKER_RESOLVED,
            {"epic_id": epic_id, "milestone_id": milestone_id, "blocker_id": blocker_id},
        ),
    )
