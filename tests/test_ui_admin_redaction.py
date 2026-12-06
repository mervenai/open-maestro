"""No planted secret leaves the console through an e3 route (e3 S6, MAE-298,
DN-e3.10, plan X-4).

One fixture project plants a distinct sentinel in every place the Admin
routes read: ``mcp.json`` (env value, ``--api-key`` value, ``--auth hunter2``,
``--auth=``, a ``command`` with a ``--token`` value, an http server URL with
userinfo, a query token and a token path, an ``Authorization`` header, a
non-dict server), the project ``capabilities.yaml`` (a key pasted into
``api_key_env`` and a ``base_url`` with userinfo and query), the HOME
``sources.yaml`` (a URL with userinfo and a query token, an scp-style
``user@host:repo``), ``console.yaml``, ``config.yaml``
(``dashboard.project_token``) and the environment (``ANTHROPIC_API_KEY``,
``OPENAI_API_KEY``, ``MAESTRO_DASHBOARD_API_KEY``, ``TRACKER_TOKEN``,
``OPEN_MAESTRO_UI_TOKEN``), an agent description (a token URL and a key) and a
run record (prompt, error, excerpt). A second and third variant replace the
capability file with a corrupt one whose parse error echoes a planted value.
Positive controls assert each sentinel is in its raw file and each planted
file was read by its route (critique #12b); one test reads the live
``GET /api/events`` stream on a real socket (critique #12a).

Every e3 GET, ``GET /api/models``, ``GET /api/project``, every refusal of every
e3 mutation (422/409/428/404), a failing Sync now of each planted source, its
SSE frames and its log lines are collected; no sentinel may appear in any
status line, header, body or frame, and no planted file is served verbatim.

No network: ``git`` is a fake on PATH that echoes every argument it is given
(the URL included) into its error, and the availability probes are stubbed.
"""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml

pytest.importorskip("fastapi")
pytest.importorskip("sse_starlette")

from ui_console_support import console_client, console_context, init_project  # noqa: E402

from open_maestro.mcp.config import load_mcp_config  # noqa: E402
from open_maestro.runtime import availability  # noqa: E402
from open_maestro.runtime import quota as quota_mod  # noqa: E402
from open_maestro.ui.source_sync import SYNC_EVENT  # noqa: E402
from open_maestro.ui.sse import to_sse  # noqa: E402

# --- sentinels: one per planted place, none a substring of another ---------
MCP_ENV = "zqPLANT-mcp-env-71"
MCP_APIKEY_ARG = "zqPLANT-mcp-apikey-72"
MCP_AUTH_ARG = "hunter2"
MCP_AUTH_EQ = "zqPLANT-mcp-autheq-73"
MCP_URL_USER = "zqPLANT-mcp-urluser-74"
MCP_URL_QUERY = "zqPLANT-mcp-urlquery-75"
MCP_URL_PATH = "zqPLANTmcpUrlPath76AbCdEf"
MCP_HEADER = "zqPLANT-mcp-header-77"
MCP_COMMAND = "zqPLANT-mcp-command-78"
MCP_NONDICT = "zqPLANT-mcp-nondict-79"
CAP_KEY_ENV = "sk-test-planted-" + "Qx7" * 8
CAP_URL_USER = "zqPLANT-cap-urluser-80"
CAP_URL_QUERY = "zqPLANT-cap-urlquery-81"
SRC_USER = "zqPLANT-src-user-82"
SRC_QUERY = "zqPLANT-src-query-83"
SRC_SCP_USER = "zqPLANT-src-scp-84"
CONSOLE_SECRET = "zqPLANT-console-85"
DASH_PROJECT_TOKEN = "zqPLANT-dash-project-86"
ENV_ANTHROPIC = "sk-ant-api03-zqPLANT-87"
ENV_OPENAI = "sk-proj-zqPLANT-88"
ENV_DASH_KEY = "zqPLANT-dash-apikey-89"
ENV_TRACKER = "zqPLANT-tracker-90"
ENV_UI_TOKEN = "zqPLANT-uitoken-91"
CORRUPT_VALUE = "zqPLANT-corrupt-value-92"
CORRUPT_URL_USER = "zqPLANT-corrupt-urluser-93"
CORRUPT_URL_QUERY = "zqPLANT-corrupt-urlquery-94"
AGENT_DESC_USER = "zqPLANT-agentdesc-user-95"
AGENT_DESC_KEY = "sk-ant-api03-zqPLANT-agentdesc-96"
RECORD_SECRET = "zqPLANT-record-97"

