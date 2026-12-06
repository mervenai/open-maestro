"""The Inbox: an agent's awaiting-input questions and the lead's rulings (MAE-127).

``GET /api/awaiting-input`` reads ``.open-maestro/awaiting-input.yaml`` (the
marker the REPL also reads) and ``POST /api/awaiting-input`` answers it the way
the REPL's handshake does: ``format_answers_message`` builds the follow-up
text, the marker is cleared, and the follow-up runs as the next turn of the same
conversation (same backend session), marked ``synthesized`` and ``surface: ui``.

Ids (build plan §4.3 #7, #8): the batch id is the marker's ``created_at``;
questions are numbered from ``"1"`` in marker order (the REPL's ``Q1:`` bulk
syntax) and also carry the agent's own id as ``register_id``. Answers may be
keyed by either. ``"DEFER"`` (any case) maps to ``awaiting_input.DEFER``; an
unanswered question is deferred too, as in the REPL.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from open_maestro.awaiting_input import (
    DEFER,
    AwaitingInputBatch,
    clear,
    format_answers_message,
    load,
)
from open_maestro.turns.models import TurnRequest
from open_maestro.ui.auth import error_response
from open_maestro.ui.contract import (
    REFUSAL_RESPONSES,
    AwaitingInput,
    RulingsBody,
    RunAccepted,
)
from open_maestro.ui.routes.runs import console_unavailable, in_progress_response
from open_maestro.ui.run_attribution import attribution_for
from open_maestro.ui.runs import Answering, RunInProgress, RunManager

router = APIRouter(prefix="/api")

NO_BATCH = "no_batch"
STALE_BATCH = "stale_batch"
UNKNOWN_QUESTION = "unknown_question"
DEFER_WORD = "DEFER"
#: Emitted once the marker is cleared, so every open tab zeroes its Inbox badge.
AWAITING_CLEARED = "awaiting.cleared"


def batch_json(batch: AwaitingInputBatch, source_run_id: str | None) -> dict[str, Any]:
    """Why: the Inbox cards and the Dashboard badge read this shape.
    What: ``{id, created, source, source_run_id, questions: [{id, register_id,
    prompt, recommendation, blocks, audience, options}]}``.
    Test: a 2-question marker -> question ids "1" and "2"."""
    return {
        "id": batch.created_at,
        "created": batch.created_at,
        "source": batch.source,
        "source_run_id": source_run_id,
        "questions": [
            {
                "id": str(index),
                "register_id": question.id,
                "prompt": question.question,
                "recommendation": question.recommendation,
                "blocks": question.blocks,
                "audience": question.audience,
                "options": list(question.options),
            }
            for index, question in enumerate(batch.questions, 1)
        ],
    }


def map_answers(batch: AwaitingInputBatch, answers: dict[str, str]) -> dict[str, str] | str:
    """Why: ``format_answers_message`` is keyed by the agent's question ids.
    What: {register id: answer or DEFER}; returns the offending key (str) when
    an answer names no question of the batch.
    Test: {"1": "yes", "2": "defer"} -> {"Q1": "yes", "Q2": DEFER}.
    """
    by_key: dict[str, str] = {}
    for index, question in enumerate(batch.questions, 1):
        by_key[str(index)] = question.id
        by_key.setdefault(question.id, question.id)
    mapped: dict[str, str] = {}
    for key, raw in answers.items():
        qid = by_key.get(key)
        if qid is None:
            return key
        text = raw.strip()
        mapped[qid] = DEFER if not text or text.upper() == DEFER_WORD else text
    return mapped


@router.get("/awaiting-input", response_model=AwaitingInput)
def awaiting_input(request: Request) -> dict[str, Any]:
    """Why: the Inbox shows the agent's open questions (MAE-127).
    What: ``{batch: {...} | null}`` (see :func:`batch_json`).
    Test: no marker -> {"batch": null}."""
    root: Path = request.app.state.project_root
    batch = load(root)
    if batch is None:
        return {"batch": None}
    manager: RunManager | None = getattr(request.app.state, "runs", None)
    source = manager.source_run_id(batch) if manager is not None else None
    return {"batch": batch_json(batch, source)}


@router.post(
    "/awaiting-input", status_code=202, response_model=RunAccepted, responses=REFUSAL_RESPONSES
)
async def post_rulings(body: RulingsBody, request: Request) -> dict[str, str] | JSONResponse:
    """Why: rulings go back to the agent in the same session (MAE-127).
    What: 202 ``{run_id}`` of the follow-up turn (started now, or queued behind
    the batch's own source run while it finishes), and the marker is cleared
    (``awaiting.cleared {batch_id}`` on the bus). The source run's record is
    amended when the follow-up starts; a follow-up dropped before it starts
    puts the batch back (e2.1 S3).
    404 ``no_batch``; 409 ``stale_batch`` when ``batch_id`` is not the current
    marker's, or ``run_in_progress`` while another run holds the slot (the
    marker stays); 422 ``unknown_question``.
    Test: tests/test_ui_awaiting.py.
    """
    manager: RunManager | None = getattr(request.app.state, "runs", None)
    if manager is None:
        return console_unavailable()
    root: Path = request.app.state.project_root
    batch = load(root)
    if batch is None:
        return error_response(404, NO_BATCH, "No agent is waiting for input.")
    if body.batch_id != batch.created_at:
        return error_response(
            409, STALE_BATCH, "The questions changed; reload the Inbox.", batch_id=batch.created_at
        )
    mapped = map_answers(batch, body.answers)
    if isinstance(mapped, str):
        return error_response(422, UNKNOWN_QUESTION, f"No question {mapped!r} in this batch.")
    # e3 S4 (DN-e3.6): the source first, so the reply counts under its
    # epic/milestone; no source record (a REPL-sourced batch) -> unattributed.
    source = manager.source_run_id(batch)
    # Same backend session: RunManager pins the runtime that owns it when the
    # follow-up starts (runtime left unset here), so the router cannot seat the
    # reply elsewhere. A reply is never planned as a chain or swarm.
    req = TurnRequest(
        text=format_answers_message(batch, mapped),
        synthesized=True,
        model=manager.ctx.default_model,
        agent_id=manager.ctx.default_agent,
        chain=False,
        swarm=False,
        surface="ui",
        attribution=attribution_for(manager.records, source),
    )
    # e2.1 S3: the manager restores this batch if the follow-up is dropped
    # (MAE-194) and amends its source when it starts (DN-e2.1-5).
    answering = Answering(batch=batch, source_run_id=source)
    try:
        if manager.active_run_id is not None and manager.active_run_id == source:
            run_id = manager.queue_follow_up(req, behind=source, answering=answering)
        else:
            run_id = manager.start(req, answering=answering)
    except RunInProgress as exc:
        return in_progress_response(exc)
    clear(root)
    await manager.ctx.bus.emit(AWAITING_CLEARED, {"batch_id": batch.created_at})
    return {"run_id": run_id}
