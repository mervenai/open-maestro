"""Memory notes over the console API (e2 B3.2, MAE-135/AC3; DN-e2-8).

A fake ``bm`` (a Python script in ``tmp_path`` put first on ``PATH``) stands in
for Basic Memory: it answers ``project list``, keeps written notes in a JSON
file and searches them, so a note remembered through the console is found by
the console's search (AC3). Absent memory (no ``bm``, ``none``, ``--no-memory``,
demo, kuzu) is ``available: false`` and 503, never 500.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("sse_starlette")

import httpx  # noqa: E402
from ui_console_support import SECRET, console_client, console_context, init_project  # noqa: E402

from open_maestro.memory import BasicMemoryClient, KuzuMemoryClient  # noqa: E402
from open_maestro.ui import contract  # noqa: E402
from open_maestro.ui.app import create_app  # noqa: E402
from open_maestro.ui.routes import memory as route  # noqa: E402

FAKE_BM = r'''#!{python}
"""Fake bm: project list, tool write / find --meta (notes.json), tool search."""
import json, os, re, sys, time
from pathlib import Path

state = Path(os.environ["FAKE_BM_DIR"])
notes_file = state / "notes.json"
with (state / "calls.log").open("a") as log:
    log.write(json.dumps(sys.argv[1:]) + "\n")
time.sleep(float(os.environ.get("FAKE_BM_SLEEP", "0")))
args = sys.argv[1:]
notes = json.loads(notes_file.read_text()) if notes_file.exists() else []

def opt(name):
    return args[args.index(name) + 1]

if args[:2] == ["project", "list"]:
    root = os.environ["FAKE_BM_ROOT"]
    print(json.dumps({{"projects": [{{"name": "proj", "local_path": root}}]}}))
elif args[:2] == ["tool", "write"]:
    title = opt("--title")
    if any(n["title"] == title for n in notes):
        print("ALREADY_EXISTS: note already exists", file=sys.stderr)
        sys.exit(1)
    meta = json.loads(opt("--metadata"))
    note = {{"title": title, "permalink": "proj/memory/" + title,
            "file_path": "memory/" + title + ".md", "content": opt("--content"),
            "type": opt("--note-type"), "memory_hash": meta["memory_hash"]}}
    notes.append(note)
    notes_file.write_text(json.dumps(notes))
    print(json.dumps({{k: note[k] for k in ("title", "permalink", "file_path")}}))
elif args[:1] == ["find"]:
    want = opt("--meta").split("=", 1)[1]
    print(json.dumps({{"results": [n for n in notes if n["memory_hash"] == want]}}))
elif args[:2] == ["tool", "search"]:
    # Parse like click: options take a value, ``--`` ends options, any other
    # dash-led token is "No such option" (exit 2), else it is the query.
    rest, query, takes_value = args[2:], None, ("--project", "--page-size")
    while rest:
        tok = rest.pop(0)
        if tok == "--":
            query = rest.pop(0)
            break
        if tok in takes_value:
            rest.pop(0)
        elif tok == "--json":
            pass
        elif tok.startswith("-"):
            print("Error: No such option: " + tok, file=sys.stderr)
            sys.exit(2)
        else:
            query = tok
    query = query.lower()
    hits = [{{"title": n["title"], "permalink": n["permalink"], "matched_chunk": n["content"]}}
            for n in notes if query in n["content"].lower()]
    print(json.dumps({{"results": hits[: int(opt("--page-size"))]}}))
else:
    print("{{}}")
'''


@pytest.fixture
def fake_bm(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Why/What: a working fake ``bm`` first on PATH; returns its state dir. Test: fixture."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    script = bin_dir / "bm"
    script.write_text(FAKE_BM.format(python=sys.executable))
    script.chmod(0o755)
    state = tmp_path / "bm-state"
    state.mkdir()
    root = tmp_path / "proj"
    root.mkdir()
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")
    monkeypatch.setenv("FAKE_BM_DIR", str(state))
    monkeypatch.setenv("FAKE_BM_ROOT", str(root))
    monkeypatch.delenv("MAESTRO_MEMORY_BACKEND", raising=False)
    return state


def _calls(state: Path) -> list[list[str]]:
    log = state / "calls.log"
    return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


@asynccontextmanager
async def _console(
    tmp_path: Path, memory: Any = None, *, demo: bool = False
) -> AsyncIterator[httpx.AsyncClient]:
    root = tmp_path / "proj"
    root.mkdir(exist_ok=True)
    init_project(root)
    ctx = console_context(root)
    ctx.memory = memory
    ctx.demo = demo
    async with console_client(root, ctx) as (client, _app):
        yield client


async def _bm_console(tmp_path: Path) -> Any:
    client = BasicMemoryClient(str(tmp_path / "proj"))
    assert await client.ensure_initialized()
    return client


async def test_search_maps_fake_bm_hits_and_remember_round_trip(
    tmp_path: Path, fake_bm: Path
) -> None:
    """MAE-135/AC3: a note saved from the console is returned by its search."""
    memory = await _bm_console(tmp_path)
    async with _console(tmp_path, memory) as client:
        status = (await client.get("/api/memory/status")).json()
        contract.MemoryStatus.model_validate(status)
        assert status == {
            "available": True,
            "backend": "basic-memory",
            "project": "proj",
            "reason": None,
        }
        saved = await client.post(
            "/api/memory/notes",
            json={"content": "Decision: claims intake uses Postgres", "note_type": "decision"},
        )
        assert saved.status_code == 201, saved.text
        contract.MemoryNote.model_validate(saved.json())
        assert saved.json() == {
            "title": "decision-claims-intake-uses-postgres",
            "permalink": "proj/memory/decision-claims-intake-uses-postgres",
            "path": "memory/decision-claims-intake-uses-postgres.md",
            "duplicate": False,
        }
        found = await client.get("/api/memory/search", params={"q": "postgres", "limit": 5})
        assert found.status_code == 200
        contract.MemorySearchResults.model_validate(found.json())
        assert found.json() == {
            "results": [
                {
                    "title": "decision-claims-intake-uses-postgres",
                    "permalink": "proj/memory/decision-claims-intake-uses-postgres",
                    "snippet": "Decision: claims intake uses Postgres",
                }
            ]
        }
    write = next(c for c in _calls(fake_bm) if c[:2] == ["tool", "write"])
    assert write[write.index("--directory") + 1] == "memory"
    assert write[write.index("--note-type") + 1] == "decision"
    assert json.loads(write[write.index("--metadata") + 1])["source"] == "console"
    search = next(c for c in _calls(fake_bm) if c[:2] == ["tool", "search"])
    assert search[search.index("--page-size") + 1] == "5"


async def test_remember_identical_content_is_200_duplicate(tmp_path: Path, fake_bm: Path) -> None:
    memory = await _bm_console(tmp_path)
    async with _console(tmp_path, memory) as client:
        body = {"content": "Use the scripted runtime in CI"}
        first = await client.post("/api/memory/notes", json=body)
        again = await client.post("/api/memory/notes", json=body)
    assert first.status_code == 201
    assert again.status_code == 200
    assert again.json() == {**first.json(), "duplicate": True}


async def test_secret_and_empty_notes_are_422_and_never_reach_bm(
    tmp_path: Path, fake_bm: Path
) -> None:
    memory = await _bm_console(tmp_path)
    async with _console(tmp_path, memory) as client:
        secret = await client.post("/api/memory/notes", json={"content": f"key is {SECRET}"})
        empty = await client.post("/api/memory/notes", json={"content": "  \n "})
        bad_type = await client.post("/api/memory/notes", json={"content": "x", "note_type": "z"})
    assert secret.status_code == 422 and secret.json()["error"] == "secret_detected"
    assert SECRET not in secret.text
    assert empty.status_code == 422 and empty.json()["error"] == "empty_note"
    assert bad_type.status_code == 422 and bad_type.json()["error"] == "invalid_request"
    assert not any(c[:2] == ["tool", "write"] for c in _calls(fake_bm))


async def test_search_query_bounds_are_422(tmp_path: Path, fake_bm: Path) -> None:
    memory = await _bm_console(tmp_path)
    async with _console(tmp_path, memory) as client:
        for params in (
            {"q": ""},
            {"q": "x" * 201},
            {"q": "x", "limit": 26},
            {"q": "x", "limit": 0},
        ):
            resp = await client.get("/api/memory/search", params=params)
            assert resp.status_code == 422, params
            assert resp.json()["error"] == "invalid_request"


async def test_slow_bm_is_504_memory_timeout(
    tmp_path: Path, fake_bm: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    memory = await _bm_console(tmp_path)
    monkeypatch.setattr(route, "SEARCH_TIMEOUT", 0.3)
    monkeypatch.setattr(route, "WRITE_TIMEOUT", 0.3)
    monkeypatch.setenv("FAKE_BM_SLEEP", "3")
    async with _console(tmp_path, memory) as client:
        search = await client.get("/api/memory/search", params={"q": "x"})
        note = await client.post("/api/memory/notes", json={"content": "slow"})
    assert search.status_code == 504 and search.json()["error"] == "memory_timeout"
    assert note.status_code == 504 and note.json()["error"] == "memory_timeout"


async def test_failing_bm_is_503_not_500(
    tmp_path: Path, fake_bm: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    memory = await _bm_console(tmp_path)

    async def broken(*_a: Any, **_k: Any) -> Any:
        raise RuntimeError("bm failed: database is locked")

    monkeypatch.setattr(memory, "_run", broken)
    async with _console(tmp_path, memory) as client:
        search = await client.get("/api/memory/search", params={"q": "x"})
        note = await client.post("/api/memory/notes", json={"content": "x"})
    for resp in (search, note):
        assert resp.status_code == 503 and resp.json()["error"] == "memory_unavailable"


async def _assert_unavailable(client: httpx.AsyncClient, reason_part: str, backend: Any) -> None:
    status = (await client.get("/api/memory/status")).json()
    contract.MemoryStatus.model_validate(status)
    assert status["available"] is False and status["backend"] == backend
    assert reason_part in status["reason"]
    search = await client.get("/api/memory/search", params={"q": "x"})
    note = await client.post("/api/memory/notes", json={"content": "x"})
    for resp in (search, note):
        assert resp.status_code == 503, resp.text
        assert resp.json()["error"] == "memory_unavailable"
        contract.ApiError.model_validate(resp.json())


async def test_bm_absent_is_unavailable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path / "empty-bin"))
    monkeypatch.delenv("MAESTRO_MEMORY_BACKEND", raising=False)
    async with _console(tmp_path, None) as client:
        await _assert_unavailable(client, "not installed", None)


async def test_backend_none_no_memory_demo_and_kuzu_are_unavailable(
    tmp_path: Path, fake_bm: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with _console(tmp_path, None) as client:  # bm installed, --no-memory
        await _assert_unavailable(client, "--no-memory", None)
    monkeypatch.setenv("MAESTRO_MEMORY_BACKEND", "none")
    async with _console(tmp_path, None) as client:
        await _assert_unavailable(client, "MAESTRO_MEMORY_BACKEND=none", None)
    monkeypatch.delenv("MAESTRO_MEMORY_BACKEND")
    memory = await _bm_console(tmp_path)
    async with _console(tmp_path, memory, demo=True) as client:
        await _assert_unavailable(client, "Demo mode", None)
    kuzu = KuzuMemoryClient.__new__(KuzuMemoryClient)
    async with _console(tmp_path, kuzu) as client:
        await _assert_unavailable(client, "kuzu", "kuzu")
    assert not any(c[:2] in (["tool", "write"], ["tool", "search"]) for c in _calls(fake_bm))


async def test_no_console_is_unavailable(tmp_path: Path) -> None:
    app = create_app(tmp_path, token="t", port=8768, static_dir=tmp_path / "static")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8768") as c:
        assert (await c.post("/api/auth", json={"token": "t"})).status_code == 204
        await _assert_unavailable(c, "without turn support", None)


async def test_odd_bm_output_is_503_and_errors_are_redacted(
    tmp_path: Path, fake_bm: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review of B3: a ``bm`` that answers JSON of the wrong shape must not 500,
    and ``bm``'s own error text is redacted before it reaches the response."""
    memory = BasicMemoryClient(str(tmp_path / "proj"))  # project not resolved yet

    async def wrong_shape(args: list[str], timeout: float) -> str:
        return "[]" if args[1:3] == ["project", "list"] else "null"

    monkeypatch.setattr(memory, "_run", wrong_shape)
    async with _console(tmp_path, memory) as client:
        search = await client.get("/api/memory/search", params={"q": "x"})
        note = await client.post("/api/memory/notes", json={"content": "x"})
    # Before the fix both were 500 (AttributeError on a list): now the project
    # reads as unregistered, search finds nothing and the note registers it.
    assert search.status_code == 200 and search.json() == {"results": []}
    assert note.status_code == 201 and note.json()["path"] == "memory/x.md"

    async def leaky(*_a: Any, **_k: Any) -> str:
        raise RuntimeError(f"bm failed: config has api_key={SECRET}")

    monkeypatch.setattr(memory, "_run", leaky)
    async with _console(tmp_path, memory) as client:
        failed = await client.get("/api/memory/search", params={"q": "x"})
    assert failed.status_code == 503
    assert SECRET not in failed.text and "[REDACTED]" in failed.text


