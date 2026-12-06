"""Admin > Models and the degrade path (e3 S2, MAE-291/292; plan DN-e3.3, DN-e3.5).

A corrupt project ``capabilities.yaml`` must not break ``GET /api/models``,
``GET /api/project`` or an unpinned launch (X-2); the table joins availability,
quota and latency per model (X-3); edits go through ``safe_write`` with
``If-Match``.
"""

from __future__ import annotations

import hashlib
import subprocess
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("sse_starlette")

from ui_console_support import (  # noqa: E402
    console_client,
    console_context,
    init_project,
    wait_run_done,
)

from open_maestro.config.capabilities import CapabilityRegistry  # noqa: E402
from open_maestro.runtime import availability, factory  # noqa: E402
from open_maestro.runtime import quota as quota_mod  # noqa: E402

BAD_YAML = "models:\n  claude-haiku: [\n"
#: The demo fixture's file (S0): comments around the one override.
DEMO = (
    "# Demo project capability overrides.\n"
    "models:\n"
    "  claude-haiku:\n"
    "    capabilities:\n"
    "      # Same value as the packaged default.\n"
    "      relative_cost: 2.0\n"
)
HAIKU_ID = "claude-haiku-4-5-20251001"
#: How a project file is named to the browser and the run record (critique L2).
REL = ".open-maestro/capabilities.yaml"
PLANTED_KEY = "sk-ant-api03-" + "Q" * 40


@pytest.fixture(autouse=True)
def clean_quota() -> Iterator[None]:
    """Why/What: the exhausted set is process-wide; every test starts and ends empty."""
    quota_mod.clear()
    yield
    quota_mod.clear()


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """Why/What: the initialised fixture project (cwd). Test: fixture."""
    init_project(tmp_path)
    return tmp_path


def _corrupt(root: Path) -> Path:
    path = root / ".open-maestro" / "capabilities.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(BAD_YAML, encoding="utf-8")
    return path


@pytest.fixture
def routable(monkeypatch: pytest.MonkeyPatch) -> None:
    """Why/What: claude-cli looks installed so an unpinned turn can route on a
    machine without backends (the X-2 scratch console has one)."""
    monkeypatch.setattr(factory, "list_runtimes", lambda: {"claude-cli": True})
    monkeypatch.setattr(factory, "is_model_available", lambda runtime, model: True)


def _unpinned(root: Path, **overrides: Any):
    ctx = console_context(root, dry_run=True)
    ctx.default_runtime = None
    for key, value in overrides.items():
        setattr(ctx, key, value)
    return ctx


# --- degrade (MAE-292 AC5, X-2) ----------------------------------------------


async def test_models_answers_with_config_error(project: Path) -> None:
    bad = _corrupt(project)
    async with console_client(project, _unpinned(project)) as (client, _):
        resp = await client.get("/api/models")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert bad.is_file() and body["config_error"]["file"] == REL
    assert body["config_error"]["line"] == 3
    assert str(bad.parent) not in resp.text  # no absolute path (L2)
    assert any(m["id"] == "claude-haiku" for m in body["models"])


async def test_models_has_no_config_error_when_valid(project: Path) -> None:
    async with console_client(project, _unpinned(project)) as (client, _):
        body = (await client.get("/api/models")).json()
    assert body["config_error"] is None


@pytest.mark.parametrize("pin", [None, "claude-haiku", "claude-haiku-4-5-20251001"])
async def test_project_answers_with_a_pin(project: Path, pin: str | None) -> None:
    _corrupt(project)
    ctx = _unpinned(project, default_model=pin)
    async with console_client(project, ctx) as (client, _):
        resp = await client.get("/api/project")
    assert resp.status_code == 200, resp.text
    assert resp.json()["config_error"]["file"] == REL  # QA F-1: same shape as /api/models
    assert resp.json()["config_error"]["line"] == 3


async def test_project_has_no_config_error_when_valid(project: Path) -> None:
    async with console_client(project, _unpinned(project)) as (client, _):
        assert (await client.get("/api/project")).json()["config_error"] is None


async def test_unpinned_dry_run_launch_degrades(project: Path, routable: None) -> None:
    bad = _corrupt(project)
    async with console_client(project, _unpinned(project)) as (client, app):
        resp = await client.post("/api/runs", json={"text": "summarize the readme", "chain": False})
        assert resp.status_code == 202, resp.text
        record = await wait_run_done(client, app, resp.json()["run_id"])
    assert record["status"] != "aborted", record
    assert record["runtime"] == "claude-cli", (record.get("error"), record.get("notices"))
    assert bad.is_file()
    notice = f"capability file {REL} is invalid"
    assert sum(notice in n for n in record["notices"]) == 1
    assert "backend" not in (record.get("error") or "")


