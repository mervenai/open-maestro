"""``GET``/``PATCH /api/console/settings`` (e3 S1, MAE-290, DN-e3.1, DN-e3.3).

Every refusal code, the file unchanged on each refusal, ``default_runtime``
never written, the demo/scripted skip of ``model_not_on_runtime``, and the new
default reaching the next run (launch and Inbox answer) without a restart.
"""

from __future__ import annotations

import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("sse_starlette")

import yaml  # noqa: E402
from test_api_contract_e2 import assert_matches  # noqa: E402
from ui_console_support import (  # noqa: E402
    RULINGS_TURN,
    console_client,
    console_context,
    design_turn,
    init_project,
    wait_run_done,
    write_script,
)

from open_maestro.turns.lock import RunLock  # noqa: E402
from open_maestro.ui import contract  # noqa: E402
from open_maestro.ui.bootstrap import ConsoleContext  # noqa: E402
from open_maestro.ui.console_settings import settings_path  # noqa: E402
from open_maestro.ui.safe_write import etag_of  # noqa: E402

URL = "/api/console/settings"
EMPTY_ETAG = etag_of(None)
DESIGN_LAUNCH = {"prompt_id": "design-001", "input_answers": {"focus": "claims"}, "chain": False}


@pytest.fixture
def project(tmp_path: Path) -> Path:
    init_project(tmp_path)
    return tmp_path


