"""One out-of-range stored time must not take a console screen down (MAE-280, V3-01).

``9999-12-31T23:59:59-05:00`` parses, but moving it to UTC overflows. Before the
fix one such value in ``milestones.yaml``, ``prompt_history.yaml`` or a gate
ledger made ``/api/milestones``, ``/api/prompts`` or ``/api/reviews`` answer
500 (security scan v4.3.0, probe ``time_routes_probe.py``).
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path

import pytest

pytest.importorskip("fastapi")

import httpx  # noqa: E402
import yaml  # noqa: E402

from open_maestro.ui.app import create_app  # noqa: E402
from open_maestro.ui.demo import copy_fixture  # noqa: E402

BAD = "9999-12-31T23:59:59-05:00"
TOKEN = "t"
PORT = 8791
ROUTES = ["/api/milestones", "/api/prompts?milestone=default/design-blueprint", "/api/reviews"]


def _gate_ledger(root: Path) -> None:
    path = next((root / ".open-maestro" / "gates").glob("*.json"))
    data = json.loads(path.read_text(encoding="utf-8"))
    data[0]["at"] = BAD
    path.write_text(json.dumps(data), encoding="utf-8")


def _prompt_history(root: Path) -> None:
    path = root / ".open-maestro" / "prompt_history.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["runs"][0]["last_run_at"] = BAD
    path.write_text(yaml.safe_dump(data), encoding="utf-8")


def _plan(root: Path) -> None:
    path = root / ".open-maestro" / "milestones.yaml"
    text = path.read_text(encoding="utf-8")
    path.write_text(re.sub(r"last_updated: .*", f"last_updated: '{BAD}'", text, count=1), "utf-8")


@pytest.mark.parametrize("corrupt", [_gate_ledger, _prompt_history, _plan])
async def test_one_out_of_range_time_keeps_the_routes_up(
    tmp_path: Path, corrupt: Callable[[Path], None]
) -> None:
    """Why: MAE-280 (V3-01): one bad value in a protected state file made the
    Milestones board, Launch or Gates & Review fail until fixed by hand.
    What: demo fixture with BAD in the gate ledger ``at``, a prompt history
    ``last_run_at`` or the plan's ``last_updated`` -> all three routes 200.
    Test: this test."""
    root = copy_fixture(tmp_path)
    corrupt(root)
    app = create_app(root, token=TOKEN, port=PORT, static_dir=root / "nostatic")
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url=f"http://127.0.0.1:{PORT}") as c:
        assert (await c.post("/api/auth", json={"token": TOKEN})).status_code == 204
        status = {url: (await c.get(url)).status_code for url in ROUTES}
    assert status == dict.fromkeys(ROUTES, 200)
