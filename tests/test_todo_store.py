"""TodoStore: round trip, atomic merged save, item-level drift (e2 B3.1, DN-e2-9).

The REPL's ``/todo`` and the console's ``/api/todos`` both read-modify-write
``.open-maestro/todos.json``; these tests pin that neither loses the other's
write and that the console's ``If-Match`` guard refuses a stale item.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from open_maestro.todos import store as store_module
from open_maestro.todos.models import TodoItem, TodoStatus
from open_maestro.todos.store import TodoDrift, TodoNotFoundError, TodoStore, merge_todos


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
