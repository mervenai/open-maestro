"""``GET /api/usage`` (e3 S4, MAE-296/AC1-AC2, AC5; X-6) over the demo fixture.

The demo's seeded records are the X-6 numbers: groups ``default/design-blueprint``,
``default/execution-planning``, ``default/intake-discovery`` and ``Unattributed``
whose sums equal the fixture files, coverage equal to the number of files.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml
from console_session import sign_in

pytest.importorskip("fastapi")

from open_maestro.turns.records import RunRecord, RunRecordStore, RunStatus  # noqa: E402
from open_maestro.ui import demo  # noqa: E402
from open_maestro.ui.app import create_app  # noqa: E402
from open_maestro.ui.contract import UsageRollup  # noqa: E402

PORT = 8798
TOKEN = "usage-token"
MILESTONES = [
    "default/design-blueprint",
    "default/execution-planning",
    "default/intake-discovery",
    "Unattributed",
]


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return demo.copy_fixture(tmp_path, now=datetime(2027, 3, 4, 15, 0, tzinfo=UTC))


@pytest.fixture
async def client(root: Path) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(root, token=TOKEN, port=PORT, static_dir=root)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url=f"http://127.0.0.1:{PORT}") as c:
        await sign_in(c, TOKEN)
        yield c


def _fixture_records(root: Path) -> list[dict[str, Any]]:
    runs = RunRecordStore(root).runs_dir
    return [yaml.safe_load(p.read_text(encoding="utf-8")) for p in sorted(runs.glob("*.yaml"))]


async def test_demo_milestone_rollup_matches_the_fixture(
    client: httpx.AsyncClient, root: Path
) -> None:
    """X-6: the four demo groups, sums equal to the fixture files."""
    resp = await client.get("/api/usage", params={"group_by": "milestone"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    UsageRollup.model_validate(body)
    assert sorted(g["label"] for g in body["groups"]) == sorted(MILESTONES)
    assert body["groups"][-1]["label"] == "Unattributed"
    records = _fixture_records(root)
    assert body["coverage"]["runs"] == len(records) == 11
    assert body["coverage"]["unattributed_runs"] == 1
    assert body["coverage"]["keep"] == 200 and body["coverage"]["truncated"] is False
    groups = {g["label"]: g for g in body["groups"]}
    for label in MILESTONES[:3]:
        milestone = label.split("/")[1]
        mine = [r for r in records if r.get("milestone_id") == milestone]
        assert groups[label]["runs"] == len(mine)
        assert groups[label]["cost"] == pytest.approx(sum(r["cost"] for r in mine))
        assert groups[label]["by_basis"]["scripted"] == pytest.approx(groups[label]["cost"])
    # The follow-up of design-003 counts under design-blueprint (4 runs, not 3).
    assert groups["default/design-blueprint"]["runs"] == 4
    assert body["totals"]["by_basis"]["scripted"] == pytest.approx(sum(r["cost"] for r in records))


@pytest.mark.parametrize("group_by", ["agent", "model", "runtime"])
async def test_other_groupings_have_the_same_shape(
    client: httpx.AsyncClient, group_by: str
) -> None:
    body = (await client.get("/api/usage", params={"group_by": group_by})).json()
    UsageRollup.model_validate(body)
    assert body["group_by"] == group_by
    assert all(g["key"].startswith(f"{group_by}:") for g in body["groups"])


async def test_runtime_grouping_splits_the_demo(client: httpx.AsyncClient) -> None:
    body = (await client.get("/api/usage?group_by=runtime")).json()
    assert {g["label"] for g in body["groups"]} == {"claude-cli", "openai-sdk"}


async def test_default_group_by_is_milestone(client: httpx.AsyncClient) -> None:
    assert (await client.get("/api/usage")).json()["group_by"] == "milestone"


async def test_unknown_group_by_is_422(client: httpx.AsyncClient) -> None:
    resp = await client.get("/api/usage?group_by=prompt")
    assert resp.status_code == 422
    assert resp.json()["error"] == "invalid_group_by"


@pytest.mark.parametrize("since", ["yesterday", "2026-13-01", "12/01/2026"])
async def test_bad_since_is_422_invalid_usage_since(client: httpx.AsyncClient, since: str) -> None:
    resp = await client.get("/api/usage", params={"since": since})
    assert resp.status_code == 422
    assert resp.json()["error"] == "invalid_usage_since"


async def test_since_filters_and_is_echoed(client: httpx.AsyncClient) -> None:
    body = (await client.get("/api/usage", params={"since": "2099-01-01"})).json()
    assert body["groups"] == [] and body["coverage"]["runs"] == 0
    assert body["coverage"]["since"] == "2099-01-01T00:00:00Z"


async def test_usage_requires_a_session(root: Path) -> None:
    app = create_app(root, token=TOKEN, port=PORT, static_dir=root)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url=f"http://127.0.0.1:{PORT}") as c:
        assert (await c.get("/api/usage")).status_code == 401


async def test_a_new_record_shows_up_on_the_next_call(
    client: httpx.AsyncClient, root: Path
) -> None:
    """MAE-296/AC5: the memo is keyed on the files, so a finished run counts at once."""
    before = {g["label"]: g for g in (await client.get("/api/usage")).json()["groups"]}
    RunRecordStore(root).finalize(
        RunRecord(
            id="01ZZZZZZZZZZZZZZZZZZZZZZZZ",
            status=RunStatus.COMPLETED,
            epic_id="default",
            milestone_id="design-blueprint",
            attributed_from="01JDYN3V8F5ZA1QJ7T4WC2MR6J",
            runtime="scripted",
            cost=0.01,
            cost_basis="scripted",
        )
    )
    after = {g["label"]: g for g in (await client.get("/api/usage")).json()["groups"]}
    label = "default/design-blueprint"
    assert after[label]["runs"] == before[label]["runs"] + 1
    assert after[label]["cost"] == pytest.approx(before[label]["cost"] + 0.01)


@pytest.mark.parametrize(
    "query",
    [
        "since=2026-12-01T05:00:00%2B05:00",  # URL-encoded offset (documented form)
        "since=2026-12-01T05:00:00+05:00",  # unescaped: ``+`` arrives as a space
        "since=2026-12-01T00:00:00Z",
    ],
)
async def test_since_with_an_offset(client: httpx.AsyncClient, query: str) -> None:
    """Critique LOW 14: ``+05:00`` works encoded or not, and is echoed in UTC."""
    resp = await client.get(f"/api/usage?{query}")
    assert resp.status_code == 200, resp.text
    assert resp.json()["coverage"]["since"] == "2026-12-01T00:00:00Z"


async def test_a_corrupt_record_is_counted_not_a_500(client: httpx.AsyncClient, root: Path) -> None:
    """Critique LOW 13: one unreadable file (and a hostile cost) at the route level."""
    before = (await client.get("/api/usage")).json()
    runs = RunRecordStore(root).runs_dir
    (runs / "zzz-corrupt.yaml").write_text("{{{\n", encoding="utf-8")
    (runs / "zzz-list.yaml").write_text("- a\n- b\n", encoding="utf-8")
    resp = await client.get("/api/usage")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    UsageRollup.model_validate(body)
    assert body["invalid_records"] == 2
    assert body["groups"] == before["groups"]
    assert body["coverage"]["runs"] == before["coverage"]["runs"]
