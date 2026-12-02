"""TodoStore: round trip, atomic merged save, item-level drift (e2 B3.1, DN-e2-9).

The REPL's ``/todo`` and the console's ``/api/todos`` both read-modify-write
``.open-maestro/todos.json``; these tests pin that neither loses the other's
write and that the console's ``If-Match`` guard refuses a stale item.
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

import pytest

from open_maestro.todos import store as store_module
from open_maestro.todos.commands import handle_todo_command
from open_maestro.todos.models import TodoItem, TodoStatus
from open_maestro.todos.store import (
    TodoDrift,
    TodoNotFoundError,
    TodoStore,
    TodosUnreadableError,
    merge_todos,
)


def test_add_list_update_round_trip(tmp_path: Path) -> None:
    store = TodoStore(tmp_path)
    item = store.add("Write the intake brief", description="v0", tags=["docs"])
    updated = store.update(item.id, status=TodoStatus.DONE)
    assert updated is not None and updated.status is TodoStatus.DONE
    again = TodoStore(tmp_path).get(item.id)
    assert again is not None
    assert (again.title, again.description, again.tags) == (
        "Write the intake brief",
        "v0",
        ["docs"],
    )
    assert again.status is TodoStatus.DONE
    assert again.updated_at != item.updated_at
    raw = json.loads((tmp_path / ".open-maestro" / "todos.json").read_text())
    assert raw[0]["status"] == "done"


def test_file_format_is_unchanged_json_list_indent_2(tmp_path: Path) -> None:
    """Why: the REPL and older versions read this file; the format must not move."""
    item = TodoStore(tmp_path).add("a")
    text = (tmp_path / ".open-maestro" / "todos.json").read_text()
    assert text == json.dumps([item.to_dict()], indent=2)


def test_interleaved_writers_keep_both_todos(tmp_path: Path) -> None:
    """Two writers load the same (empty) file, each adds one todo, both save:
    the second save re-reads and merges, so the first writer's todo survives."""
    first, second = TodoStore(tmp_path), TodoStore(tmp_path)
    mine, theirs = first.load(), second.load()
    mine.append(TodoItem(title="from the REPL"))
    theirs.append(TodoItem(title="from the console"))
    first.save(mine)
    second.save(theirs)
    titles = sorted(i.title for i in TodoStore(tmp_path).load())
    assert titles == ["from the REPL", "from the console"]


def test_interleaved_update_and_delete_are_both_kept(tmp_path: Path) -> None:
    seed = TodoStore(tmp_path)
    a, b = seed.add("a"), seed.add("b")
    first, second = TodoStore(tmp_path), TodoStore(tmp_path)
    one, two = first.load(), second.load()
    next(i for i in one if i.id == a.id).status = TodoStatus.DONE
    first.save(one)
    second.save([i for i in two if i.id != b.id])  # second deletes b, never saw a done
    (only,) = TodoStore(tmp_path).load()
    assert (only.id, only.status) == (a.id, TodoStatus.DONE)


def test_merge_rules() -> None:
    a, b, c = TodoItem(title="a"), TodoItem(title="b"), TodoItem(title="c")
    base = {a.id: a, b.id: b}
    changed_a = a.model_copy(update={"title": "a2"})
    # ours changed a, deleted b; disk gained c -> a2 and c.
    assert [i.title for i in merge_todos(base, [changed_a], [a, b, c])] == ["a2", "c"]
    # ours untouched; disk deleted a -> a stays deleted.
    assert [i.title for i in merge_todos(base, [a, b], [b])] == ["b"]
    # never loaded -> ours as is.
    assert merge_todos(None, [a], [b, c]) == [a]