async def test_whitespace_query_is_422(tmp_path: Path, fake_bm: Path) -> None:
    memory = await _bm_console(tmp_path)
    async with _console(tmp_path, memory) as client:
        resp = await client.get("/api/memory/search", params={"q": "   "})
    assert resp.status_code == 422 and resp.json()["error"] == "invalid_request"
    assert not any(c[:2] == ["tool", "search"] for c in _calls(fake_bm))


async def test_dash_led_query_is_200_not_memory_down(tmp_path: Path, fake_bm: Path) -> None:
    """B3 review: ``q=-1`` reached ``bm`` as an option ("No such option") and the
    console answered 503 memory_unavailable. The query now goes last, after ``--``."""
    memory = await _bm_console(tmp_path)
    async with _console(tmp_path, memory) as client:
        saved = await client.post("/api/memory/notes", json={"content": "retry budget is -1"})
        assert saved.status_code == 201, saved.text
        resp = await client.get("/api/memory/search", params={"q": "-1"})
    assert resp.status_code == 200, resp.text
    assert [r["title"] for r in resp.json()["results"]] == ["retry-budget-is-1"]
    search = next(c for c in _calls(fake_bm) if c[:2] == ["tool", "search"])
    assert search[-2:] == ["--", "-1"]


HANGING_BM = """#!/bin/sh
# Answers ``project list``; any other call records its pid, then becomes
# ``sleep 30`` (same pid), so a test can check that pid was killed and reaped.
if [ "$1 $2" = "project list" ]; then
  printf '{"projects": [{"name": "proj", "local_path": "%s"}]}' "$FAKE_BM_ROOT"
  exit 0
fi
echo $$ >> "$FAKE_BM_DIR/pids"
exec sleep 30
"""


