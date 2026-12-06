"""Sync now (e3 S3, MAE-294, DN-e3.7): 202 and a background job with one
overall deadline, the in-process agents reload seen by the next run, the
refusals, and no credential in REST or SSE when a sync fails.

No network: sources are local bare repositories or a fake ``git`` on PATH.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import subprocess
import threading
from pathlib import Path
from typing import Any

import pytest
import yaml
from ui_console_support import (
    console_client,
    console_context,
    init_project,
    slow_turn,
    write_script,
)

from open_maestro.agents.definition import AgentDefinition
from open_maestro.agents.loader import AgentLoader
from open_maestro.agents.registry import AgentRegistry
from open_maestro.sources.config import SourceRegistry
from open_maestro.sources.sync import GitSource
from open_maestro.ui import source_sync
from open_maestro.ui.bootstrap import ConsoleContext
from open_maestro.ui.source_sync import (
    DEADLINE_ENV,
    MSG_OK_RELOADED,
    MSG_OK_UNCHANGED,
    MSG_SWAP_TIMEOUT,
    MSG_WAITING,
    SYNC_EVENT,
    SourceSyncer,
    SyncStatus,
    deadline_from_env,
)

NEWBIE = "---\nid: newbie\nname: Newbie\nrole: analyst\n---\n\nNew agent from the source.\n"
FAKE_GIT = """#!/bin/sh
# No network: fails like an unreachable https remote, echoing the URL it was given.
for a in "$@"; do case "$a" in *://*) url="$a" ;; esac; done
echo "fatal: unable to access '$url/': Failed to connect to 127.0.0.1 port 9" >&2
exit 128
"""
HANGING_GIT = "#!/bin/sh\nsleep 300 &\nsleep 300\n"
# A clone that leaves a half-made checkout and a grandchild, then hangs.
CLONE_HANGING_GIT = """#!/bin/sh
for last in "$@"; do :; done
mkdir -p "$last"
sleep 300 &
echo $! > "$GIT_PIDS"
sleep 300
"""
TOKEN, QUERY_TOKEN = "SECRET-TOKEN-XYZ", "QUERY-TOKEN-ABC"


def _run(*args: str, cwd: Path | None = None) -> None:
    subprocess.run(args, cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    root.mkdir()
    init_project(root)
    return root


@pytest.fixture
def bare_source(tmp_path: Path) -> Path:
    """Why: X-5 on a local source. What: a bare repo whose ``agents/`` holds
    ``newbie.md``, listed in the HOME ``sources.yaml`` as agents source ``team``."""
    work = tmp_path / "upstream"
    (work / "agents").mkdir(parents=True)
    (work / "agents" / "newbie.md").write_text(NEWBIE)
    _run("git", "init", "-q", str(work))
    _run("git", "symbolic-ref", "HEAD", "refs/heads/main", cwd=work)
    _run("git", "-c", "user.email=t@e", "-c", "user.name=T", "add", ".", cwd=work)
    _run("git", "-c", "user.email=t@e", "-c", "user.name=T", "commit", "-qm", "init", cwd=work)
    bare = tmp_path / "team.git"
    _run("git", "clone", "-q", "--bare", str(work), str(bare))
    _write_sources([{"name": "team", "kind": "agents", "url": str(bare), "subdir": "agents"}])
    return bare


def _write_sources(sources: list[dict[str, Any]]) -> None:
    path = Path.home() / ".open-maestro" / "sources.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump({"sources": sources}), encoding="utf-8")


def _reloading_ctx(project: Path) -> ConsoleContext:
    """A scripted console whose ``reload_agents`` rebuilds from the fixture
    agents plus the HOME agent sources, as ``load_agent_registry`` does."""
    ctx = console_context(project)
    agents_dir = project.parent / f"{project.name}-agents"

    def reload() -> AgentRegistry:
        sources = SourceRegistry.load().list("agents")
        return AgentLoader.load_tiered_dirs(
            agents_dir, None, project / "no-bundled", agent_sources=sources
        )

    ctx.reload_agents = reload
    return ctx


def _fake_git(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, script: str) -> None:
    bin_dir = tmp_path / "fakebin"
    bin_dir.mkdir(exist_ok=True)
    (bin_dir / "git").write_text(script)
    (bin_dir / "git").chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")


def _syncer(app: Any, **kw: Any) -> SourceSyncer:
    syncer = SourceSyncer(app.state.console, app.state.runs, **kw)
    app.state.source_sync = syncer
    return syncer


def _captured(app: Any) -> list[dict[str, Any]]:
    seen: list[dict[str, Any]] = []
    app.state.console.bus.on(SYNC_EVENT, lambda _e, payload: seen.append(payload))
    return seen


async def test_sync_now_reloads_agents_and_the_next_run_uses_the_new_one(
    project: Path, bare_source: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """MAE-294 AC1 / X-5: 202, ``ok``, ``last_sync`` written, the new agent is
    listed without a restart and a run started afterwards runs on it."""
    script = write_script(project, [{"id": "ask", "result": {"text": "Answered."}}])
    monkeypatch.setenv("OPEN_MAESTRO_SCRIPT", str(script))
    monkeypatch.setenv("OPEN_MAESTRO_SCRIPT_FAST", "1")
    ask = {"text": "Who are you?", "agent_id": "newbie", "runtime": "scripted", "chain": False}
    async with console_client(project, _reloading_ctx(project)) as (client, app):
        seen = _captured(app)
        before = await client.post("/api/runs", json=ask)
        assert before.status_code == 422 and before.json()["error"] == "unknown_agent"

        resp = await client.post("/api/admin/sources/agents/team/sync")
        assert resp.status_code == 202, resp.text
        accepted = resp.json()
        assert accepted["state"] == "running" and accepted["name"] == "team"
        await app.state.source_sync.wait()

        source = (await client.get("/api/admin/sources")).json()["sources"][0]
        assert source["sync"]["state"] == "ok" and source["sync"]["agents_reloaded"] is True
        assert source["sync"]["job_id"] == accepted["job_id"]
        assert source["last_sync"] is not None and source["checked_out"] is True
        listed = (await client.get("/api/agents")).json()["agents"]
        assert "newbie" in {a["id"] for a in listed}
        origin = {
            a["id"]: a["origin"] for a in (await client.get("/api/admin/agents")).json()["agents"]
        }
        assert origin["newbie"] == "source:team"

        run_id = (await client.post("/api/runs", json=ask)).json()["run_id"]
        await app.state.runs.wait_idle(timeout=15)
        record = (await client.get(f"/api/runs/{run_id}")).json()
    assert record["agent"] == "newbie"
    assert [p["state"] for p in seen] == ["running", "ok"]
    assert seen[-1]["agents_reloaded"] is True and seen[-1]["job_id"] == accepted["job_id"]
    saved = SourceRegistry.load().get("team", "agents")
    assert saved is not None and saved.last_sync is not None and saved.last_remote_head


async def test_an_injected_registry_makes_the_reload_a_noop(
    project: Path, bare_source: Path
) -> None:
    """MAE-294 AC1: a no-op reload when the registry was injected (tests, embeds)."""
    ctx = console_context(project)
    ctx.reload_agents = lambda: ctx.registry
    async with console_client(project, ctx) as (client, app):
        registry = app.state.console.registry
        assert (await client.post("/api/admin/sources/agents/team/sync")).status_code == 202
        await app.state.source_sync.wait()
        status = (await client.get("/api/admin/sources")).json()["sources"][0]["sync"]
    assert (status["state"], status["agents_reloaded"]) == ("ok", False)
    assert status["message"] == MSG_OK_UNCHANGED
    assert ctx.registry is registry


async def test_refusals(project: Path, bare_source: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """MAE-294 AC2: 404 unknown_source, 409 run_in_progress, 409 sync_in_progress."""
    script = write_script(project, [slow_turn("ask")])
    monkeypatch.setenv("OPEN_MAESTRO_SCRIPT", str(script))
    monkeypatch.delenv("OPEN_MAESTRO_SCRIPT_FAST", raising=False)
    async with console_client(project, _reloading_ctx(project)) as (client, app):
        unknown = await client.post("/api/admin/sources/skills/team/sync")
        assert (unknown.status_code, unknown.json()["error"]) == (404, "unknown_source")

        run = await client.post("/api/runs", json={"text": "x", "runtime": "scripted"})
        assert run.status_code == 202
        busy = await client.post("/api/admin/sources/agents/team/sync")
        assert (busy.status_code, busy.json()["error"]) == (409, "run_in_progress")
        assert busy.json()["run_id"] == run.json()["run_id"]
        await client.post(f"/api/runs/{run.json()['run_id']}/cancel")
        await app.state.runs.wait_idle(timeout=15)

        _fake_git(project.parent, monkeypatch, HANGING_GIT)
        _syncer(app, deadline=1.0, grace=0.2)
        assert (await client.post("/api/admin/sources/agents/team/sync")).status_code == 202
        again = await client.post("/api/admin/sources/agents/team/sync")
        assert (again.status_code, again.json()["error"]) == (409, "sync_in_progress")
        await app.state.source_sync.wait()


async def test_demo_refuses_with_disabled_in_demo(project: Path, bare_source: Path) -> None:
    ctx = console_context(project)
    ctx.demo = True
    async with console_client(project, ctx) as (client, _app):
        resp = await client.post("/api/admin/sources/agents/team/sync")
    assert (resp.status_code, resp.json()["error"]) == (409, "disabled_in_demo")


async def test_timeout_leaves_the_registry_unchanged(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """MAE-294 AC3: the deadline ends the job as ``timeout`` with the message
    shown, no half-clone, and the agents untouched."""
    _write_sources([{"name": "slow", "kind": "agents", "url": "https://h/x.git", "ref": "main"}])
    _fake_git(project.parent, monkeypatch, HANGING_GIT)
    ctx = _reloading_ctx(project)
    async with console_client(project, ctx) as (client, app):
        registry = ctx.registry
        seen = _captured(app)
        _syncer(app, deadline=1.0, grace=0.2)
        loop = asyncio.get_running_loop()
        started = loop.time()
        assert (await client.post("/api/admin/sources/agents/slow/sync")).status_code == 202
        await app.state.source_sync.wait()
        elapsed = loop.time() - started
        status = (await client.get("/api/admin/sources")).json()["sources"][0]["sync"]
    assert elapsed < 1.0 + 0.2 + 3.0
    assert status["state"] == "timeout" and "1 s deadline" in status["message"]
    assert ctx.registry is registry and seen[-1]["agents_reloaded"] is False
    assert not (Path.home() / ".open-maestro" / "sources" / "agents-slow").exists()
    assert SourceRegistry.load().get("slow", "agents").last_sync is None  # type: ignore[union-attr]


@pytest.mark.parametrize("checked_out", [False, True], ids=["first-clone", "existing-checkout"])
@pytest.mark.parametrize(
    "url",
    [
        f"https://user:{TOKEN}@127.0.0.1:9/repo.git?token={QUERY_TOKEN}",
        f"https://{TOKEN}@127.0.0.1:9/repo.git?private_token={QUERY_TOKEN}",
    ],
    ids=["user-token-query", "token-private-token"],
)
async def test_a_failing_sync_never_shows_the_credentials(
    project: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    url: str,
    checked_out: bool,
) -> None:
    """MAE-294 AC4, critique #3/#6: neither the userinfo token nor the query
    token reaches REST, SSE or the log, on a first clone or an existing checkout."""
    caplog.set_level(logging.DEBUG)
    _write_sources([{"name": "priv", "kind": "agents", "url": url, "ref": "main"}])
    if checked_out:
        (Path.home() / ".open-maestro" / "sources" / "agents-priv" / ".git").mkdir(parents=True)
    _fake_git(project.parent, monkeypatch, FAKE_GIT)
    async with console_client(project, _reloading_ctx(project)) as (client, app):
        assert (await client.post("/api/admin/sources/agents/priv/sync")).status_code == 202
        await app.state.source_sync.wait()
        rest = (await client.get("/api/admin/sources")).text
        frames = app.state.feed.replay(0)
    status = json.loads(rest)["sources"][0]["sync"]
    assert status["state"] == "failed"
    assert "https://127.0.0.1:9/repo.git" in status["message"]
    assert str(Path.home()) not in status["message"]
    sse = json.dumps([f for f in frames if f.get("event") == SYNC_EVENT])
    assert '"failed"' in sse
    assert "Sync of agents source 'priv' failed" in caplog.text
    for secret in (TOKEN, QUERY_TOKEN):
        assert secret not in rest and secret not in sse and secret not in caplog.text


async def test_cancelling_the_job_kills_the_running_git(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Critique #7: a job cancelled through ``SourceSyncer`` (console shutdown)
    while git hangs reads ``cancelled``; the process group and the half-clone
    are gone within the grace."""
    pids = project.parent / "git.pids"
    monkeypatch.setenv("GIT_PIDS", str(pids))
    _write_sources([{"name": "hang", "kind": "agents", "url": "https://h/x.git", "ref": "main"}])
    _fake_git(project.parent, monkeypatch, CLONE_HANGING_GIT)
    checkout = Path.home() / ".open-maestro" / "sources" / "agents-hang"

    class IdleRuns:
        active_run_id = None

    syncer = SourceSyncer(console_context(project), IdleRuns(), deadline=30.0, grace=0.3)  # type: ignore[arg-type]
    status = syncer.start("agents", "hang")
    for _ in range(100):
        if pids.exists() and pids.read_text().strip() and checkout.exists():
            break
        await asyncio.sleep(0.05)
    grandchild = int(pids.read_text())
    assert syncer._task is not None
    syncer._task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await syncer._task
    assert status.state == "cancelled"
    for _ in range(26):  # grace (0.3 s) + 1 s, in 0.05 s steps
        if not _alive(grandchild) and not checkout.exists():
            break
        await asyncio.sleep(0.05)
    assert not _alive(grandchild) and not checkout.exists()


