"""Console settings: the persisted default model (e3 S1, MAE-290, DN-e3.1).

Registered empty by S0 (MAE-288) so S1 adds routes here without editing
``ui/app.py``. Owner: S1 (``GET``/``PATCH /api/console/settings``).
"""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(prefix="/api")