@pytest.fixture
def hanging_bm(fake_bm: Path, tmp_path: Path) -> Path:
    """Why/What: replaces the fake ``bm`` with one that hangs; returns the state dir."""
    script = tmp_path / "bin" / "bm"
    script.write_text(HANGING_BM)
    script.chmod(0o755)
    return fake_bm


def _assert_reaped(state: Path) -> None:
    pids = [int(p) for p in (state / "pids").read_text().split()]
    assert pids
    for pid in pids:  # a killed-but-unreaped zombie would still answer signal 0
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)


async def test_timed_out_bm_is_killed_and_reaped(
    tmp_path: Path, hanging_bm: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """B3 review: after a 504 the hung ``bm`` is gone (killed and waited on)."""
    memory = await _bm_console(tmp_path)
    monkeypatch.setattr(route, "SEARCH_TIMEOUT", 0.5)
    monkeypatch.setattr(route, "WRITE_TIMEOUT", 0.5)
    started = time.monotonic()
    async with _console(tmp_path, memory) as client:
        search = await client.get("/api/memory/search", params={"q": "x"})
        note = await client.post("/api/memory/notes", json={"content": "hangs"})
    assert search.status_code == 504 and note.status_code == 504
    assert time.monotonic() - started < 10  # killed, not waited out (sleep 30)
    _assert_reaped(hanging_bm)


async def test_cancelled_run_kills_and_reaps_bm(tmp_path: Path, hanging_bm: Path) -> None:
    """B3 review: a cancelled request (client gone) must not leave ``bm`` running."""
    memory = await _bm_console(tmp_path)
    task = asyncio.create_task(memory._run(["bm", "tool", "search", "--", "x"], timeout=60))
    pids = hanging_bm / "pids"
    for _ in range(200):
        if pids.exists() and pids.read_text().strip():
            break
        await asyncio.sleep(0.02)
    started = time.monotonic()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert time.monotonic() - started < 10  # killed, not waited out (sleep 30)
    _assert_reaped(hanging_bm)


# Secret-shaped strings are assembled at run time so the repo holds no literal
# that a secret scanner would flag.
_B64 = "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6"
REFUSED_NOTES = [
    ("aws key " + "AKIA" + "IOSFODNN7EXAMPLE", "an AWS access key"),
    ("key is " + SECRET, "an API key (sk-…)"),
    ("anthropic " + "sk-" + "ant-api03-" + _B64, "an API key (sk-…)"),
    ("push with " + "ghp_" + _B64, "a GitHub token"),
    ("oauth " + "gho_" + _B64, "a GitHub token"),
    ("app " + "ghs_" + _B64, "a GitHub token"),
    ("fine-grained " + "github_pat_" + _B64, "a GitHub token"),
    ("slack " + "xox" + "b-1234567890-abcdefghij", "a Slack token"),
    ("bearer " + "eyJ" + "hbGciOiJIUzI1NiJ9." + "eyJ" + "zdWIiOiIxIn0.sig", "a JSON Web Token"),
    ("-----BEGIN " + "RSA PRIVATE KEY-----\nMIIE...", "a private key (PEM block)"),
    ("-----BEGIN " + "OPENSSH PRIVATE KEY-----", "a private key (PEM block)"),
    ("OPENAI_API_KEY=" + _B64, "a credential"),
    ("client_secret: '" + _B64 + "'", "a credential"),
    ("password = " + _B64, "a credential"),
    ("Token: " + _B64, "a credential"),
]
ACCEPTED_NOTES = [
    "password: must be 12 chars",
    "token: refreshed hourly",
    "api_key = from env",
    "Rotate the secret: every 90 days",
    "AWS keys start with AKIA; ours live in the vault",
    "GitHub tokens look like ghp_ followed by 36 characters",
    "Use the sk- prefix check in the linter",
    "-----BEGIN PUBLIC KEY----- blocks are fine to share",
]


async def test_secret_gate_refuses_secret_shapes(tmp_path: Path, fake_bm: Path) -> None:
    """B3 review (PM decision): high-confidence secret shapes only; the 422
    names the matched class, never echoes the secret, and nothing reaches bm."""
    memory = await _bm_console(tmp_path)
    async with _console(tmp_path, memory) as client:
        for content, label in REFUSED_NOTES:
            resp = await client.post("/api/memory/notes", json={"content": content})
            assert resp.status_code == 422, content
            body = resp.json()
            assert body["error"] == "secret_detected", content
            assert f"looks like {label}" in body["detail"], (content, body)
            assert content.split()[-1] not in resp.text
    assert route.secret_shape("aws " + "AKIA" + "IOSFODNN7EXAMPLE") == "an AWS access key"
    assert not any(c[:2] == ["tool", "write"] for c in _calls(fake_bm))


async def test_secret_gate_accepts_prose_about_secrets(tmp_path: Path, fake_bm: Path) -> None:
    """B3 review: notes that merely talk about passwords, tokens and keys are stored."""
    memory = await _bm_console(tmp_path)
    async with _console(tmp_path, memory) as client:
        for content in ACCEPTED_NOTES:
            resp = await client.post("/api/memory/notes", json={"content": content})
            assert resp.status_code == 201, (content, resp.text)
    assert all(route.secret_shape(c) is None for c in ACCEPTED_NOTES)
