"""Shared fixtures for the Slice B console tests (test_ui_runs, _sse, _awaiting,
_interactions, _prompts). Not collected by pytest (no ``test_`` prefix).

The project is the test's working directory (``conftest`` chdirs to
``tmp_path``), because the scripted runtime writes files and the awaiting-input
marker relative to the current directory, as a real ``maestro --ui`` does.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import socket
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import httpx
import yaml
from test_interactive_golden import AGENTS

from open_maestro.agents.loader import AgentLoader
from open_maestro.events.bus import EventBus
from open_maestro.session.store import SessionStore
from open_maestro.turns.models import TurnSettings
from open_maestro.ui.app import close_console, create_app
from open_maestro.ui.bootstrap import ConsoleContext
from open_maestro.ui.init import initialize_project

TOKEN = "slice-b-token"
PORT = 8799
BASE = f"http://127.0.0.1:{PORT}"
SECRET = "sk-" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4"

#: A project playbook override: design-001 lives on design-blueprint with one
#: input, design-002 is gated on it (``after``).
PLAYBOOK = {
    "playbook_id": "slice-b-fixture",
    "version": "1.0.0",
    "milestone_prompts": {
        "design-blueprint": [
            {
                "id": "design-001",
                "title": "Draft data and API contract",
                "order": 1,
                "agent_hint": "analyst",
                "tags": ["specify"],
                "artifact_target": "docs/contract.md",
                "inputs": [
                    {"name": "focus", "question": "Which area should the contract cover?"},
                    {"name": "style", "question": "API style?", "default": "REST"},
                ],
                "prompt": "Draft the contract for {epic_name}, focusing on {focus} ({style}).",
            },
            {
                "id": "design-002",
                "title": "Review the contract",
                "order": 2,
                "after": "design-001",
                "read_only": True,
                "prompt": "Review the contract.",
            },
        ]
    },
}


#: ``POST /api/runs`` body for design-001. ``focus`` is answered: a blank input
#: becomes "discover it from the repo", which would ask ``repo.clarify``.
DESIGN_LAUNCH: dict[str, Any] = {
    "prompt_id": "design-001",
    "input_answers": {"focus": "claims"},
    "chain": False,
}


def design_turn(
    *, questions: int = 2, delay_ms: int = 0, critic_gate: bool = False
) -> dict[str, Any]:
    """Why/What: the scripted ``design-001`` turn: a tool call whose input holds a
    secret, a result, text, a file, and an awaiting-input batch; with
    ``critic_gate`` also a ``chain.critic_gate`` event (``CRITIC_GATE``).
    Test: used by the run, SSE and awaiting tests."""
    return {
        "id": "design-001",
        "events": [
            {
                "delay_ms": delay_ms,
                "type": "tool.call",
                "payload": {
                    "tool_name": "Bash",
                    "tool_input": {"command": f"OPENAI_API_KEY={SECRET} make contract"},
                },
            },
            {
                "type": "tool.result",
                "payload": {"tool_name": "Bash", "allowed": True, "result": f"token={SECRET}"},
            },
            {"type": "runtime.text", "payload": {"delta": "Drafting the contract."}},
            *([{"type": "chain.critic_gate", "payload": CRITIC_GATE}] if critic_gate else []),
        ],
        "write_files": [{"path": "docs/contract.md", "content": "# Contract\n"}],
        "awaiting_input": {
            "source": "design-001 kickoff",
            "questions": [
                {
                    "id": f"OQ-{n}",
                    "question": f"Question {n}?",
                    "recommendation": f"Recommend {n}.",
                    "blocks": "contract sign-off",
                }
                for n in range(1, questions + 1)
            ],
        },
        "result": {
            "text": "Contract drafted; 2 questions for the lead.",
            "tokens_in": 1200,
            "tokens_out": 340,
            "cost": 0.0116,
            "metadata": {"critic_verdict": "WARN"},
        },
    }


#: A ``chain.critic_gate`` payload (e2 B1.2, DN-e2-5) for ``design_turn(critic_gate=True)``.
CRITIC_GATE: dict[str, Any] = {
    "verdict": "WARN",
    "critic": "artifact-critic",
    "scope": "turn",
    "mode": "advisory",
    "step_agent": "engineer",
    "files": ["docs/contract.md"],
    "findings": [
        {"loc": "docs/contract.md:1", "text": "heading only, no contract body"},
        {"text": "no error model"},
    ],
}

RULINGS_TURN: dict[str, Any] = {
    "id": "rulings",
    "events": [{"type": "runtime.text", "payload": {"delta": "Recording the rulings."}}],
    "result": {"text": "Rulings recorded.", "tokens_in": 300, "tokens_out": 80, "cost": 0.002},
}

ASK_TURN: dict[str, Any] = {
    "id": "ask",
    "events": [
        {"type": "tool.call", "payload": {"tool_name": "Read", "tool_input": {"file_path": "x"}}}
    ],
    "result": {"text": "Answered.", "cost": 0.001},
}


def slow_turn(turn_id: str, seconds: float = 30) -> dict[str, Any]:
    """Why/What: a turn that stays running (for 409 and cancel tests).
    Test: with OPEN_MAESTRO_SCRIPT_FAST unset it sleeps ``seconds``."""
    return {
        "id": turn_id,
        "events": [{"delay_ms": int(seconds * 1000), "type": "runtime.text", "payload": {}}],
        "result": {"text": "slow done"},
    }


def write_script(root: Path, turns: list[dict[str, Any]]) -> Path:
    """Why/What: writes a scripted-runtime script outside the project dir.
    Test: load_script(write_script(...)) validates."""
    path = root.parent / f"{root.name}-script.yaml"
    path.write_text(yaml.safe_dump({"turns": turns}, sort_keys=False), encoding="utf-8")
    return path


def init_project(root: Path) -> None:
    """Why/What: an initialised project with the fixture playbook and agents.
    Test: MilestoneStore(root).exists() after."""
    initialize_project(root)
    state = root / ".open-maestro"
    (state / "playbook.yaml").write_text(yaml.safe_dump(PLAYBOOK, sort_keys=False))
    agents = root.parent / f"{root.name}-agents"
    agents.mkdir(exist_ok=True)
    for name, text in AGENTS.items():
        (agents / f"{name}.md").write_text(text, encoding="utf-8")


def console_context(root: Path, **settings: Any) -> ConsoleContext:
    """Why/What: a ConsoleContext like ``--ui --runtime scripted --no-memory
    --no-llm-route``, with the fixture agents. Test: registry lists analyst."""
    registry = AgentLoader.load_tiered_dirs(
        root.parent / f"{root.name}-agents", None, root.parent / "no-bundled"
    )
    return ConsoleContext(
        project_root=root,
        settings=TurnSettings(no_llm_route=True, no_memory=True, **settings),
        registry=registry,
        session_store=SessionStore(base_dirs=[root / ".open-maestro" / "sessions"]),
        bus=EventBus(),
        default_runtime="scripted",
    )


@contextlib.asynccontextmanager
async def console_client(
    root: Path, ctx: ConsoleContext | None = None, *, port: int = PORT
) -> AsyncIterator[tuple[httpx.AsyncClient, Any]]:
    """Why/What: an authenticated in-process client and its app; the console
    (run manager, feed) is closed on exit so the singleton bus stays clean.
    Test: GET /api/project -> 200 inside the block."""
    app = create_app(root, token=TOKEN, port=port, console=ctx or console_context(root))
    transport = httpx.ASGITransport(app=app)
    try:
        async with httpx.AsyncClient(
            transport=transport, base_url=f"http://127.0.0.1:{port}"
        ) as client:
            resp = await client.post("/api/auth", json={"token": TOKEN})
            assert resp.status_code == 204
            yield client, app
    finally:
        await close_console(app)


async def wait_for(predicate: Callable[[], Any], timeout: float = 10.0) -> Any:
    """Why: runs finish on their own task; poll instead of sleeping blindly.
    What: awaits until ``predicate()`` is truthy (returns it) or raises TimeoutError.
    Test: wait_for(lambda: True) returns True at once."""
    deadline = asyncio.get_running_loop().time() + timeout
    while True:
        value = predicate()
        if value:
            return value
        if asyncio.get_running_loop().time() > deadline:
            raise TimeoutError("condition not met")
        await asyncio.sleep(0.02)


async def wait_run_done(client: httpx.AsyncClient, app: Any, run_id: str) -> dict[str, Any]:
    """Why/What: waits until the manager is idle, then returns the run record.
    Test: a FAST scripted run is completed or awaiting_input after this."""
    await app.state.runs.wait_idle(timeout=15)
    resp = await client.get(f"/api/runs/{run_id}")
    assert resp.status_code == 200, resp.text
    return resp.json()


def free_port_socket() -> socket.socket:
    """Why/What: a bound loopback socket on a free port (real-socket SSE tests)."""
    from open_maestro.ui.launch import bind_loopback

    return bind_loopback("127.0.0.1", 0)


def parse_sse(raw: str) -> list[dict[str, str]]:
    """Why/What: SSE text -> [{id, event, data}] (comment lines skipped).
    Test: "id: 1\\nevent: x\\ndata: {}\\n\\n" -> [{"id": "1", "event": "x", "data": "{}"}]."""
    frames: list[dict[str, str]] = []
    for block in raw.replace("\r\n", "\n").split("\n\n"):
        frame: dict[str, str] = {}
        for line in block.split("\n"):
            if not line or line.startswith(":"):
                continue
            key, _, value = line.partition(":")
            frame[key] = value[1:] if value.startswith(" ") else value
        if frame:
            frames.append(frame)
    return frames


def frame_data(frame: dict[str, str]) -> dict[str, Any]:
    """What: the decoded ``data`` of a parsed SSE frame."""
    data: dict[str, Any] = json.loads(frame["data"])
    return data


def assert_holder_started_iso(body: dict[str, Any]) -> None:
    """Why/What: a 409 ``run_in_progress`` body's ``holder.started`` is an
    ISO-8601 string (RunConflict renders it as a time; a bool once shadowed it).
    Test: used by the 409 tests of runs, follow-up and awaiting-input."""
    from datetime import datetime

    started = body["holder"]["started"]
    assert isinstance(started, str), started
    datetime.fromisoformat(started)