async def test_a_cli_change_during_the_sync_is_kept(
    project: Path, bare_source: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Critique #4: a source added on the CLI while the job runs survives the
    job's save, and the job still records its own ``last_sync``."""
    real_sync = source_sync.sync_source

    def with_cli_add(*args: Any, **kwargs: Any) -> Any:
        registry = SourceRegistry.load()
        registry.add(GitSource(name="other", kind="skills", url="https://h/other.git"))
        registry.save()
        return real_sync(*args, **kwargs)

    monkeypatch.setattr(source_sync, "sync_source", with_cli_add)
    async with console_client(project, _reloading_ctx(project)) as (client, app):
        assert (await client.post("/api/admin/sources/agents/team/sync")).status_code == 202
        await app.state.source_sync.wait()
    saved = SourceRegistry.load()
    assert saved.get("other", "skills") is not None
    assert saved.get("team", "agents").last_sync is not None  # type: ignore[union-attr]


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


async def test_an_unreachable_remote_on_an_existing_checkout_is_failed(
    project: Path, bare_source: Path
) -> None:
    """Critique #2 (HIGH): with a checkout present, a failed remote check is a
    failed Sync now: ``last_sync`` and ``stale`` stay as they were."""
    async with console_client(project, _reloading_ctx(project)) as (client, app):
        assert (await client.post("/api/admin/sources/agents/team/sync")).status_code == 202
        await app.state.source_sync.wait()
        before = (await client.get("/api/admin/sources")).json()["sources"][0]
        assert before["sync"]["state"] == "ok" and before["checked_out"] is True
        registry = SourceRegistry.load()
        registry.get("team", "agents").url = "https://127.0.0.1:9/repo.git"  # type: ignore[union-attr]
        registry.save()
        assert (await client.post("/api/admin/sources/agents/team/sync")).status_code == 202
        await app.state.source_sync.wait()
        after = (await client.get("/api/admin/sources")).json()["sources"][0]
    assert after["sync"]["state"] == "failed", after["sync"]
    assert after["sync"]["message"].startswith("Sync failed: ")
    assert (after["last_sync"], after["stale"]) == (before["last_sync"], before["stale"])
    assert after["last_remote_head"] == before["last_remote_head"]


async def test_the_swap_waits_for_the_real_run(
    project: Path, bare_source: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Critique #5 with the real ``RunManager``: a run launched while git works
    keeps the old registry; the job reads the waiting message, and the swap
    happens only once the run has ended."""
    script = write_script(project, [slow_turn("ask", seconds=1.5)])
    monkeypatch.setenv("OPEN_MAESTRO_SCRIPT", str(script))
    monkeypatch.delenv("OPEN_MAESTRO_SCRIPT_FAST", raising=False)
    gate = threading.Event()
    real_sync = source_sync.sync_source

    def gated(*args: Any, **kwargs: Any) -> Any:
        gate.wait(10)
        return real_sync(*args, **kwargs)

    monkeypatch.setattr(source_sync, "sync_source", gated)
    ctx = _reloading_ctx(project)
    async with console_client(project, ctx) as (client, app):
        old, seen = ctx.registry, _captured(app)
        assert (await client.post("/api/admin/sources/agents/team/sync")).status_code == 202
        run = await client.post("/api/runs", json={"text": "x", "runtime": "scripted"})
        assert run.status_code == 202
        gate.set()
        for _ in range(100):
            status = app.state.source_sync.status("agents", "team")
            if status.message == MSG_WAITING:
                break
            await asyncio.sleep(0.05)
        assert (status.state, status.message) == ("running", MSG_WAITING)
        assert app.state.runs.active_run_id == run.json()["run_id"] and ctx.registry is old
        await app.state.source_sync.wait()
        assert app.state.runs.active_run_id is None
        record = (await client.get(f"/api/runs/{run.json()['run_id']}")).json()
    assert record["status"] == "completed"
    assert ctx.registry is not old and status.state == "ok" and status.agents_reloaded
    assert [p["message"] for p in seen] == ["Syncing.", MSG_WAITING, MSG_OK_RELOADED]


async def test_a_queued_follow_up_keeps_the_swap_waiting(project: Path) -> None:
    """Why: ``_drive`` launches a queued follow-up as its source run ends; the
    swap must not fall between the two. What: the first idle wake-up finds a
    new active run, so the registry is assigned only after the second."""
    wakes: list[str | None] = ["r2", None]
    ended = asyncio.Event()

    class Runs:
        active_run_id: str | None = "r1"

        async def wait_idle(self, timeout: float | None = None) -> None:
            await ended.wait()
            self.active_run_id = wakes.pop(0)

    ctx = console_context(project)
    old = ctx.registry
    fresh = AgentRegistry({"n": AgentDefinition(id="n", name="N", role="r")})
    runs = Runs()
    status = SyncStatus("running")
    swap = asyncio.create_task(SourceSyncer(ctx, runs)._swap(fresh, status, "agents", "t"))  # type: ignore[arg-type]
    await asyncio.sleep(0.05)
    assert ctx.registry is old and status.message == MSG_WAITING
    ended.set()
    await swap
    assert wakes == [] and ctx.registry is fresh and status.state == "ok"


async def test_the_swap_wait_is_bounded(project: Path) -> None:
    """Critique #5: a run that never ends does not hold the job forever; it
    ends ``timeout`` and the registry is not replaced."""

    class BusyRuns:
        active_run_id = "r1"

        async def wait_idle(self, timeout: float | None = None) -> None:
            await asyncio.wait_for(asyncio.Event().wait(), timeout)

    ctx = console_context(project)
    old = ctx.registry
    fresh = AgentRegistry({"n": AgentDefinition(id="n", name="N", role="r")})
    syncer = SourceSyncer(ctx, BusyRuns(), swap_timeout=0.2)  # type: ignore[arg-type]
    status = SyncStatus("running")
    await asyncio.wait_for(syncer._swap(fresh, status, "agents", "t"), 3)
    assert (status.state, status.agents_reloaded) == ("timeout", False)
    assert status.message == MSG_SWAP_TIMEOUT.format(timeout=0.2) and ctx.registry is old


async def test_a_shutdown_while_waiting_to_swap_reads_cancelled(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Why: a console stopped mid-job must not leave the source reading
    ``running`` or swap the agents. What: cancelling the job while it waits
    for a run to end sets the cancel flag and records ``cancelled``."""

    class BusyRuns:
        active_run_id = "r1"

        async def wait_idle(self, timeout: float | None = None) -> None:
            await asyncio.Event().wait()  # the run never ends

    ctx = console_context(project)
    old = ctx.registry
    fresh = AgentRegistry({"n": AgentDefinition(id="n", name="N", role="r")})
    syncer = SourceSyncer(ctx, BusyRuns())  # type: ignore[arg-type]
    monkeypatch.setattr(syncer, "_work", lambda *_args: fresh)
    status = syncer.start("agents", "team")
    await asyncio.sleep(0.05)
    assert syncer.busy and status.state == "running"
    assert syncer._task is not None
    syncer._task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await syncer._task
    assert (status.state, status.finished_at is not None) == ("cancelled", True)
    assert ctx.registry is old


@pytest.mark.parametrize(("raw", "expected"), [(None, 60.0), ("5", 5.0), ("x", 60.0), ("-1", 60.0)])
def test_deadline_from_env(
    monkeypatch: pytest.MonkeyPatch, raw: str | None, expected: float
) -> None:
    if raw is None:
        monkeypatch.delenv(DEADLINE_ENV, raising=False)
    else:
        monkeypatch.setenv(DEADLINE_ENV, raw)
    assert deadline_from_env() == expected