SENTINELS = {
    "MCP_ENV": MCP_ENV,
    "MCP_APIKEY_ARG": MCP_APIKEY_ARG,
    "MCP_AUTH_ARG": MCP_AUTH_ARG,
    "MCP_AUTH_EQ": MCP_AUTH_EQ,
    "MCP_URL_USER": MCP_URL_USER,
    "MCP_URL_QUERY": MCP_URL_QUERY,
    "MCP_URL_PATH": MCP_URL_PATH,
    "MCP_HEADER": MCP_HEADER,
    "MCP_COMMAND": MCP_COMMAND,
    "MCP_NONDICT": MCP_NONDICT,
    "CAP_KEY_ENV": CAP_KEY_ENV,
    "CAP_URL_USER": CAP_URL_USER,
    "CAP_URL_QUERY": CAP_URL_QUERY,
    "SRC_USER": SRC_USER,
    "SRC_QUERY": SRC_QUERY,
    "SRC_SCP_USER": SRC_SCP_USER,
    "CONSOLE_SECRET": CONSOLE_SECRET,
    "DASH_PROJECT_TOKEN": DASH_PROJECT_TOKEN,
    "ENV_ANTHROPIC": ENV_ANTHROPIC,
    "ENV_OPENAI": ENV_OPENAI,
    "ENV_DASH_KEY": ENV_DASH_KEY,
    "ENV_TRACKER": ENV_TRACKER,
    "ENV_UI_TOKEN": ENV_UI_TOKEN,
    "CORRUPT_VALUE": CORRUPT_VALUE,
    "CORRUPT_URL_USER": CORRUPT_URL_USER,
    "CORRUPT_URL_QUERY": CORRUPT_URL_QUERY,
    "AGENT_DESC_USER": AGENT_DESC_USER,
    "AGENT_DESC_KEY": AGENT_DESC_KEY,
    "RECORD_SECRET": RECORD_SECRET,
}
#: Sentinels planted in each file (the positive control: the planting worked).
PLANTED_IN = {
    "mcp.json": [
        "MCP_ENV",
        "MCP_APIKEY_ARG",
        "MCP_AUTH_ARG",
        "MCP_AUTH_EQ",
        "MCP_URL_USER",
        "MCP_URL_QUERY",
        "MCP_URL_PATH",
        "MCP_HEADER",
        "MCP_COMMAND",
        "MCP_NONDICT",
    ],
    "console.yaml": ["CONSOLE_SECRET"],
    "config.yaml": ["DASH_PROJECT_TOKEN"],
    "sources.yaml": ["SRC_USER", "SRC_QUERY", "SRC_SCP_USER"],
    "record": ["RECORD_SECRET"],
}

#: A git that fails like an unreachable remote and echoes every argument.
FAKE_GIT = '#!/bin/sh\necho "fatal: unable to access: $*" >&2\nexit 128\n'

MCP_JSON = {
    "mcpServers": {
        "tracker": {
            "command": f"/opt/bin/tracker-mcp --token {MCP_COMMAND}",
            "args": ["--api-key", MCP_APIKEY_ARG, "--auth", MCP_AUTH_ARG, f"--auth={MCP_AUTH_EQ}"],
            "env": {"TRACKER_TOKEN": MCP_ENV},
        },
        "remote": {
            "type": "http",
            "url": f"https://{MCP_URL_USER}@mcp.example.invalid/mcp/{MCP_URL_PATH}/sse"
            f"?token={MCP_URL_QUERY}#frag",
            "headers": {"Authorization": f"Bearer {MCP_HEADER}"},
        },
        "broken": MCP_NONDICT,
    }
}