@pytest.fixture
def fast_script(project: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    path = write_script(project, [design_turn(), RULINGS_TURN])
    monkeypatch.setenv("OPEN_MAESTRO_SCRIPT", str(path))
    monkeypatch.setenv("OPEN_MAESTRO_SCRIPT_FAST", "1")
    yield path


def _ctx(root: Path, **fields: Any) -> ConsoleContext:
    ctx = console_context(root)
    for key, value in fields.items():
        setattr(ctx, key, value)
    return ctx


def _file(root: Path) -> bytes | None:
    path = settings_path(root)
    return path.read_bytes() if path.exists() else None


async def _patch(client: Any, body: dict[str, Any], etag: str | None = EMPTY_ETAG) -> Any:
    headers = {"If-Match": f'"{etag}"'} if etag is not None else {}
    return await client.patch(URL, json=body, headers=headers)


async def test_get_reports_source_and_etag(project: Path) -> None:
    """What: no file -> ``source: none``, the empty etag in body and header."""
    async with console_client(project) as (client, _app):
        resp = await client.get(URL)
    assert resp.status_code == 200
    body = resp.json()
    assert_matches(contract.ConsoleSettings, body)
    assert body == {
        "default_model": None,
        "derived_runtime": None,
        "source": "none",
        "file": ".open-maestro/console.yaml",
        "etag": EMPTY_ETAG,
    }
    assert resp.headers["etag"] == f'"{EMPTY_ETAG}"'


async def test_patch_saves_assigns_only_the_model_and_get_follows(project: Path) -> None:
    """MAE-290 AC1/AC2/AC4: 200, the file holds the id, the state dir is
    ignored, ``ctx.default_model`` changes and ``default_runtime`` does not."""
    ctx = _ctx(project, default_runtime="scripted")
    async with console_client(project, ctx) as (client, _app):
        resp = await _patch(client, {"default_model": "claude-haiku"})
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert_matches(contract.ConsoleSettings, body)
        saved = _file(project)
        assert saved is not None
        assert body["etag"] == etag_of(saved) and resp.headers["etag"] == f'"{body["etag"]}"'
        assert (body["default_model"], body["source"]) == ("claude-haiku", "file")
        assert body["derived_runtime"] == "claude-cli"
        again = (await client.get(URL)).json()
    assert again == body
    assert yaml.safe_load(saved) == {"version": 1, "default_model": "claude-haiku"}
    assert (project / ".open-maestro" / ".gitignore").is_file()
    assert (ctx.default_model, ctx.default_runtime) == ("claude-haiku", "scripted")


async def test_clear_removes_the_key_and_the_router_chooses(project: Path) -> None:
    ctx = _ctx(project)
    async with console_client(project, ctx) as (client, _app):
        first = (await _patch(client, {"default_model": "claude-haiku"})).json()
        resp = await _patch(client, {"default_model": None}, first["etag"])
    assert resp.status_code == 200, resp.text
    assert (resp.json()["default_model"], resp.json()["source"]) == (None, "none")
    assert yaml.safe_load(_file(project) or b"") == {"version": 1}
    assert ctx.default_model is None


async def test_missing_if_match_is_428(project: Path) -> None:
    async with console_client(project) as (client, _app):
        resp = await _patch(client, {"default_model": "claude-haiku"}, etag=None)
        empty = await _patch(client, {"default_model": "claude-haiku"}, etag="")
    assert resp.status_code == 428 and resp.json()["error"] == "precondition_required"
    assert empty.status_code == 428
    assert _file(project) is None


async def test_stale_if_match_is_drift(project: Path) -> None:
    async with console_client(project) as (client, _app):
        first = await _patch(client, {"default_model": "claude-haiku"})
        assert first.status_code == 200
        before = _file(project)
        resp = await _patch(client, {"default_model": "claude-sonnet"}, EMPTY_ETAG)
    assert resp.status_code == 409 and resp.json()["error"] == "drift"
    assert _file(project) == before


async def test_pinned_by_flag_writes_nothing(project: Path) -> None:
    """MAE-290 AC3: ``--model`` wins; PATCH answers 409 and writes nothing."""
    ctx = _ctx(project, default_model="claude-sonnet", console_settings_source="cli")
    async with console_client(project, ctx) as (client, _app):
        got = (await client.get(URL)).json()
        resp = await _patch(client, {"default_model": "claude-haiku"})
    assert (got["default_model"], got["source"]) == ("claude-sonnet", "cli")
    assert resp.status_code == 409 and resp.json()["error"] == "pinned_by_flag"
    assert _file(project) is None and ctx.default_model == "claude-sonnet"


@pytest.mark.parametrize(
    ("value", "code"),
    [
        ("fast", "use_model_id"),
        ("claude-haiku-4-5-20251001", "use_model_id"),
        ("no-such-model", "unknown_pin"),
    ],
)
async def test_non_ids_are_422(project: Path, value: str, code: str) -> None:
    ctx = _ctx(project)
    async with console_client(project, ctx) as (client, _app):
        resp = await _patch(client, {"default_model": value})
    assert resp.status_code == 422 and resp.json()["error"] == code
    assert_matches(contract.ApiError, resp.json())
    assert _file(project) is None and ctx.default_model is None


async def test_invalid_bodies_are_422_invalid_request(project: Path) -> None:
    async with console_client(project) as (client, _app):
        missing = await _patch(client, {})
        extra = await _patch(client, {"default_model": "claude-haiku", "default_runtime": "x"})
        empty = await _patch(client, {"default_model": ""})
    for resp in (missing, extra, empty):
        assert resp.status_code == 422 and resp.json()["error"] == "invalid_request"
    assert _file(project) is None


@pytest.mark.parametrize(
    ("runtime", "demo", "status"),
    [
        ("openai-sdk", False, 422),  # --runtime openai-sdk cannot serve a claude model
        ("openai-sdk", True, 200),  # the demo skips the check
        ("scripted", False, 200),  # a scripted console skips it
        (None, False, 200),  # no --runtime: nothing to check
    ],
)
async def test_model_not_on_runtime_and_its_skips(
    project: Path, runtime: str | None, demo: bool, status: int
) -> None:
    ctx = _ctx(project, default_runtime=runtime, demo=demo)
    async with console_client(project, ctx) as (client, _app):
        resp = await _patch(client, {"default_model": "claude-haiku"})
    assert resp.status_code == status, resp.text
    if status == 422:
        assert resp.json()["error"] == "model_not_on_runtime"
        assert _file(project) is None
    assert ctx.default_runtime == runtime


async def test_run_in_progress_is_409(project: Path) -> None:
    """OQ-e3-2: a run holding the project's run slot refuses the change."""
    async with console_client(project) as (client, _app):
        with RunLock(project).acquire("repl", "01REPLRUN"):
            resp = await _patch(client, {"default_model": "claude-haiku"})
    assert resp.status_code == 409 and resp.json()["error"] == "run_in_progress"
    assert resp.json()["holder"]["surface"] == "repl"
    assert _file(project) is None


async def test_tracked_by_git_needs_confirmation(project: Path) -> None:
    subprocess.run(["git", "init", "-q", str(project)], check=True)
    path = settings_path(project)
    path.write_text("default_model: claude-sonnet\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(project), "add", "-f", str(path)], check=True)
    etag = etag_of(path.read_bytes())
    async with console_client(project) as (client, _app):
        refused = await _patch(client, {"default_model": "claude-haiku"}, etag)
        assert refused.status_code == 409 and refused.json()["error"] == "tracked_by_git"
        assert path.read_text(encoding="utf-8") == "default_model: claude-sonnet\n"
        body = {"default_model": "claude-haiku", "confirm_tracked": True}
        confirmed = await _patch(client, body, etag)
    assert confirmed.status_code == 200, confirmed.text
    assert yaml.safe_load(path.read_text(encoding="utf-8"))["default_model"] == "claude-haiku"


async def test_symlinked_file_is_refused(project: Path, tmp_path_factory: Any) -> None:
    target = tmp_path_factory.mktemp("elsewhere") / "console.yaml"
    target.write_text("", encoding="utf-8")
    settings_path(project).symlink_to(target)
    async with console_client(project) as (client, _app):
        resp = await _patch(client, {"default_model": "claude-haiku"})
    assert resp.status_code == 409 and resp.json()["error"] == "symlink_refused"
    assert target.read_text(encoding="utf-8") == ""


async def test_the_next_launch_and_inbox_answer_use_the_new_default(
    project: Path, fast_script: Path
) -> None:
    """X-1a in-process: a default saved mid-session reaches the next run's
    record (``_shape``) and the Inbox answer's run (``awaiting.py``) on a
    scripted console, with no restart."""
    ctx = _ctx(project, default_runtime="scripted")
    async with console_client(project, ctx) as (client, app):
        resp = await _patch(client, {"default_model": "claude-haiku"})
        assert resp.status_code == 200, resp.text
        run_id = (await client.post("/api/runs", json=DESIGN_LAUNCH)).json()["run_id"]
        first = await wait_run_done(client, app, run_id)
        batch = (await client.get("/api/awaiting-input")).json()["batch"]
        answer = {"batch_id": batch["id"], "answers": {"1": "REST", "2": "DEFER"}}
        follow = (await client.post("/api/awaiting-input", json=answer)).json()["run_id"]
        second = await wait_run_done(client, app, follow)
    assert first["model"] == "claude-haiku" and first["runtime"] == "scripted"
    assert second["model"] == "claude-haiku"
    record = yaml.safe_load((project / ".open-maestro" / "runs" / f"{run_id}.yaml").read_text())
    assert record["model"] == "claude-haiku"


async def test_a_console_without_turn_support_is_503(project: Path) -> None:
    import httpx

    from open_maestro.ui.app import create_app

    app = create_app(project, token="t", port=8790, static_dir=project / "_none")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8790") as c:
        await c.post("/api/auth", json={"token": "t"})
        got = await c.get(URL)
        patched = await c.patch(URL, json={"default_model": None}, headers={"If-Match": "x"})
    assert got.status_code == 503 and patched.status_code == 503


async def test_a_picker_spawned_console_reads_the_saved_default(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """MAE-290 AC2: a console started without ``--model`` (the Projects
    picker) builds its context from ``console.yaml``; ``--model`` still wins."""
    from open_maestro.agents.definition import AgentDefinition
    from open_maestro.agents.registry import AgentRegistry
    from open_maestro.cli import _build_parser
    from open_maestro.ui.bootstrap import build_console_context
    from open_maestro.ui.console_settings import save_default
    from open_maestro.ui.safe_write import UNCONDITIONAL

    monkeypatch.setenv("HOME", str(project / "home"))
    save_default(project, "claude-haiku", expected_etag=UNCONDITIONAL)
    registry = AgentRegistry({"a": AgentDefinition(id="a", name="A", role="r")})
    argv = ["--ui", "--skip-sync", "--no-memory"]
    ctx = await build_console_context(_build_parser().parse_args(argv), project, registry=registry)
    assert (ctx.default_model, ctx.console_settings_source) == ("claude-haiku", "file")
    assert ctx.default_runtime is None
    flagged = _build_parser().parse_args([*argv, "--model", "claude-sonnet"])
    ctx = await build_console_context(flagged, project, registry=registry)
    assert (ctx.default_model, ctx.console_settings_source) == ("claude-sonnet", "cli")
