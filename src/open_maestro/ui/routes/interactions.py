"""Mid-turn operator questions from ``WebIO`` (MAE-128, design §7.5).

``GET /api/interactions`` lists the open questions (escalation confirm, repo
clarification) and ``POST /api/interactions/{id} {value}`` answers one. A
``null`` value is Esc: the turn treats it as cancelled. Values are checked
against the interaction's kind (bool for confirm, a choice value for select, a
list of choice values for checkbox, a string for text).
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from open_maestro.ui.auth import error_response
from open_maestro.ui.routes.runs import console_unavailable
from open_maestro.ui.webio import (
    InteractionAlreadyResolved,
    InteractionNotFound,
    InvalidInteractionValue,
    WebIO,
)

router = APIRouter(prefix="/api")

UNKNOWN_INTERACTION = "unknown_interaction"
ALREADY_RESOLVED = "already_resolved"
INVALID_VALUE = "invalid_value"


class AnswerBody(BaseModel):
    """Why/What: ``{"value": ...}``; the key is required, ``null`` means Esc.
    Test: {} -> 422."""

    value: Any


def _webio(request: Request) -> WebIO | None:
    return getattr(request.app.state, "webio", None)


@router.get("/interactions", response_model=None)
def interactions(request: Request) -> dict[str, Any] | JSONResponse:
    """Why: the Inbox shows questions a running turn is blocked on.
    What: ``{pending: [{id, run_id, key, kind, message, choices?, default, created}]}``.
    Test: an escalation confirm appears here while the turn waits."""
    webio = _webio(request)
    if webio is None:
        return console_unavailable()
    return {"pending": [item.to_json() for item in webio.pending()]}


@router.post("/interactions/{interaction_id}", status_code=204, response_model=None)
async def answer(interaction_id: str, body: AnswerBody, request: Request) -> Response:
    """Why: unblocks the waiting turn with the operator's answer.
    What: 204; 404 ``unknown_interaction``; 409 ``already_resolved`` (answered,
    timed out or cancelled); 422 ``invalid_value``.
    Test: answering twice -> 204 then 409."""
    webio = _webio(request)
    if webio is None:
        return console_unavailable()
    try:
        webio.resolve(interaction_id, body.value)
    except InteractionAlreadyResolved:
        return error_response(409, ALREADY_RESOLVED, "This question was already answered.")
    except InteractionNotFound:
        return error_response(404, UNKNOWN_INTERACTION, f"No interaction {interaction_id!r}.")
    except InvalidInteractionValue as exc:
        return error_response(422, INVALID_VALUE, str(exc))
    return Response(status_code=204)