async def test_unpinned_abort_names_the_file_and_the_backend(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With no backend at all the abort names the invalid file first and the
    missing backend too (critique L7b), and the notice is recorded once (F-5)."""
    _corrupt(project)
    monkeypatch.setattr(factory, "list_runtimes", lambda: {})
    async with console_client(project, _unpinned(project)) as (client, app):
        resp = await client.post("/api/runs", json={"text": "summarize the readme", "chain": False})
        assert resp.status_code == 202, resp.text
        record = await wait_run_done(client, app, resp.json()["run_id"])
    notice = f"capability file {REL} is invalid"
    hints = [n for n in record["notices"] if notice in n]
    assert len(hints) == 1, record["notices"]
    assert hints[0].index(notice) < hints[0].index("Check that a backend is installed")


async def client_events(project: Path, record: dict[str, Any]) -> str:
    """What: the run's error and notice text (the abort lines reach the record)."""
    parts = [record.get("error") or "", record.get("result_text") or ""]
    parts += list(record.get("notices") or [])
    sidecar = project / ".open-maestro" / "runs" / f"{record['id']}.events.jsonl"
    if sidecar.exists():
        parts.append(sidecar.read_text(encoding="utf-8"))
    return "\n".join(parts)


@pytest.mark.parametrize(
    ("where", "model", "remedy"),
    [
        ("body", "claude-haiku", "launch without a model"),
        # A model only the broken file defines is config_error, not unknown_pin.
        ("body", "my-local-model", "launch without a model"),
        ("console", "claude-haiku", "clear the console default model"),
    ],
)
async def test_pinned_launch_is_refused_with_config_error(
    project: Path, where: str, model: str, remedy: str
) -> None:
    bad = _corrupt(project)
    ctx = _unpinned(project, default_model=model if where == "console" else None)
    body: dict[str, Any] = {"text": "hi"}
    if where == "body":
        body["model"] = model
    async with console_client(project, ctx) as (client, _):
        resp = await client.post("/api/runs", json=body)
        preview = await client.post("/api/runs/preview", json=body)
    assert resp.status_code == 422, resp.text
    assert resp.json()["error"] == "config_error"
    assert bad.is_file() and resp.json()["file"] == REL
    assert remedy in resp.json()["detail"]
    assert preview.status_code == 422 and preview.json()["error"] == "config_error"


def test_model_resolution_degrades_to_the_packaged_catalogue(project: Path) -> None:
    """Review I2: runtimes resolve ids through ModelResolver; a bad file used to
    leave it an empty registry (the id passed through unresolved)."""
    from open_maestro.config.models import ModelResolver

    _corrupt(project)
    assert ModelResolver().resolve("claude-haiku", "claude-cli") == HAIKU_ID


# --- the table (MAE-291, X-3) -----------------------------------------------


def _seed(root: Path, text: str = DEMO) -> Path:
    path = root / ".open-maestro" / "capabilities.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _rows(body: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {row["id"]: row for row in body["rows"]}


async def test_table_lists_every_model_without_the_raw_file(project: Path) -> None:
    path = _seed(project)
    async with console_client(project) as (client, _):
        resp = await client.get("/api/admin/models")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert list(_rows(body)) == list(CapabilityRegistry.load().models)
    haiku = _rows(body)["claude-haiku"]
    assert haiku["overridden_fields"] == ["relative_cost"]
    assert haiku["runtimes"] == [{"runtime": "claude-cli", "identifier": HAIKU_ID}]
    assert haiku["prices_editable"] is False and _rows(body)["deepseek-flash"]["prices_editable"]
    assert haiku["quota"] == {
        "exhausted": False,
        "scope": f"this console since {body['quota_since']}",
    }
    assert body["project_file"] == {
        "path": str(path),
        "exists": True,
        "etag": hashlib.sha256(path.read_bytes()).hexdigest(),
        "has_comments": True,
        "tracked": False,
    }
    assert body["config_error"] is None
    assert "Same value as the packaged default" not in resp.text


async def test_latency_joins_by_id_then_identifier(project: Path) -> None:
    """Uses the committed QA seed (X-3): id key, identifier key, unmatched key."""
    seed = Path(__file__).parent / "fixtures" / "e3-qa" / "home" / "latency.yaml"
    target = Path.home() / ".open-maestro" / "latency.yaml"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(seed.read_text(encoding="utf-8"), encoding="utf-8")
    async with console_client(project) as (client, _):
        body = (await client.get("/api/admin/models")).json()
    rows = _rows(body)
    assert (rows["claude-haiku"]["tokens_per_second"], rows["claude-haiku"]["latency_key"]) == (
        82.4,
        "claude-haiku",
    )
    assert rows["claude-sonnet"]["latency_key"] == "claude-sonnet-5-5"
    assert rows["claude-sonnet"]["tokens_per_second"] == 41.0
    assert rows["claude-opus-5-5"]["tokens_per_second"] is None
    assert body["other_latency"] == [{"key": "unknown", "tokens_per_second": 12.5}]
    assert "router reads the model id key" in body["latency_note"]


async def test_endpoint_is_masked(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A hand-edited endpoint with a pasted key and a token URL leaks neither."""
    _seed(
        project,
        "models:\n  deepseek-flash:\n    endpoint:\n      runtime: openai-sdk\n"
        f"      base_url: https://user:tok3n@api.example.com/v1?key={PLANTED_KEY}\n"
        f"      api_key_env: {PLANTED_KEY}\n",
    )
    monkeypatch.setenv("DASHSCOPE_API_KEY", PLANTED_KEY)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    async with console_client(project) as (client, _):
        resp = await client.get("/api/admin/models")
    rows = _rows(resp.json())
    # QA F-7: a cloud openai-sdk row names the variable its reason names.
    assert rows["openai-gpt4o-mini"]["api_key_env"] == {"name": "OPENAI_API_KEY", "set": False}
    assert rows["qwen-plus"]["api_key_env"] == {"name": "DASHSCOPE_API_KEY", "set": True}
    assert rows["claude-haiku"]["api_key_env"] is None
    assert rows["ollama-llama3-3"]["api_key_env"] is None
    assert rows["deepseek-flash"]["endpoint"] == {
        "runtime": "openai-sdk",
        "base_url": "https://api.example.com/v1",
        "api_key_env": {"name": "<not an environment variable name>", "set": False},
    }
    assert rows["qwen-plus"]["endpoint"]["api_key_env"] == {
        "name": "DASHSCOPE_API_KEY",
        "set": True,
    }
    assert PLANTED_KEY not in resp.text and "tok3n" not in resp.text


async def test_availability_reason_per_row(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(availability, "_has_binary", lambda name: False)
    calls: list[int] = []
    monkeypatch.setattr(availability, "_ollama_models", lambda: calls.append(1) or set())
    async with console_client(project) as (client, _):
        rows = _rows((await client.get("/api/admin/models")).json())
    assert rows["claude-haiku"]["available"] is False
    assert rows["claude-haiku"]["unavailable_reason"] == "claude-cli: the claude CLI is not on PATH"
    assert len(calls) <= 1  # one Ollama fetch per request (MAE-291 AC4)


async def test_quota_state_and_clear(project: Path) -> None:
    quota_mod.mark_exhausted(HAIKU_ID)
    quota_mod.mark_exhausted("deepseek-flash")
    async with console_client(project) as (client, _):
        before = _rows((await client.get("/api/admin/models")).json())
        cleared = await client.post("/api/admin/quota/clear")
        after = _rows((await client.get("/api/admin/models")).json())
    assert before["claude-haiku"]["quota"]["exhausted"] is True
    assert before["deepseek-flash"]["quota"]["exhausted"] is True
    assert cleared.status_code == 200
    assert cleared.json() == {"cleared": ["claude-haiku-4-5-20251001", "deepseek-flash"]}
    assert not any(row["quota"]["exhausted"] for row in after.values())
    assert quota_mod.exhausted() == set()


QA_SEEDS = Path(__file__).parent / "fixtures" / "e3-qa"


async def test_step0_a_scripted_quota_error_marks_the_model(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """S2 step 0: a scripted turn with ``is_error`` and ``quota_exhausted``
    metadata reaches ``quota.mark_exhausted`` (``orchestrator/pm.py:503``), so
    the X-3 "Clear quota" clause can run on a scratch scripted console with the
    committed QA script ``tests/fixtures/e3-qa/e3-quota.yaml``."""
    monkeypatch.setenv("OPEN_MAESTRO_SCRIPT", str(QA_SEEDS / "e3-quota.yaml"))
    monkeypatch.setenv("OPEN_MAESTRO_SCRIPT_FAST", "1")
    async with console_client(project) as (client, app):
        resp = await client.post("/api/runs", json={"text": "hi", "chain": False})
        assert resp.status_code == 202, resp.text
        await wait_run_done(client, app, resp.json()["run_id"])
        rows = _rows((await client.get("/api/admin/models")).json())
        cleared = (await client.post("/api/admin/quota/clear")).json()
    assert rows["claude-haiku"]["quota"]["exhausted"] is True
    assert cleared == {"cleared": ["claude-haiku"]}


# --- edits (MAE-292) ----------------------------------------------------------


async def _etag(client: Any) -> str:
    return (await client.get("/api/admin/models")).json()["project_file"]["etag"]


async def test_patch_writes_and_the_catalogue_follows(project: Path) -> None:
    path = _seed(project)
    async with console_client(project) as (client, _):
        tag = await _etag(client)
        resp = await client.patch(
            "/api/admin/capabilities/claude-haiku",
            json={"tier": "premium", "relative_cost": 0.9},
            headers={"If-Match": f'"{tag}"'},
        )
        catalogue = {m["id"]: m for m in (await client.get("/api/models")).json()["models"]}
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["changed"] is True and body["comments_preserved"] is True
    assert (body["row"]["tier"], body["row"]["relative_cost"]) == ("premium", 0.9)
    assert sorted(body["row"]["overridden_fields"]) == ["relative_cost", "tier"]
    assert body["project_file"]["etag"] == hashlib.sha256(path.read_bytes()).hexdigest() != tag
    assert catalogue["claude-haiku"]["tier"] == "premium"
    assert "# Same value as the packaged default." in path.read_text()
    assert (path.parent / "capabilities.yaml.bak").read_text() == DEMO


@pytest.mark.parametrize(
    ("model_id", "body", "headers", "status", "code"),
    [
        ("claude-haiku", {"relative_cost": 1}, {}, 428, "precondition_required"),
        ("claude-haiku", {"relative_cost": 1}, {"If-Match": "0" * 64}, 409, "drift"),
        ("no-such-model", {"relative_cost": 1}, None, 404, "unknown_model"),
        ("claude-haiku", {"price_input_per_million": 1}, None, 422, "field_not_editable"),
        ("claude-haiku", {"tier": "galactic"}, None, 422, "invalid_capability"),
        ("claude-haiku", {"relative_cost": -1}, None, 422, "invalid_capability"),
        ("claude-haiku", {"identifiers": {"claude-cli": "x"}}, None, 422, "invalid_request"),
        ("claude-haiku", {}, None, 422, "invalid_capability"),
        # Critique L6: no coercion of a bool or a numeric string.
        ("claude-haiku", {"relative_cost": True}, None, 422, "invalid_request"),
        ("claude-haiku", {"relative_cost": "1e3"}, None, 422, "invalid_request"),
    ],
)
async def test_patch_refusals_leave_the_file_byte_identical(
    project: Path,
    model_id: str,
    body: dict[str, Any],
    headers: dict[str, str] | None,
    status: int,
    code: str,
) -> None:
    path = _seed(project)
    before = path.read_bytes()
    async with console_client(project) as (client, _):
        sent = headers if headers is not None else {"If-Match": await _etag(client)}
        resp = await client.patch(f"/api/admin/capabilities/{model_id}", json=body, headers=sent)
    assert resp.status_code == status, resp.text
    assert resp.json()["error"] == code
    if code == "invalid_capability" and body:
        assert resp.json()["field"] == next(iter(body))
    assert path.read_bytes() == before
    assert sorted(p.name for p in path.parent.glob("capabilities.yaml.bak*")) == []


async def test_patch_tracked_file_needs_confirmation(project: Path) -> None:
    path = _seed(project)
    git = ["git", "-C", str(project), "-c", "user.email=t@t", "-c", "user.name=t"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "add", "-f", str(path)], check=True)
    subprocess.run([*git, "commit", "-qm", "track"], check=True)
    async with console_client(project) as (client, _):
        listed = (await client.get("/api/admin/models")).json()["project_file"]
        url = "/api/admin/capabilities/claude-haiku"
        headers = {"If-Match": listed["etag"]}
        refused = await client.patch(url, json={"relative_cost": 0.9}, headers=headers)
        confirmed = await client.patch(
            url, json={"relative_cost": 0.9, "confirm_tracked": True}, headers=headers
        )
    assert listed["tracked"] is True
    assert (refused.status_code, refused.json()["error"]) == (409, "tracked_by_git")
    assert confirmed.status_code == 200, confirmed.text


async def test_patch_refuses_a_symlink(project: Path, tmp_path_factory: Any) -> None:
    target = tmp_path_factory.mktemp("elsewhere") / "caps.yaml"
    target.write_text(DEMO, encoding="utf-8")
    link = project / ".open-maestro" / "capabilities.yaml"
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(target)
    async with console_client(project) as (client, _):
        resp = await client.patch(
            "/api/admin/capabilities/claude-haiku",
            json={"relative_cost": 0.9},
            headers={"If-Match": await _etag(client)},
        )
    assert (resp.status_code, resp.json()["error"]) == (409, "symlink_refused")
    assert target.read_text() == DEMO


async def test_patch_on_a_corrupt_file_is_config_error(project: Path) -> None:
    path = _corrupt(project)
    async with console_client(project) as (client, _):
        listed = (await client.get("/api/admin/models")).json()
        resp = await client.patch(
            "/api/admin/capabilities/claude-haiku",
            json={"relative_cost": 0.9},
            headers={"If-Match": listed["project_file"]["etag"]},
        )
    assert listed["config_error"]["file"] == REL
    assert (resp.status_code, resp.json()["error"]) == (422, "config_error")
    assert path.read_text() == BAD_YAML


# --- critique / QA follow-ups (2026-12-07) -------------------------------------


@pytest.mark.parametrize("kind", ["directory", "unreadable"])
async def test_unreadable_file_still_lists_the_table(project: Path, kind: str) -> None:
    """Critique M1: a directory or a chmod 0 file at the project path answered
    500; the table must answer 200 with ``config_error`` naming the file."""
    path = project / ".open-maestro" / "capabilities.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    if kind == "directory":
        path.mkdir()
    else:
        path.write_text(DEMO, encoding="utf-8")
        path.chmod(0)
    try:
        async with console_client(project) as (client, _):
            resp = await client.get("/api/admin/models")
    finally:
        if kind == "unreadable":
            path.chmod(0o600)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["config_error"]["file"] == REL
    assert body["project_file"]["exists"] is True and body["project_file"]["tracked"] is False
    assert "claude-haiku" in _rows(body)


async def test_default_model_patch_on_a_corrupt_file_is_config_error(project: Path) -> None:
    """Critique M5: S1's default-model PATCH validates against the console's
    project catalogue through ``load_checked``: a corrupt project file is
    422 ``config_error`` naming it, never a 500, and nothing is written."""
    _corrupt(project)
    ctx = _unpinned(project)
    async with console_client(project, ctx) as (client, _):
        got = await client.get("/api/console/settings")
        resp = await client.patch(
            "/api/console/settings",
            json={"default_model": "claude-haiku"},
            headers={"If-Match": got.json()["etag"]},
        )
    assert got.status_code == 200, got.text
    assert resp.status_code == 422, resp.text
    assert (resp.json()["error"], resp.json()["file"]) == ("config_error", REL)
    assert ctx.default_model is None
    assert not (project / ".open-maestro" / "console.yaml").exists()


@pytest.mark.parametrize(
    ("fields", "default_model", "refused"),
    [
        ({"runtime": "claude-cli", "model": "claude-haiku", "session_id": "s-1"}, None, True),
        ({}, "claude-haiku", True),  # seeded on the console default
        ({}, None, False),  # unpinned: routes on the packaged catalogue
    ],
)
async def test_pinned_follow_up_is_refused_with_config_error(
    project: Path, fields: dict[str, Any], default_model: str | None, refused: bool
) -> None:
    """Critique L7a: a follow-up pinned to its run's model or the console
    default goes through the same 422 gate as ``POST /api/runs``."""
    from open_maestro.turns.records import RunRecord, RunRecordStore, RunStatus

    record = RunRecord(
        id="SRC-1",
        started=datetime(2026, 12, 7, tzinfo=UTC),
        status=RunStatus.COMPLETED,
        surface="ui",
        **fields,
    )
    RunRecordStore(project).finalize(record, "done")
    _corrupt(project)
    ctx = _unpinned(project, default_model=default_model)
    async with console_client(project, ctx) as (client, app):
        resp = await client.post("/api/runs/SRC-1/follow-up", json={"text": "Again."})
        if resp.status_code == 202:
            await wait_run_done(client, app, resp.json()["run_id"])
    if refused:
        assert resp.status_code == 422, resp.text
        assert (resp.json()["error"], resp.json()["file"]) == ("config_error", REL)
    else:
        assert resp.status_code == 202, resp.text


def test_quota_clear_returns_what_it_cleared_atomically() -> None:
    """Critique L3: clear() snapshots and empties under one lock."""
    quota_mod.mark_exhausted("a")
    quota_mod.mark_exhausted("b")
    assert quota_mod.clear() == {"a", "b"}
    assert quota_mod.clear() == set() and quota_mod.exhausted() == set()
