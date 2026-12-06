"""Usage rollups per milestone, agent, model and runtime (e3 S4, MAE-296, DN-e3.6).

Registered empty by S0 (MAE-288) so S4 adds routes here without editing
``ui/app.py``. Owner: S4 (``GET /api/usage``).
"""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(prefix="/api")
