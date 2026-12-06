"""``GET``/``PATCH /api/console/settings`` (e3 S1, MAE-290, DN-e3.1, DN-e3.3).

Every refusal code, the file unchanged on each refusal, ``default_runtime``
never written, the demo/scripted skip of ``model_not_on_runtime``, and the new
default reaching the next run (launch and Inbox answer) without a restart.
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("sse_starlette")

import yaml  # noqa: E402
from test_api_contract_e2 import assert_matches  # noqa: E402
from ui_console_support import (  # noqa: E402
    ASK_TURN,
    RULINGS_TURN,
    console_client,
    console_context,
    design_turn,
    init_project,
    slow_turn,
    wait_for,
    wait_run_done,
    write_script,
)

from open_maestro.turns.lock import RunLock  # noqa: E402
from open_maestro.ui import (
    console_settings,  # noqa: E402
    contract,  # noqa: E402
)
from open_maestro.ui.bootstrap import ConsoleContext  # noqa: E402
from open_maestro.ui.console_settings import settings_path  # noqa: E402
from open_maestro.ui.routes import settings as settings_routes  # noqa: E402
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
    before = sorted(p.name for p in (project / ".open-maestro").iterdir())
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
        "file_default": None,
        "file_state": "missing",
        "stale": False,
    }
    assert resp.headers["etag"] == f'"{EMPTY_ETAG}"'
    # Critique #12: GET has no side effects (no console.yaml, no lock, no .gitignore).
    assert sorted(p.name for p in (project / ".open-maestro").iterdir()) == before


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
    ctx = _ctx(project, default_model="claude-sonnet", console_settings_source="file")
    async with console_client(project, ctx) as (client, _app):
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
    from console_session import sign_in

    from open_maestro.ui.app import create_app

    app = create_app(project, token="t", port=8790, static_dir=project / "_none")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8790") as c:
        await sign_in(c, "t")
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


def _hand_edit(root: Path, text: str) -> str:
    """What: writes ``console.yaml`` as a person would; returns its etag."""
    settings_path(root).write_text(text, encoding="utf-8")
    return etag_of(settings_path(root).read_bytes())


async def test_a_hand_edit_while_running_is_stale_and_needs_confirmation(project: Path) -> None:
    """Critique HIGH-2: GET used to pair the in-memory model with the live
    file's etag, so the next save silently overwrote a hand edit."""
    ctx = _ctx(project)
    async with console_client(project, ctx) as (client, _app):
        assert (await _patch(client, {"default_model": "claude-haiku"})).status_code == 200
        etag = _hand_edit(project, "# mine\nversion: 1\ndefault_model: claude-sonnet\n")
        got = (await client.get(URL)).json()
        assert_matches(contract.ConsoleSettings, got)
        assert (got["default_model"], got["file_default"], got["stale"]) == (
            "claude-haiku",
            "claude-sonnet",
            True,
        )
        assert got["etag"] == etag
        refused = await _patch(client, {"default_model": "claude-opus-5-5"}, etag)
        assert refused.status_code == 409 and refused.json()["error"] == "stale_file"
        assert b"# mine" in (_file(project) or b"")
        body = {"default_model": "claude-opus-5-5", "confirm_overwrite": True}
        confirmed = await _patch(client, body, etag)
    assert confirmed.status_code == 200, confirmed.text
    assert (confirmed.json()["stale"], confirmed.json()["file_default"]) == (
        False,
        "claude-opus-5-5",
    )
    assert ctx.default_model == "claude-opus-5-5"


async def test_an_ignored_hand_edit_is_not_stale(project: Path) -> None:
    """Critique HIGH-2: only validated values are compared, so a value start-up
    would ignore (an alias) does not leave the card stale forever."""
    _hand_edit(project, "default_model: fast\n")
    async with console_client(project, _ctx(project)) as (client, _app):
        got = (await client.get(URL)).json()
    assert (got["default_model"], got["file_default"], got["stale"]) == (None, None, False)


