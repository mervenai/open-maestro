"""Critic-gate decisions and the merged gate view (e2 B1.3; DN-e2-4, spec §5.2-§5.3).

- ``POST /api/runs/{id}/critic-gates/{n}/decision {decision, note?}``: a
  post-hoc ``acknowledged`` or ``overridden`` decision on gate ``n`` of an
  **ended** run (MAE-132/AC3). It is appended to the gate's ``decisions`` in
  the run record (``RunRecordStore.amend``: re-read, refuse unless terminal,
  append, atomic rewrite under a cross-process lock), then appended as a
  ``critic.decision`` event to ``<id>.ndjson`` and emitted on the bus (so SSE
  carries it). A live ``critic.gate`` (B1.4) pauses inside a ``running`` run,
  so this answers ``409 run_in_progress`` for as long as one can be pending;
  that one is answered through ``POST /api/interactions/{id}``. An override of
  a BLOCK changes nothing downstream (OQ-e2-2): it is recorded only.
- ``GET /api/gates?doc=``: the doc's review-ledger personas (carried rows read
  ``carried``) merged at read time with the critic gates of retained runs
  that touched it (``review.listing.gate_status``).
- ``GET /api/gates/docs`` (e2 B2): the docs the Gates & Review screen can pick
  (``review.listing.list_gate_docs``).
- ``GET /api/gates/report?doc=&persona=`` (e2 B2, MAE-133): one persona's
  stored report text (``review.listing.read_report``); ``persona`` may be the
  ``persona:<name>`` gate name of a ``GateRow`` (MAE-257). Read-only: reviews are
  not started from the console (DN-e2-7).

Nothing is printed: the REPL and CLI goldens are untouched (spec §7).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse

from open_maestro.events.bus import EventBus
from open_maestro.events.redact import redact_text
from open_maestro.milestones.store import MilestoneStore
from open_maestro.review.listing import (
    DocOutOfScope,
    UnknownDoc,
    UnknownPersona,
    UnknownReport,
    gate_status,
    list_gate_docs,
    read_report,
)
from open_maestro.turns.critic_gates import (
    CRITIC_DECISION_EVENT,
    POST_HOC_DECISIONS,
    CriticDecision,
    CriticGate,
)
from open_maestro.turns.records import RunNotFound, RunNotTerminal, RunRecord, RunRecordStore
from open_maestro.ui.auth import error_response
from open_maestro.ui.contract import (
    REFUSAL_RESPONSES,
    CriticDecisionBody,
    CriticDecisionResult,
    GateDocList,
    GateStatus,
    PersonaReport,
)
from open_maestro.ui.routes.milestones import NOT_INITIALIZED
from open_maestro.ui.routes.runs import RUN_IN_PROGRESS, UNKNOWN_RUN

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api")

UNKNOWN_GATE = "unknown_gate"
INVALID_DECISION = "invalid_decision"
UNKNOWN_DOC = "unknown_doc"
DOC_OUT_OF_SCOPE = "doc_out_of_scope"
UNKNOWN_PERSONA = "unknown_persona"
UNKNOWN_REPORT = "unknown_report"
#: A post-hoc decision is made on the console.
DECISION_SURFACE = "ui"


class _UnknownGateError(LookupError):
    """No gate ``n`` on the record: abort the amend without writing."""


def _append_decision(n: int, decision: CriticDecision) -> Callable[[RunRecord], CriticGate]:
    """Why/What: the ``amend`` callback: appends ``decision`` to gate ``n`` and
    returns that gate; raises ``_UnknownGateError`` (nothing written) when the
    record has no gate ``n``.
    Test: tests/test_ui_gates.py::test_unknown_gate_is_404."""

    def apply(record: RunRecord) -> CriticGate:
        gate = next((g for g in record.critic_gates if g.n == n), None)
        if gate is None:
            raise _UnknownGateError(n)
        gate.decisions.append(decision)
        return gate

    return apply


def _bus(request: Request) -> EventBus:
    console = getattr(request.app.state, "console", None)
    return console.bus if console is not None else EventBus()


@router.post(
    "/runs/{run_id}/critic-gates/{n}/decision",
    response_model=CriticDecisionResult,
    responses=REFUSAL_RESPONSES,
)
async def decide(
    run_id: str, n: int, body: CriticDecisionBody, request: Request
) -> dict[str, Any] | JSONResponse:
    """Why: MAE-132/AC3: acknowledge or override a gate of an ended run, with
    who, when and an optional note on the run record (DN-e2-4).
    What: 200 ``{gate}`` with the appended decision (``decided_by: operator``,
    ``surface: ui``, ``at`` = now); 404 ``unknown_run`` / ``unknown_gate``;
    409 ``run_in_progress`` (``run_status``) while the record is ``queued`` or
    ``running``; 422 ``invalid_decision`` for a word other than
    ``acknowledged``/``overridden``. Then ``critic.decision {run_id, n,
    decision, note, decided_by}`` goes to ``<id>.ndjson`` and the bus.
    Test: tests/test_ui_gates.py.
    """
    if body.decision not in POST_HOC_DECISIONS:
        allowed = ", ".join(POST_HOC_DECISIONS)
        return error_response(
            422,
            INVALID_DECISION,
            f"Invalid decision {body.decision!r}. Use one of: {allowed}.",
            allowed=list(POST_HOC_DECISIONS),
        )
    # Redacted once here, so the record, the log, the bus and the response agree (MAE-167).
    note = redact_text((body.note or "").strip(), max_bytes=None) or None
    decision = CriticDecision.model_validate(
        {
            "decision": body.decision,
            "decided_by": "operator",
            "note": note,
            "at": datetime.now(UTC),
            "surface": DECISION_SURFACE,
        }
    )
    store = RunRecordStore(request.app.state.project_root)
    try:
        record, gate = await asyncio.to_thread(store.amend, run_id, _append_decision(n, decision))
    except (ValueError, RunNotFound):
        return error_response(404, UNKNOWN_RUN, f"No run {run_id!r}.")
    except RunNotTerminal as exc:
        return error_response(
            409,
            RUN_IN_PROGRESS,
            f"{exc} Decide after it ends; a paused critic gate is answered in the Inbox.",
            run_id=run_id,
            run_status=exc.status.value,
        )
    except _UnknownGateError:
        return error_response(404, UNKNOWN_GATE, f"Run {run_id!r} has no critic gate {n}.")
    payload = {
        "run_id": record.id,
        "n": gate.n,
        "decision": decision.decision,
        "note": decision.note,
        "decided_by": decision.decided_by,
    }
    try:
        await asyncio.to_thread(store.append_event, run_id, CRITIC_DECISION_EVENT, payload)
    except Exception as exc:  # the record holds the decision; the log is best-effort
        logger.warning("Failed to log %s for run %s: %s", CRITIC_DECISION_EVENT, run_id, exc)
    await _bus(request).emit(CRITIC_DECISION_EVENT, payload)
    return {"gate": gate.model_dump(mode="json")}


@router.get("/gates", response_model=GateStatus, responses=REFUSAL_RESPONSES)
def gates(
    request: Request, doc: str = Query(..., min_length=1, max_length=512)
) -> dict[str, Any] | JSONResponse:
    """Why: one doc's gate picture: ledger personas and the critic gates of the
    runs that touched it, merged at read time (DN-e2-4); the ledger is never
    written with critic rows.
    What: ``GateStatus`` (``review.listing.gate_status``); 404
    ``not_initialized`` / ``unknown_doc``; 422 ``doc_out_of_scope`` (absolute,
    ``..``, outside the project, or neither a ``BLUEPRINT_PATTERNS`` doc, a
    milestone artifact nor a ``.md``). A critic row's ``current`` is
    best-effort (run end vs the ledger or the file's mtime; a ``git checkout``
    resets mtimes).
    Test: tests/test_ui_gates.py (gates view cases).
    """
    # TODO(e2 follow-up, MAE-133; not B1.5): decide ``current`` from the record's
    # ``git_head`` (captured since B1.6), not mtimes.
    root: Path = request.app.state.project_root
    if not MilestoneStore(root).exists():
        return not_initialized()
    try:
        return gate_status(root, doc)
    except DocOutOfScope:
        return error_response(
            422, DOC_OUT_OF_SCOPE, f"{doc!r} is not a gated doc of this project.", doc=doc
        )
    except UnknownDoc:
        return error_response(404, UNKNOWN_DOC, f"No doc {doc!r}.", doc=doc)


def not_initialized() -> JSONResponse:
    """Why/What: the 404 ``not_initialized`` every gates and reviews route
    answers before the project has a plan. Test: test_gate_docs_needs_an_initialised_project."""
    return error_response(
        404, NOT_INITIALIZED, "Initialise the project first.", code=NOT_INITIALIZED
    )


@router.get("/gates/docs", response_model=GateDocList, responses=REFUSAL_RESPONSES)
def gate_docs(request: Request) -> dict[str, Any] | JSONResponse:
    """Why: the Gates & Review screen's doc picker (e2 B2); B1.5's review
    listing is not built, so this is the minimum the screen needs.
    What: ``{docs: [GateDoc]}`` (``review.listing.list_gate_docs``); 404
    ``not_initialized``.
    Test: tests/test_ui_gates.py::test_gate_docs_lists_blueprints_and_critic_docs.
    """
    root: Path = request.app.state.project_root
    if not MilestoneStore(root).exists():
        return not_initialized()
    return {"docs": list_gate_docs(root)}


@router.get("/gates/report", response_model=PersonaReport, responses=REFUSAL_RESPONSES)
def gate_report(
    request: Request,
    doc: str = Query(..., min_length=1, max_length=512),
    persona: str = Query(..., min_length=1, max_length=64),
) -> dict[str, Any] | JSONResponse:
    """Why: MAE-133: a persona row links to the report behind its RESULT line.
    What: ``PersonaReport`` (``review.listing.read_report``; ``persona`` with or
    without the ``persona:`` prefix, MAE-257); 404
    ``not_initialized`` / ``unknown_doc`` / ``unknown_report``; 422
    ``doc_out_of_scope`` / ``unknown_persona``.
    Test: tests/test_ui_gates.py::test_gate_report_reads_current_or_carried_report.
    """
    root: Path = request.app.state.project_root
    if not MilestoneStore(root).exists():
        return not_initialized()
    try:
        return read_report(root, doc, persona)
    except UnknownPersona:
        return error_response(
            422, UNKNOWN_PERSONA, f"{persona!r} is not a review persona.", persona=persona
        )
    except DocOutOfScope:
        return error_response(
            422, DOC_OUT_OF_SCOPE, f"{doc!r} is not a gated doc of this project.", doc=doc
        )
    except UnknownDoc:
        return error_response(404, UNKNOWN_DOC, f"No doc {doc!r}.", doc=doc)
    except UnknownReport:
        return error_response(
            404,
            UNKNOWN_REPORT,
            f"No stored {persona} report for {doc!r} on these bytes.",
            doc=doc,
            persona=persona,
        )