def test_atomic_write_leaves_old_file_when_dump_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = TodoStore(tmp_path)
    store.add("kept")
    path = tmp_path / ".open-maestro" / "todos.json"
    before = path.read_text()

    def boom(*_a: object, **_k: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(store_module.json, "dump", boom)
    with pytest.raises(OSError):
        store.add("lost")
    assert path.read_text() == before
    assert [p.name for p in path.parent.iterdir() if p.suffix == ".tmp"] == []


def test_update_if_applies_with_matching_updated_at(tmp_path: Path) -> None:
    store = TodoStore(tmp_path)
    item = store.add("a")
    done = store.update_if(item.id, item.updated_at, status=TodoStatus.DONE)
    assert done.status is TodoStatus.DONE and done.updated_at != item.updated_at
    assert TodoStore(tmp_path).get(item.id) == done


def test_update_if_detects_drift_and_writes_nothing(tmp_path: Path) -> None:
    store = TodoStore(tmp_path)
    item = store.add("a")
    store.update(item.id, title="renamed in the REPL")
    path = tmp_path / ".open-maestro" / "todos.json"
    before = path.read_text()
    with pytest.raises(TodoDrift) as info:
        store.update_if(item.id, item.updated_at, status=TodoStatus.DONE)
    assert info.value.current.title == "renamed in the REPL"
    assert path.read_text() == before


def test_delete_if_and_missing_items(tmp_path: Path) -> None:
    store = TodoStore(tmp_path)
    item = store.add("a")
    with pytest.raises(TodoDrift):
        store.delete_if(item.id, "stale")
    assert store.delete_if(item.id, item.updated_at).id == item.id
    assert store.load() == []
    with pytest.raises(TodoNotFoundError):
        store.update_if(item.id, item.updated_at, title="x")
    with pytest.raises(TodoNotFoundError):
        store.delete_if("nope", "x")


def test_guarded_writes_are_serialised_so_a_stale_version_is_refused(tmp_path: Path) -> None:
    """Review of B3: two console PATCHes with the same If-Match must not both win.
    The guard and the write happen under one lock on one read, so the second
    writer sees the first's new updated_at and gets TodoDrift."""
    item = TodoStore(tmp_path).add("x")
    TodoStore(tmp_path).update_if(item.id, item.updated_at, title="from B")
    with pytest.raises(TodoDrift):
        TodoStore(tmp_path).update_if(item.id, item.updated_at, status=TodoStatus.DONE)
    (only,) = TodoStore(tmp_path).load()
    assert (only.title, only.status) == ("from B", TodoStatus.PENDING)


def test_guarded_write_on_a_deleted_todo_is_not_found(tmp_path: Path) -> None:
    item = TodoStore(tmp_path).add("x")
    handle_todo_command(tmp_path, ["delete", item.id])
    with pytest.raises(TodoNotFoundError):
        TodoStore(tmp_path).update_if(item.id, item.updated_at, title="edited")
    assert TodoStore(tmp_path).load() == []


def test_merge_does_not_resurrect_a_todo_deleted_by_another_writer(tmp_path: Path) -> None:
    """An unguarded save (base = last load) that edited an item another writer
    deleted in between keeps it deleted: deletion wins on both sides."""
    item = TodoStore(tmp_path).add("x")
    mine = TodoStore(tmp_path)
    items = mine.load()
    TodoStore(tmp_path).delete(item.id)
    items[0].title = "edited"
    mine.save(items)
    assert TodoStore(tmp_path).load() == []


def test_save_keeps_the_file_mode(tmp_path: Path) -> None:
    """Review of B3: the temp-file write must not turn todos.json into 0600."""
    store = TodoStore(tmp_path)
    store.add("a")
    path = tmp_path / ".open-maestro" / "todos.json"
    path.chmod(0o644)
    store.add("b")
    assert path.stat().st_mode & 0o777 == 0o644
    fresh = tmp_path / "fresh"
    TodoStore(fresh).add("c")
    umask = os.umask(0)
    os.umask(umask)
    assert (fresh / ".open-maestro" / "todos.json").stat().st_mode & 0o777 == 0o666 & ~umask


def test_concurrent_guarded_writes_with_one_version_let_only_one_win(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Writer A is paused between its If-Match check and its write while writer
    B updates the same todo with the same version: B must wait for A and then
    be refused (TodoDrift), and A's change must stay."""
    item = TodoStore(tmp_path).add("x")
    real_apply = store_module._apply
    a_inside = threading.Event()

    def slow_apply(target: TodoItem, changes: dict[str, object]) -> None:
        if changes.get("status") is TodoStatus.DONE:
            a_inside.set()
            time.sleep(0.3)
        real_apply(target, changes)

    monkeypatch.setattr(store_module, "_apply", slow_apply)
    errors: list[BaseException] = []

    def writer_a() -> None:
        TodoStore(tmp_path).update_if(item.id, item.updated_at, status=TodoStatus.DONE)

    thread = threading.Thread(target=writer_a)
    thread.start()
    assert a_inside.wait(5)
    try:
        TodoStore(tmp_path).update_if(item.id, item.updated_at, title="from B")
    except TodoDrift as exc:
        errors.append(exc)
    thread.join(5)
    assert len(errors) == 1
    (only,) = TodoStore(tmp_path).load()
    assert (only.title, only.status) == ("x", TodoStatus.DONE)


UNREADABLE_FILES = [
    "{not json",
    '{"todos": []}',
    '[{"id": "a", "title": "kept", "status": "pending"}, {"status": "no-such-status"}]',
]


@pytest.mark.parametrize("text", UNREADABLE_FILES)
def test_unreadable_file_is_never_overwritten(tmp_path: Path, text: str) -> None:
    """B3 review: a write based on a file that does not parse would drop its
    content; every write refuses instead, and reads stay lenient."""
    path = tmp_path / ".open-maestro" / "todos.json"
    path.parent.mkdir()
    path.write_text(text)
    store = TodoStore(tmp_path)
    store.load()  # lenient: no raise
    with pytest.raises(TodosUnreadableError, match="Nothing was written"):
        store.add("new")
    with pytest.raises(TodosUnreadableError):
        store.update("a", title="x")
    with pytest.raises(TodosUnreadableError):
        store.update_if("a", "whenever", title="x")
    with pytest.raises(TodosUnreadableError):
        store.save([])
    assert path.read_text() == text
    assert "cannot be read as todos" in handle_todo_command(tmp_path, ["add", "x"])
    assert path.read_text() == text
    assert handle_todo_command(tmp_path, ["clear"]) == "All todos cleared."
    assert not path.exists()


def test_clear_takes_the_lock(tmp_path: Path) -> None:
    """B3 review: ``/todo clear`` waits for a write that holds the lock."""
    store = TodoStore(tmp_path)
    store.add("a")
    holder = TodoStore(tmp_path)
    released = threading.Event()
    cleared_at: list[float] = []

    def clear() -> None:
        store.clear()
        cleared_at.append(time.monotonic())

    with holder._locked():
        worker = threading.Thread(target=clear)
        worker.start()
        time.sleep(0.3)
        assert store.path.exists() and not cleared_at  # blocked on the lock
        released_at = time.monotonic()
        released.set()
    worker.join(timeout=5)
    assert cleared_at and cleared_at[0] >= released_at
    assert not store.path.exists()
    TodoStore(tmp_path / "fresh").clear()  # no .open-maestro dir: a no-op
