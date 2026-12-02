"""Todos over the console API (e2 B3.1, MAE-135/AC2; DN-e2-9).

GET/POST/PATCH/DELETE ``/api/todos`` on ``.open-maestro/todos.json``, item-level
``If-Match: "<updated_at>"`` (409 drift, 428 if_match_required), and the REPL's
``/todo`` writes kept between console calls.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("fastapi")

import httpx  # noqa: E402

from open_maestro.events.bus import EventBus  # noqa: E402
from open_maestro.todos.commands import handle_todo_command  # noqa: E402
from open_maestro.todos.models import TodoStatus  # noqa: E402
from open_maestro.todos.store import TodoStore  # noqa: E402
from open_maestro.ui import contract  # noqa: E402
from open_maestro.ui.app import create_app  # noqa: E402

TOKEN = "test-token-todos"
PORT = 8767
BASE = f"http://127.0.0.1:{PORT}"


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    root.mkdir()
    return root


@pytest.fixture
async def client(project: Path, tmp_path: Path) -> AsyncIterator[httpx.AsyncClient]:
    """Why/What: an authenticated in-process client for ``project``. Test: fixture."""
    app = create_app(project, token=TOKEN, port=PORT, static_dir=tmp_path / "static")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=BASE) as c:
        assert (await c.post("/api/auth", json={"token": TOKEN})).status_code == 204
        yield c


@pytest.fixture
def events() -> Iterator[list[tuple[str, dict[str, Any]]]]:
    seen: list[tuple[str, dict[str, Any]]] = []

    def handler(event_type: str, payload: dict[str, Any]) -> None:
        seen.append((event_type, payload))

    bus = EventBus()
    bus.on("*", handler)
    yield seen
    bus.off("*", handler)


def _file(project: Path) -> list[dict[str, Any]]:
    return json.loads((project / ".open-maestro" / "todos.json").read_text())  # type: ignore[no-any-return]


def _match(todo: dict[str, Any]) -> dict[str, str]:
    return {"If-Match": f'"{todo["updated_at"]}"'}


async def _create(client: httpx.AsyncClient, title: str, **extra: Any) -> dict[str, Any]:
    resp = await client.post("/api/todos", json={"title": title, **extra})
    assert resp.status_code == 201, resp.text
    contract.TodoResult.model_validate(resp.json())
    return resp.json()["todo"]  # type: ignore[no-any-return]


async def test_empty_project_lists_nothing_and_writes_nothing(
    client: httpx.AsyncClient, project: Path
) -> None:
    resp = await client.get("/api/todos")
    assert resp.status_code == 200 and resp.json() == {"todos": []}
    assert not (project / ".open-maestro").exists()


async def test_create_then_list(client: httpx.AsyncClient, project: Path) -> None:
    todo = await _create(client, "  Write the brief ", description="v0", tags=["docs", " "])
    assert (todo["title"], todo["description"], todo["tags"]) == ("Write the brief", "v0", ["docs"])
    listed = (await client.get("/api/todos")).json()
    contract.TodoList.model_validate(listed)
    assert [t["id"] for t in listed["todos"]] == [todo["id"]]
    assert _file(project)[0]["title"] == "Write the brief"


async def test_create_blank_title_is_422_invalid_todo(client: httpx.AsyncClient) -> None:
    resp = await client.post("/api/todos", json={"title": "   "})
    assert resp.status_code == 422 and resp.json()["error"] == "invalid_todo"
    assert (await client.post("/api/todos", json={})).json()["error"] == "invalid_request"


async def test_mark_done_updates_todos_json_and_emits(
    client: httpx.AsyncClient, project: Path, events: list[tuple[str, dict[str, Any]]]
) -> None:
    """MAE-135/AC2: given a todo, when it is marked done, then todos.json is updated."""
    todo = await _create(client, "Ship it")
    resp = await client.patch(
        f"/api/todos/{todo['id']}", json={"status": "done"}, headers=_match(todo)
    )
    assert resp.status_code == 200, resp.text
    done = resp.json()["todo"]
    assert done["status"] == "done" and resp.headers["etag"] == f'"{done["updated_at"]}"'
    assert _file(project)[0]["status"] == "done"
    assert ("todo.updated", {"id": todo["id"], "status": "done"}) in events
    # Done todos leave the default list but stay with all=true.
    assert (await client.get("/api/todos")).json()["todos"] == []
    assert len((await client.get("/api/todos?all=true")).json()["todos"]) == 1
    assert len((await client.get("/api/todos?status=done")).json()["todos"]) == 1


async def test_list_defaults_to_open_todos_and_filters_by_tag(
    client: httpx.AsyncClient, project: Path
) -> None:
    store = TodoStore(project)
    a = store.add("a", tags=["x"])
    store.add("b", tags=["y"])
    store.update(store.add("c").id, status=TodoStatus.CANCELLED)
    titles = [t["title"] for t in (await client.get("/api/todos")).json()["todos"]]
    assert titles == ["a", "b"]
    tagged = (await client.get("/api/todos?tag=x")).json()["todos"]
    assert [t["id"] for t in tagged] == [a.id]
    bad = await client.get("/api/todos?status=nope")
    assert bad.status_code == 422 and bad.json()["error"] == "invalid_status"


async def test_repl_add_between_two_console_calls_is_kept(
    client: httpx.AsyncClient, project: Path
) -> None:
    """DN-e2-9: a REPL ``/todo add`` between console requests is merged, not lost."""
    first = await _create(client, "from the console")
    out = handle_todo_command(project, ["add", "from", "the", "REPL"])
    assert out.startswith("Added todo ")
    resp = await client.patch(
        f"/api/todos/{first['id']}", json={"status": "in_progress"}, headers=_match(first)
    )
    assert resp.status_code == 200
    on_disk = {t["title"]: t["status"] for t in _file(project)}
    assert on_disk == {"from the console": "in_progress", "from the REPL": "pending"}


async def test_stale_if_match_is_409_drift_and_writes_nothing(
    client: httpx.AsyncClient, project: Path
) -> None:
    todo = await _create(client, "a")
    handle_todo_command(project, ["done", todo["id"]])  # the REPL changes it
    before = _file(project)
    resp = await client.patch(
        f"/api/todos/{todo['id']}", json={"title": "renamed"}, headers=_match(todo)
    )
    assert resp.status_code == 409
    body = resp.json()
    contract.ApiError.model_validate(body)
    assert body["error"] == "drift" and body["todo"]["status"] == "done"
    assert _file(project) == before
    deleted = await client.delete(f"/api/todos/{todo['id']}", headers=_match(todo))
    assert deleted.status_code == 409 and deleted.json()["error"] == "drift"


async def test_missing_if_match_is_428(client: httpx.AsyncClient) -> None:
    todo = await _create(client, "a")
    resp = await client.patch(f"/api/todos/{todo['id']}", json={"status": "done"})
    assert resp.status_code == 428 and resp.json()["error"] == "if_match_required"
    assert (await client.delete(f"/api/todos/{todo['id']}")).status_code == 428


async def test_invalid_status_is_422(client: httpx.AsyncClient, project: Path) -> None:
    todo = await _create(client, "a")
    resp = await client.patch(
        f"/api/todos/{todo['id']}", json={"status": "finished"}, headers=_match(todo)
    )
    assert resp.status_code == 422 and resp.json()["error"] == "invalid_status"
    assert _file(project)[0]["status"] == "pending"


async def test_unknown_todo_is_404(client: httpx.AsyncClient) -> None:
    headers = {"If-Match": '"x"'}
    resp = await client.patch("/api/todos/nope", json={"status": "done"}, headers=headers)
    assert resp.status_code == 404 and resp.json()["error"] == "unknown_todo"
    assert (await client.delete("/api/todos/nope", headers=headers)).status_code == 404


async def test_edit_title_description_tags(client: httpx.AsyncClient) -> None:
    todo = await _create(client, "a", tags=["old"])
    resp = await client.patch(
        f"/api/todos/{todo['id']}",
        json={"title": "b", "description": "why", "tags": ["new"]},
        headers={"If-Match": f'W/"{todo["updated_at"]}"'},  # a weak tag is accepted too
    )
    assert resp.status_code == 200
    assert {k: resp.json()["todo"][k] for k in ("title", "description", "tags")} == {
        "title": "b",
        "description": "why",
        "tags": ["new"],
    }
    blank = await client.patch(
        f"/api/todos/{todo['id']}", json={"title": " "}, headers=_match(resp.json()["todo"])
    )
    assert blank.status_code == 422 and blank.json()["error"] == "invalid_todo"


async def test_delete_needs_the_current_version(
    client: httpx.AsyncClient, project: Path, events: list[tuple[str, dict[str, Any]]]
) -> None:
    todo = await _create(client, "a")
    resp = await client.delete(f"/api/todos/{todo['id']}", headers=_match(todo))
    assert resp.status_code == 204 and resp.content == b""
    assert _file(project) == []
    assert ("todo.updated", {"id": todo["id"], "status": "deleted"}) in events


async def test_unreadable_todos_json_is_409_and_never_overwritten(
    client: httpx.AsyncClient, project: Path
) -> None:
    """B3 review: a write over a file that does not parse is refused with a
    clear message, not answered by silently replacing the file."""
    path = project / ".open-maestro" / "todos.json"
    path.parent.mkdir()
    path.write_text("{oops")
    listed = await client.get("/api/todos")
    assert listed.status_code == 200 and listed.json() == {"todos": []}
    resp = await client.post("/api/todos", json={"title": "new"})
    assert resp.status_code == 409, resp.text
    body = resp.json()
    contract.ApiError.model_validate(body)
    assert body["error"] == "todos_unreadable"
    assert "cannot be read as todos" in body["detail"] and "Nothing was written" in body["detail"]
    patched = await client.patch("/api/todos/x", json={"title": "y"}, headers={"If-Match": '"t"'})
    assert patched.status_code == 409 and patched.json()["error"] == "todos_unreadable"
    assert path.read_text() == "{oops"
