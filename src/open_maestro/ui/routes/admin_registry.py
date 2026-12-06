"""Admin > Agents, Sources & skills, MCP and Sync now (e3 S3, MAE-293/294,
DN-e3.7, DN-e3.8).

Registered empty by S0 (MAE-288) so S3 adds routes here without editing
``ui/app.py``. Owner: S3 (``GET /api/admin/agents|sources|skills|mcp``,
``POST /api/admin/sources/{kind}/{name}/sync``).
"""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(prefix="/api")
