"""Project todos over the console API (e2 B3.1, MAE-135/AC2; DN-e2-9; design §6, §7.11).

The same ``.open-maestro/todos.json`` the REPL's ``/todo`` commands use, through
:class:`~open_maestro.todos.store.TodoStore` built on the console's project root
(never ``Path.cwd()``). Every request is one re-read-modify-write, and the
store's save merges by id, so a REPL write between two console requests is
kept. PATCH and DELETE carry the item's version, ``If-Match: "<updated_at>"``:
a stale value is ``409 drift`` (the body holds the item as it is now), a
missing one ``428 if_match_required``. Item-level versions mean an edit only
conflicts with a change to that same todo, not with unrelated REPL edits.
Each change is announced on the bus as ``todo.updated {id, status}``.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from open_maestro.events.bus import EventBus
from open_maestro.todos.models import TodoItem, TodoStatus
from open_maestro.todos.store import (
    TodoDrift,
    TodoNotFoundError,
    TodoStore,
    TodosUnreadableError,
)
from open_maestro.ui.auth import error_response
from open_maestro.ui.contract import (
    REFUSAL_RESPONSES,
    TodoCreate,
    TodoList,
    TodoPatch,
    TodoResult,
)

router = APIRouter(prefix="/api")

EVENT_TODO_UPDATED = "todo.updated"
UNKNOWN_TODO = "unknown_todo"
INVALID_TODO = "invalid_todo"
INVALID_STATUS = "invalid_status"
DRIFT = "drift"
TODOS_UNREADABLE = "todos_unreadable"
IF_MATCH_REQUIRED = "if_match_required"
DELETED = "deleted"

#: What ``GET /api/todos`` lists without ``all`` or ``status``: as ``/todo list``.
OPEN_STATUSES = (TodoStatus.PENDING, TodoStatus.IN_PROGRESS, TodoStatus.BLOCKED)


class _RefusalError(Exception):
    """A refusal raised inside the threadpool, answered as the API's JSON error."""

    def __init__(self, status: int, error: str, detail: str, **extra: object) -> None:
        super().__init__(detail)
        self.status, self.error, self.detail, self.extra = status, error, detail, extra


def todo_etag(item: TodoItem) -> str:
    """Why: the SPA sends back the version it rendered (DN-e2-9).
    What: the quoted ``updated_at``. Test: todo_etag(item) == f'"{item.updated_at}"'."""
    return f'"{item.updated_at}"'


def _if_match(request: Request) -> str:
    """What: the ``If-Match`` value without quotes or a ``W/`` prefix; 428 when absent."""
    raw = (request.headers.get("if-match") or "").strip()
    if not raw:
        raise _RefusalError(
            428,
            IF_MATCH_REQUIRED,
            'Send the todo\'s updated_at as If-Match: "<updated_at>".',
        )
    return raw.removeprefix("W/").strip('"')


def _status(value: str) -> TodoStatus:
    try:
        return TodoStatus(value)
    except ValueError as exc:
        allowed = ", ".join(s.value for s in TodoStatus)
        raise _RefusalError(
            422, INVALID_STATUS, f"Invalid status '{value}'. Use one of: {allowed}."
        ) from exc


def _guarded(work: Callable[[], TodoItem], item_id: str) -> TodoItem:
    """What: runs a store call guarded by ``If-Match``; 404 / 409 as refusals."""
    try:
        return work()
    except TodoNotFoundError as exc:
        raise _RefusalError(404, UNKNOWN_TODO, f"No todo '{item_id}'.") from exc
    except TodoDrift as exc:
        raise _RefusalError(
            409,
            DRIFT,
            "This todo changed since it was loaded (in the REPL or another tab); "
            "reload and retry. Nothing was written.",
            todo=exc.current.model_dump(mode="json"),
        ) from exc


def _clean_tags(tags: list[str] | None) -> list[str] | None:
    return None if tags is None else [t.strip() for t in tags if t.strip()]


async def _respond(
    work: Callable[[], TodoItem],
    *,
    status_code: int = 200,
    deleted: bool = False,
) -> Response:
    """Why: one place turns refusals into JSON and announces each change on the
    bus, so another tab (and the Dashboard) refreshes.
    What: runs ``work`` in the threadpool, emits ``todo.updated``, answers
    ``{"todo": ...}`` with its ``ETag`` (204 when ``deleted``); ``409
    todos_unreadable`` when ``todos.json`` exists but does not parse."""
    try:
        item = await run_in_threadpool(work)
    except _RefusalError as refusal:
        return error_response(refusal.status, refusal.error, refusal.detail, **refusal.extra)
    except TodosUnreadableError as exc:  # never overwrite a file we cannot read
        return error_response(409, TODOS_UNREADABLE, str(exc))
    status = DELETED if deleted else item.status.value
    await EventBus().emit(EVENT_TODO_UPDATED, {"id": item.id, "status": status})
    if deleted:
        return Response(status_code=204)
    return JSONResponse(
        {"todo": item.model_dump(mode="json")},
        status_code=status_code,
        headers={"ETag": todo_etag(item)},
    )