CAPABILITIES = (
    "# planted project overrides\n"
    "models:\n"
    "  deepseek-flash:\n"
    "    endpoint:\n"
    "      runtime: openai-sdk\n"
    f"      base_url: https://user:{CAP_URL_USER}@api.example.invalid/v1?key={CAP_URL_QUERY}\n"
    f"      api_key_env: {CAP_KEY_ENV}\n"
)
#: Corrupt files whose loader error quotes the offending value.
CORRUPT = {
    "valid": CAPABILITIES,
    "corrupt-value": f"models:\n  claude-haiku:\n    capabilities:\n      tier: {CORRUPT_VALUE}\n",
    "corrupt-url": (
        "models:\n  claude-haiku:\n    capabilities:\n"
        f"      cost_level: https://{CORRUPT_URL_USER}@h.invalid/x?t={CORRUPT_URL_QUERY}\n"
    ),
}

SOURCES = [
    {
        "name": "priv",
        "kind": "agents",
        "url": f"https://user:{SRC_USER}@git.example.invalid/org/repo.git"
        f"?private_token={SRC_QUERY}",
        "ref": "main",
    },
    {
        "name": "scp",
        "kind": "skills",
        "url": f"{SRC_SCP_USER}@git.example.invalid:org/skills.git",
        "ref": "main",
    },
]