async def test_a_cli_pinned_console_is_never_stale(project: Path) -> None:
    _hand_edit(project, "default_model: claude-haiku\n")
    ctx = _ctx(project, default_model="claude-sonnet", console_settings_source="cli")
    async with console_client(project, ctx) as (client, _app):
        got = (await client.get(URL)).json()
    assert (got["source"], got["file_default"], got["stale"]) == ("cli", "claude-haiku", False)


async def test_a_corrupt_catalogue_is_422_config_error_not_500(
    project: Path, tmp_path_factory: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Critique HIGH-1: PATCH answered 500; GET still answers 200."""
    bad = tmp_path_factory.mktemp("catalogue") / "capabilities.yaml"
    bad.write_text("{{ secret-looking: content\n", encoding="utf-8")
    _hand_edit(project, "default_model: claude-haiku\n")
    ctx = _ctx(project, default_model="claude-haiku", console_settings_source="file")
    monkeypatch.setenv("OPEN_MAESTRO_CAPABILITIES", str(bad))
    async with console_client(project, ctx) as (client, _app):
        got = await client.get(URL)
        etag = got.json()["etag"]
        resp = await _patch(client, {"default_model": "claude-sonnet"}, etag)
    assert got.status_code == 200 and got.json()["stale"] is False
    assert resp.status_code == 422, resp.text
    body = resp.json()
    assert_matches(contract.ApiError, body)
    assert (body["error"], body["file"]) == ("config_error", str(bad))
    assert "secret-looking" not in resp.text
    assert ctx.default_model == "claude-haiku"


@pytest.mark.parametrize("text", ["default_model: [unclosed\n", "- a list\n"])
async def test_an_invalid_file_is_replaced_only_on_confirmation(project: Path, text: str) -> None:
    """Critique #4: it used to be replaced silently on the next save."""
    etag = _hand_edit(project, text)
    async with console_client(project, _ctx(project)) as (client, _app):
        got = (await client.get(URL)).json()
        refused = await _patch(client, {"default_model": "claude-haiku"}, etag)
        assert refused.status_code == 409 and refused.json()["error"] == "invalid_file"
        assert _file(project) == text.encode()
        body = {"default_model": "claude-haiku", "confirm_replace": True}
        confirmed = await _patch(client, body, etag)
    assert got["file_state"] == "invalid"
    assert confirmed.status_code == 200 and confirmed.json()["file_state"] == "ok"
    bak = settings_path(project).with_name("console.yaml.bak")
    assert bak.read_text(encoding="utf-8") == text  # the mitigation for lost content


async def test_clearing_with_no_file_creates_nothing(project: Path) -> None:
    """Critique #10: a no-op save left console.yaml and console.yaml.lock behind."""
    before = sorted(p.name for p in (project / ".open-maestro").iterdir())
    async with console_client(project, _ctx(project)) as (client, _app):
        resp = await _patch(client, {"default_model": None})
    assert resp.status_code == 200, resp.text
    assert (resp.json()["etag"], resp.json()["file_state"]) == (EMPTY_ETAG, "missing")
    assert sorted(p.name for p in (project / ".open-maestro").iterdir()) == before


async def test_reselecting_the_saved_default_writes_nothing(project: Path) -> None:
    ctx = _ctx(project)
    async with console_client(project, ctx) as (client, _app):
        first = (await _patch(client, {"default_model": "claude-haiku"})).json()
        mtime = settings_path(project).stat().st_mtime_ns
        again = await _patch(client, {"default_model": "claude-haiku"}, first["etag"])
    assert again.status_code == 200 and again.json()["etag"] == first["etag"]
    assert settings_path(project).stat().st_mtime_ns == mtime
    assert not list(settings_path(project).parent.glob("console.yaml.bak*"))


async def test_an_unreadable_path_is_a_typed_refusal(project: Path) -> None:
    """Critique #6: a directory was a 500 and a FIFO hung start-up and GET."""
    settings_path(project).mkdir()
    async with console_client(project) as (client, _app):
        got = await client.get(URL)
        patched = await _patch(client, {"default_model": "claude-haiku"})
    for resp in (got, patched):
        assert resp.status_code == 422 and resp.json()["error"] == "not_a_file"
    settings_path(project).rmdir()
    os.mkfifo(settings_path(project))
    async with console_client(project) as (client, _app):
        got = await asyncio.wait_for(client.get(URL), timeout=5)
    assert got.status_code == 422 and got.json()["error"] == "not_a_file"


async def test_a_launch_during_a_save_is_refused(
    project: Path, fast_script: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Critique #3: a run starting between the ``run_in_progress`` check and
    the assignment would read the old pin and later see the new one."""
    entered, release = threading.Event(), threading.Event()
    real_save = console_settings.save_default

    def held_save(*args: Any, **kwargs: Any) -> Any:
        entered.set()
        assert release.wait(10)
        return real_save(*args, **kwargs)

    monkeypatch.setattr(settings_routes, "save_default", held_save)
    ctx = _ctx(project, default_runtime="scripted")
    async with console_client(project, ctx) as (client, _app):
        saving = asyncio.create_task(_patch(client, {"default_model": "claude-haiku"}))
        assert await asyncio.to_thread(entered.wait, 10)
        launch = await client.post("/api/runs", json=DESIGN_LAUNCH)
        release.set()
        saved = await saving
        after = await client.post("/api/runs", json=DESIGN_LAUNCH)
    assert launch.status_code == 409 and launch.json()["error"] == "run_in_progress"
    assert saved.status_code == 200, saved.text
    assert after.status_code == 202


async def test_run_in_progress_from_this_consoles_active_run(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Critique #12: the in-process ``_active`` run (not only a foreign lock)."""
    monkeypatch.setenv("OPEN_MAESTRO_SCRIPT", str(write_script(project, [slow_turn("slow")])))
    monkeypatch.delenv("OPEN_MAESTRO_SCRIPT_FAST", raising=False)
    ctx = _ctx(project, default_runtime="scripted")
    async with console_client(project, ctx) as (client, app):
        run_id = (await client.post("/api/runs", json={"text": "hold the slot"})).json()["run_id"]
        await wait_for(lambda: app.state.runs.active_run_id == run_id)
        resp = await _patch(client, {"default_model": "claude-haiku"})
        await client.post(f"/api/runs/{run_id}/cancel")
    assert resp.status_code == 409 and resp.json()["holder"]["pid"] == os.getpid()
    assert _file(project) is None and ctx.default_model is None


async def test_patch_strips_the_id_and_fast_gets_no_suggestion(project: Path) -> None:
    """Critique #14 (strip, as start-up does) and #12 (``fast`` is ambiguous)."""
    async with console_client(project, _ctx(project)) as (client, _app):
        fast = await _patch(client, {"default_model": "fast"})
        padded = await _patch(client, {"default_model": " claude-haiku "})
    assert fast.status_code == 422 and fast.json()["error"] == "use_model_id"
    assert "model_id" not in fast.json()
    assert padded.status_code == 200 and padded.json()["default_model"] == "claude-haiku"


async def test_a_resumed_follow_up_keeps_its_source_runs_model(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Critique #9, current behaviour pinned (no semantic change): a Run detail
    follow-up that resumes the source session runs with the source record's
    model (one conversation, one model), not the saved default."""
    script = write_script(project, [design_turn(), RULINGS_TURN, ASK_TURN])
    monkeypatch.setenv("OPEN_MAESTRO_SCRIPT", str(script))
    monkeypatch.setenv("OPEN_MAESTRO_SCRIPT_FAST", "1")
    from open_maestro.awaiting_input import clear

    ctx = _ctx(project, default_runtime="scripted")
    async with console_client(project, ctx) as (client, app):
        source = (await client.post("/api/runs", json=DESIGN_LAUNCH)).json()["run_id"]
        first = await wait_run_done(client, app, source)
        clear(project)
        assert (await _patch(client, {"default_model": "claude-haiku"})).status_code == 200
        resp = await client.post(f"/api/runs/{source}/follow-up", json={"text": "Save it."})
        assert resp.status_code == 202 and resp.json()["seeded"] is False, resp.text
        follow = await wait_run_done(client, app, resp.json()["run_id"])
    assert follow["session_id"] == first["session_id"]
    assert first["model"] != "claude-haiku"  # the router chose
    assert follow["model"] == first["model"]  # record.model, not the new pin claude-haiku