def _root(request: Request) -> Path:
    return request.app.state.project_root  # type: ignore[no-any-return]


@router.get("/todos", response_model=TodoList, responses=REFUSAL_RESPONSES)
async def list_todos(
    request: Request,
    status: list[str] | None = Query(None, description="Repeatable; a TodoStatus value."),
    tag: list[str] | None = Query(None, description="Repeatable; any matching tag."),
    all: bool = Query(False, description="Every status, done and cancelled included."),  # noqa: A002
) -> JSONResponse:
    """Why: MAE-135: the Todos & Notes screen lists the project's todos.
    What: ``{"todos": [...]}`` in file order: open ones (pending, in progress,
    blocked) by default, every status with ``all=true``, or the given
    ``status`` values (``422 invalid_status`` for an unknown one); ``tag``
    keeps todos with any of those tags. A project without ``todos.json``
    lists none (nothing is created).
    Test: tests/test_ui_todos.py::test_list_defaults_to_open_todos.
    """
    try:
        statuses = [_status(s) for s in status] if status else None
    except _RefusalError as refusal:
        return error_response(refusal.status, refusal.error, refusal.detail)
    if statuses is None and not all:
        statuses = list(OPEN_STATUSES)
    store = TodoStore(_root(request))
    items = await run_in_threadpool(store.list, status=statuses, tags=tag or None)
    return JSONResponse({"todos": [i.model_dump(mode="json") for i in items]})


@router.post("/todos", status_code=201, response_model=TodoResult, responses=REFUSAL_RESPONSES)
async def create_todo(request: Request, body: TodoCreate) -> Response:
    """Why: MAE-135: add a todo from the console (as ``/todo add``).
    What: ``201 {"todo"}`` with ``ETag``; ``422 invalid_todo`` for a blank title.
    Test: tests/test_ui_todos.py::test_create_then_list.
    """
    title = body.title.strip()
    if not title:
        return error_response(422, INVALID_TODO, "A todo needs a title.")
    description = (body.description or "").strip() or None
    store = TodoStore(_root(request))
    return await _respond(
        lambda: store.add(title, description=description, tags=_clean_tags(body.tags)),
        status_code=201,
    )


@router.patch("/todos/{todo_id}", response_model=TodoResult, responses=REFUSAL_RESPONSES)
async def patch_todo(request: Request, todo_id: str, body: TodoPatch) -> Response:
    """Why: MAE-135/AC2: mark a todo done (or edit it) and ``todos.json`` follows.
    What: applies the keys sent when ``If-Match`` is the todo's ``updated_at``:
    ``200 {"todo"}`` with the new ``ETag``; ``404 unknown_todo``, ``409 drift``
    (``todo``: the current item), ``422 invalid_status`` / ``invalid_todo``
    (blank title), ``428 if_match_required``.
    Test: tests/test_ui_todos.py PATCH cases.
    """

    def work() -> TodoItem:
        changes: dict[str, Any] = {
            "status": _status(body.status) if body.status is not None else None,
            "tags": _clean_tags(body.tags),
            "description": body.description,
        }
        if body.title is not None:
            if not body.title.strip():
                raise _RefusalError(422, INVALID_TODO, "A todo needs a title.")
            changes["title"] = body.title.strip()
        expected = _if_match(request)
        store = TodoStore(_root(request))
        return _guarded(lambda: store.update_if(todo_id, expected, **changes), todo_id)

    return await _respond(work)


@router.delete("/todos/{todo_id}", status_code=204, response_class=Response)
async def delete_todo(request: Request, todo_id: str) -> Response:
    """Why: DN-e2-9: the console mirrors ``/todo delete``.
    What: ``204`` when ``If-Match`` is the todo's ``updated_at``; errors as PATCH.
    Test: tests/test_ui_todos.py::test_delete_needs_the_current_version.
    """

    def work() -> TodoItem:
        expected = _if_match(request)
        store = TodoStore(_root(request))
        return _guarded(lambda: store.delete_if(todo_id, expected), todo_id)

    return await _respond(work, deleted=True)