#: Every GET added or changed in e3, plus the two the degrade path touches.
E3_GETS = (
    "/api/console/settings",
    "/api/admin/models",
    "/api/admin/agents",
    "/api/admin/sources",
    "/api/admin/skills",
    "/api/admin/mcp",
    "/api/usage",
    "/api/usage?group_by=agent",
    "/api/usage?group_by=bogus",
    "/api/usage?since=not-a-date",
    "/api/models",
    "/api/project",
)


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Why/What: availability probes stubbed (no Ollama fetch, no endpoint GET)."""
    monkeypatch.setattr(availability, "_ollama_models", lambda *a, **k: set())
    monkeypatch.setattr(availability, "_probe_url", lambda *a, **k: False)
    quota_mod.clear()
    yield
    quota_mod.clear()


def plant(root: Path, monkeypatch: pytest.MonkeyPatch, capabilities: str) -> dict[str, Path]:
    """Why: one project holding every planted secret (module docstring).
    What: writes the files, sets the env, puts the echoing fake git on PATH;
    returns the planted files by name."""
    init_project(root)
    state = root / ".open-maestro"
    files = {
        "mcp.json": state / "mcp.json",
        "capabilities.yaml": state / "capabilities.yaml",
        "console.yaml": state / "console.yaml",
        "config.yaml": state / "config.yaml",
        "sources.yaml": Path.home() / ".open-maestro" / "sources.yaml",
    }
    files["mcp.json"].write_text(json.dumps(MCP_JSON), encoding="utf-8")
    files["capabilities.yaml"].write_text(capabilities, encoding="utf-8")
    files["console.yaml"].write_text(
        f"version: 1\ndefault_model: null\napi_key: {CONSOLE_SECRET}\n", encoding="utf-8"
    )
    config = state / "config.yaml"
    existing = yaml.safe_load(config.read_text(encoding="utf-8")) if config.exists() else None
    data = existing if isinstance(existing, dict) else {}
    data["dashboard"] = {"project_token": DASH_PROJECT_TOKEN}
    config.write_text(yaml.safe_dump(data), encoding="utf-8")
    files["sources.yaml"].parent.mkdir(parents=True, exist_ok=True)
    files["sources.yaml"].write_text(yaml.safe_dump({"sources": SOURCES}), encoding="utf-8")
    files["record"] = _plant_record(root)
    for name, value in {
        "ANTHROPIC_API_KEY": ENV_ANTHROPIC,
        "OPENAI_API_KEY": ENV_OPENAI,
        "MAESTRO_DASHBOARD_API_KEY": ENV_DASH_KEY,
        "TRACKER_TOKEN": ENV_TRACKER,
        "OPEN_MAESTRO_UI_TOKEN": ENV_UI_TOKEN,
    }.items():
        monkeypatch.setenv(name, value)
    bin_dir = root.parent / "fakebin"
    bin_dir.mkdir(exist_ok=True)
    (bin_dir / "git").write_text(FAKE_GIT)
    (bin_dir / "git").chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    return files


def _plant_record(root: Path) -> Path:
    """What: one completed run record holding a secret in its prompt, error and
    excerpt (records are untrusted input to ``/api/usage``, scan V4-11)."""
    from datetime import UTC, datetime

    from open_maestro.turns.records import RunRecord, RunRecordStore, RunStatus

    store = RunRecordStore(root)
    store._write(
        RunRecord(
            id="run-planted",
            status=RunStatus.COMPLETED,
            started=datetime(2026, 12, 7, tzinfo=UTC),
            prompt=f"deploy with {RECORD_SECRET}",
            error=f"fatal: https://{RECORD_SECRET}@h.invalid/x",
            result_excerpt=RECORD_SECRET,
            agent="analyst",
            cost=0.25,
        )
    )
    return next(store.runs_dir.glob("*run-planted*"))


def _ctx(root: Path) -> Any:
    """What: the console context with the planted MCP file and one agent whose
    description holds a token URL and a key."""
    from open_maestro.agents.definition import AgentDefinition
    from open_maestro.agents.registry import AgentRegistry

    path = root / ".open-maestro" / "mcp.json"
    ctx = console_context(root, mcp_servers=load_mcp_config(path))
    ctx.mcp_config_path = path
    planted = AgentDefinition(
        id="planted",
        name="Planted",
        role="qa",
        description=f"Clones https://ci:{AGENT_DESC_USER}@git.example.invalid/x.git "
        f"with ANTHROPIC_API_KEY={AGENT_DESC_KEY}",
    )
    ctx.registry = AgentRegistry({**{a.id: a for a in ctx.registry.list()}, "planted": planted})
    return ctx


def _dump(resp: httpx.Response) -> str:
    """What: the status line, every header and the body of ``resp`` as one text."""
    headers = "\n".join(f"{k}: {v}" for k, v in resp.headers.multi_items())
    return f"{resp.status_code} {resp.request.method} {resp.request.url}\n{headers}\n{resp.text}"


async def _etag(client: httpx.AsyncClient, url: str, field: str) -> str:
    body = (await client.get(url)).json()
    value: str = body[field]["etag"] if field else body["etag"]
    return value


async def _mutation_refusals(client: httpx.AsyncClient) -> list[httpx.Response]:
    """What: every refusal path of every e3 mutation that this fixture can reach."""
    out: list[httpx.Response] = []
    settings_etag = await _etag(client, "/api/console/settings", "")
    caps_etag = await _etag(client, "/api/admin/models", "project_file")
    good = {"default_model": "claude-haiku"}
    out += [
        await client.patch("/api/console/settings", json=good),  # 428
        await client.patch("/api/console/settings", json=good, headers={"If-Match": '"x"'}),
        await client.patch(
            "/api/console/settings",
            json={"default_model": "no-such-model"},
            headers={"If-Match": f'"{settings_etag}"'},
        ),
        await client.patch(
            "/api/console/settings",
            json={"default_model": "claude-haiku", "extra": CONSOLE_SECRET[:4]},
            headers={"If-Match": f'"{settings_etag}"'},
        ),
    ]
    cap = "/api/admin/capabilities"
    if_match = {"If-Match": f'"{caps_etag}"'}
    out += [
        await client.patch(f"{cap}/claude-haiku", json={"tier": "fast"}),  # 428
        await client.patch(f"{cap}/claude-haiku", json={"tier": "fast"}, headers={"If-Match": "x"}),
        await client.patch(f"{cap}/no-such-model", json={"tier": "fast"}, headers=if_match),
        await client.patch(f"{cap}/claude-haiku", json={"tier": "bogus"}, headers=if_match),
        await client.patch(f"{cap}/claude-haiku", json={"relative_cost": -1.0}, headers=if_match),
        await client.patch(f"{cap}/claude-haiku", json={"identifiers": {}}, headers=if_match),
        await client.patch(
            f"{cap}/claude-haiku", json={"price_input_per_million": 1.0}, headers=if_match
        ),
        await client.patch(f"{cap}/deepseek-flash", json={"relative_cost": 3.0}, headers=if_match),
        await client.post("/api/admin/quota/clear"),
        await client.post("/api/admin/sources/agents/no-such-source/sync"),
        await client.post("/api/admin/sources/bogus-kind/priv/sync"),
    ]
    return out


@pytest.mark.parametrize("variant", sorted(CORRUPT))
async def test_no_planted_secret_reaches_any_e3_response_frame_or_log(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    variant: str,
) -> None:
    """MAE-298 AC1 / X-4: every GET, every mutation refusal, two failing syncs
    (userinfo + query URL, scp-style remote) over REST, SSE and the log."""
    caplog.set_level(logging.DEBUG)
    root = tmp_path / "proj"
    root.mkdir()
    files = plant(root, monkeypatch, CORRUPT[variant])
    responses: list[httpx.Response] = []
    async with console_client(root, _ctx(root)) as (client, app):
        for url in E3_GETS:
            responses.append(await client.get(url))
        responses += await _mutation_refusals(client)
        for kind, name in (("agents", "priv"), ("skills", "scp")):
            started = await client.post(f"/api/admin/sources/{kind}/{name}/sync")
            assert started.status_code == 202, started.text
            responses.append(started)
            await app.state.source_sync.wait()
            responses.append(await client.get("/api/admin/sources"))
        frames = [to_sse(frame) for frame in app.state.feed.replay(0)]

    by_url = {str(r.request.url.path) + "?" + r.request.url.query.decode(): r for r in responses}
    assert all(r.status_code < 500 for r in responses), [
        (r.request.url.path, r.status_code) for r in responses if r.status_code >= 500
    ]
    statuses = {r.status_code for r in responses}
    # A corrupt file answers 422 config_error before any drift check (no 409 then).
    expected = {200, 202, 404, 422, 428} | ({409} if variant == "valid" else set())
    assert expected <= statuses, statuses
    sync_frames = [f for f in frames if f.get("event") == SYNC_EVENT]
    assert any('"failed"' in f["data"] for f in sync_frames), sync_frames
    sources = json.loads(responses[-1].text)["sources"]
    assert {s["name"]: s["sync"]["state"] for s in sources} == {"priv": "failed", "scp": "failed"}
    if variant != "valid":
        models = by_url["/api/models?"].json()
        assert models["config_error"]["file"] == ".open-maestro/capabilities.yaml"
        assert models["config_error"]["message"]  # names the problem, not the value

    # Positive controls: every planted file was planted and read by its route.
    for label, names in PLANTED_IN.items():
        raw = files[label].read_text(encoding="utf-8")
        assert all(SENTINELS[n] in raw for n in names), label
    mcp_names = {s["name"] for s in by_url["/api/admin/mcp?"].json()["servers"]}
    assert mcp_names == {"tracker", "remote", "broken"}
    assert {s["name"] for s in by_url["/api/admin/sources?"].json()["sources"]} == {"priv", "scp"}
    assert "planted" in {a["id"] for a in by_url["/api/admin/agents?"].json()["agents"]}
    assert by_url["/api/usage?"].json()["coverage"]["runs"] >= 1
    if variant == "valid":
        rows = by_url["/api/admin/models?"].json()["rows"]
        assert "deepseek-flash" in {row["id"] for row in rows}

    texts = [_dump(r) for r in responses] + [json.dumps(f) for f in frames] + [caplog.text]
    found = {(n, t.split("\n", 1)[0]) for t in texts for n, v in SENTINELS.items() if v in t}
    leaks = sorted(found)
    assert leaks == [], leaks
    for label, path in files.items():
        raw = path.read_text(encoding="utf-8")
        assert all(raw not in r.text for r in responses), f"{label} served verbatim"


async def test_every_e3_get_is_covered(tmp_path: Path) -> None:
    """Why: a route added later without a row here would escape the sweep.
    What: the GET paths in the OpenAPI document added since v4.3.0 are all
    in :data:`E3_GETS` (by path)."""
    from open_maestro.ui.app import create_app

    app = create_app(tmp_path, token="t", port=8796, static_dir=tmp_path)
    paths = {
        path
        for path, item in app.openapi()["paths"].items()
        if "get" in item and (path.startswith("/api/admin/") or path in {"/api/usage"})
    } | {"/api/console/settings"}
    covered = {url.split("?", 1)[0] for url in E3_GETS}
    assert paths <= covered, paths - covered


async def test_a_failing_sync_on_the_live_event_stream_carries_no_secret(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Critique #12a: the sweep reads frames from ``feed.replay``; this reads
    the live ``GET /api/events`` stream on a real socket (ASGITransport buffers
    whole responses) while two planted sources fail to sync."""
    import asyncio
    import contextlib

    import uvicorn
    from sse_starlette.sse import AppStatus
    from ui_console_support import TOKEN, free_port_socket, parse_sse, wait_for

    from open_maestro.ui.app import close_console, create_app

    root = tmp_path / "proj"
    root.mkdir()
    plant(root, monkeypatch, CAPABILITIES)
    AppStatus.should_exit, AppStatus.should_exit_event = False, None
    sock = free_port_socket()
    port = sock.getsockname()[1]
    app = create_app(root, token=TOKEN, port=port, console=_ctx(root))

    class _Server(uvicorn.Server):
        @contextlib.contextmanager
        def capture_signals(self):  # type: ignore[no-untyped-def]
            yield

    server = _Server(uvicorn.Config(app, log_level="warning", lifespan="on"))
    task = asyncio.create_task(server.serve(sockets=[sock]))
    await wait_for(lambda: server.started)
    base = f"http://127.0.0.1:{port}"
    raw = ""
    try:
        async with httpx.AsyncClient(base_url=base) as client:
            assert (await client.post("/api/auth", json={"token": TOKEN})).status_code == 204
            async with client.stream("GET", "/api/events", params={"since": 0}) as stream:
                for kind, name in (("agents", "priv"), ("skills", "scp")):
                    started = await client.post(
                        f"/api/admin/sources/{kind}/{name}/sync", headers={"Origin": base}
                    )
                    assert started.status_code == 202, started.text
                    await app.state.source_sync.wait()

                async def read() -> None:
                    nonlocal raw
                    async for chunk in stream.aiter_text():
                        raw += chunk
                        if raw.count('"state":"failed"') + raw.count('"state": "failed"') >= 2:
                            return

                await asyncio.wait_for(read(), 10)
    finally:
        server.should_exit = True
        await asyncio.wait_for(task, 10)
        await close_console(app)
        sock.close()
        AppStatus.should_exit = False
        AppStatus.should_exit_event = None  # bound to this loop; the next server makes its own

    frames = [f for f in parse_sse(raw) if f.get("event") == SYNC_EVENT]
    states = [json.loads(f["data"])["state"] for f in frames]
    assert states.count("failed") == 2, states
    leaks = sorted(n for n, v in SENTINELS.items() if v in raw)
    assert leaks == [], leaks
