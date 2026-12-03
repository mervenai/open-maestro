"""The persona-review listing (e2 B1.5, MAE-133; build plan §4.2).

- ``GET /api/reviews?doc=&limit=``: every stored review across docs
  (``review.listing.list_reviews``): review dirs and ledger versions, with
  persona results, the ledger verdict, the matching ``cli-review`` run and
  ``current``/``stale``.
- ``GET /api/reviews/{review_id}/{persona}``: one stored report of a listed
  review (``review.listing.read_review_report``), stale ones included. For a
  doc's current or carried-from bytes this is the same text as
  ``GET /api/gates/report?doc=&persona=``.

Read-only: reviews are not started from the console (DN-e2-7).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Query, Request
from fastapi import Path as PathParam
from fastapi.responses import JSONResponse

from open_maestro.milestones.store import MilestoneStore
from open_maestro.review.listing import (
    REVIEW_ID_MAX,
    DocOutOfScope,
    UnknownDoc,
    UnknownReview,
    list_reviews,
    read_review_report,
)
from open_maestro.ui.auth import error_response
from open_maestro.ui.contract import REFUSAL_RESPONSES, ReviewList, ReviewReport
from open_maestro.ui.routes.gates import DOC_OUT_OF_SCOPE, UNKNOWN_DOC, not_initialized

router = APIRouter(prefix="/api")

UNKNOWN_REVIEW = "unknown_review"
#: The longest ``persona`` (``persona:<name>``) accepted; longer is a 422 (V2-04).
PERSONA_MAX = 64
#: An id over ``REVIEW_ID_MAX`` is echoed cut to this many chars plus "…" (MAE-262).
ECHO_MAX = 100


@router.get("/reviews", response_model=ReviewList, responses=REFUSAL_RESPONSES)
def reviews(
    request: Request,
    doc: str | None = Query(None, min_length=1, max_length=512),
    limit: int = Query(100, ge=1, le=500),
) -> dict[str, Any] | JSONResponse:
    """Why: MAE-133: list the persona reviews, not only the current bytes'.
    What: ``ReviewList`` newest first, at most ``limit``; ``doc`` keeps one
    doc's reviews. 404 ``not_initialized`` / ``unknown_doc``; 422
    ``doc_out_of_scope`` (as ``GET /api/gates``).
    Test: tests/test_ui_reviews.py.
    """
    root: Path = request.app.state.project_root
    if not MilestoneStore(root).exists():
        return not_initialized()
    try:
        return {"reviews": list_reviews(root, doc, limit)}
    except DocOutOfScope:
        return error_response(
            422, DOC_OUT_OF_SCOPE, f"{doc!r} is not a gated doc of this project.", doc=doc
        )
    except UnknownDoc:
        return error_response(404, UNKNOWN_DOC, f"No doc {doc!r}.", doc=doc)


@router.get("/reviews/{review_id}/{persona}", response_model=ReviewReport)
def review_report(
    request: Request, review_id: str, persona: str = PathParam(..., max_length=PERSONA_MAX)
) -> dict[str, Any] | JSONResponse:
    """Why: a listed review whose doc has changed is out of reach of
    ``/api/gates/report`` (current and carried-from bytes only).
    What: ``ReviewReport``; ``persona`` may be ``persona:<name>`` (at most
    ``PERSONA_MAX`` chars, else 422). 404 ``not_initialized``; 404
    ``unknown_review`` for an id over 200 chars (``REVIEW_ID_MAX``; echoed
    cut to ``ECHO_MAX`` + "…") or not ``<stem>-<sha16>``, an unknown persona
    or no stored report.
    Test: tests/test_ui_reviews.py::test_review_report_serves_a_stored_report_redacted,
    ::test_review_report_bounds_what_a_404_echoes.
    """
    root: Path = request.app.state.project_root
    if not MilestoneStore(root).exists():
        return not_initialized()
    try:
        if len(review_id) > REVIEW_ID_MAX:  # never reaches the filesystem
            review_id = f"{review_id[:ECHO_MAX]}…"
            raise UnknownReview(review_id)
        return read_review_report(root, review_id, persona)
    except UnknownReview:
        return error_response(
            404,
            UNKNOWN_REVIEW,
            f"No stored {persona} report in review {review_id!r}.",
            review_id=review_id,
            persona=persona,
        )
