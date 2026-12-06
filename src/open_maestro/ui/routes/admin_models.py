"""Admin > Models: catalogue table, safe capability edits, quota clear (e3 S2,
MAE-291/292, DN-e3.3, DN-e3.5).

Registered empty by S0 (MAE-288) so S2 adds routes here without editing
``ui/app.py``. Owner: S2 (``GET /api/admin/models``,
``PATCH /api/admin/capabilities/{model_id}``, ``POST /api/admin/quota/clear``).
"""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(prefix="/api")
