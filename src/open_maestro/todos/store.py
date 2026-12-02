"""JSON-backed todo store scoped to a project directory.

Two writers share ``.open-maestro/todos.json``: the REPL's ``/todo`` commands
and the console's ``/api/todos`` routes (e2 B3.1, DN-e2-9). Each does
read-modify-write, so :meth:`TodoStore.save` is **atomic** (temp file in the
same directory, then ``os.replace``) and **merges**: under an advisory lock it
re-reads the file and three-way merges by item id against what this store last
loaded (:func:`merge_todos`), so an item another writer added, changed or
deleted in between is kept as that writer left it instead of being
overwritten. The console's item-level ``If-Match`` check is
:meth:`TodoStore.update_if` / :meth:`TodoStore.delete_if`, which raise
:class:`TodoDrift` when the item's ``updated_at`` is not the expected one.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from open_maestro.todos.models import TodoItem, TodoStatus, _now

try:  # POSIX advisory lock; elsewhere the merge alone narrows the race.
    import fcntl
except ImportError:  # pragma: no cover - not on POSIX
    fcntl = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)

_DEFAULT_FILENAME = "todos.json"
_LOCK_FILENAME = ".todos.lock"


class TodoNotFoundError(KeyError):
    """Why/What: no todo with this id (the console answers 404 ``unknown_todo``).
    Test: TodoStore(tmp).update_if("nope", "x") raises it."""


class TodoDrift(Exception):  # noqa: N818 - the name DN-e2-9 and the plan use
    """Why: the console must not overwrite an item someone changed since it rendered it.
    What: raised by ``update_if``/``delete_if`` when the item's ``updated_at`` is
    not the caller's ``If-Match`` value; ``current`` is the item as it is now.
    Test: update an item, then update_if with its old updated_at raises it."""

    def __init__(self, current: TodoItem) -> None:
        super().__init__(f"Todo '{current.id}' changed since it was loaded.")
        self.current = current


def merge_todos(
    base: dict[str, TodoItem] | None, ours: list[TodoItem], disk: list[TodoItem]
) -> list[TodoItem]:
    """Why: a save must not drop what another writer did after our load (DN-e2-9).
    What: a three-way merge by id. ``base`` is what we loaded (``None``: we never
    loaded, so ``ours`` is taken as is). Our changed or added items win; an item
    we left unchanged takes the disk version (or stays deleted if another writer
    deleted it); an item we deleted stays deleted; an item another writer added
    is kept. Order: ours first, then the other writer's additions in disk order.
    Test: base [], ours [a], disk [b] -> [a, b]; base [a], ours [], disk [a] -> [].
    """
    if base is None:
        return list(ours)
    on_disk = {item.id: item for item in disk}
    ours_ids = {item.id for item in ours}
    merged: list[TodoItem] = []
    for item in ours:
        before = base.get(item.id)
        if before is not None and item == before:  # untouched by us
            if item.id in on_disk:
                merged.append(on_disk[item.id])
            continue  # someone else deleted it
        merged.append(item)
    merged.extend(i for i in disk if i.id not in base and i.id not in ours_ids)
    return merged


class TodoStore:
    """Persist and query project todos in ``.open-maestro/todos.json``."""

    def __init__(self, project_dir: Path | str | None = None) -> None:
        if project_dir is None:
            project_dir = Path.cwd()
        self.project_dir = Path(project_dir).resolve()
        self.path = self.project_dir / ".open-maestro" / _DEFAULT_FILENAME
        # What this store last read from disk, by id: the merge base of save().
        self._baseline: dict[str, TodoItem] | None = None

    def exists(self) -> bool:
        return self.path.exists()

    def load(self) -> list[TodoItem]:
        """Why: every read is also the merge base of the next save.
        What: the items on disk ([] when missing or unreadable), remembered as
        the baseline.
        Test: an item added through another store is in load() here."""
        items = self._read()
        self._baseline = {i.id: i.model_copy(deep=True) for i in items}
        return items

    def _read(self) -> list[TodoItem]:
        if not self.path.exists():
            return []
        try:
            with self.path.open("r", encoding="utf-8") as f:
                raw = json.load(f)
        except (json.JSONDecodeError, OSError) as exc:
            logger.warning("Failed to load todos from %s: %s", self.path, exc)
            return []
        if not isinstance(raw, list):
            return []
        items: list[TodoItem] = []
        for entry in raw:
            try:
                items.append(TodoItem.from_dict(entry))
            except Exception as exc:
                logger.warning("Skipping invalid todo entry: %s", exc)
        return items

    def save(self, items: list[TodoItem]) -> None:
        """Why: the REPL and the console both write this file; a write between
        another writer's load and save must not be lost (DN-e2-9).
        What: under the lock, re-reads the file, merges ``items`` into it
        (:func:`merge_todos`, base = the last ``load``), then writes atomically
        (temp file + ``os.replace``); the result becomes the new baseline.
        Test: tests/test_todo_store.py::test_interleaved_writers_keep_both_todos.
        """
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._locked():
            merged = merge_todos(self._baseline, items, self._read())
            self._write_atomic([item.to_dict() for item in merged])
        self._baseline = {i.id: i.model_copy(deep=True) for i in merged}

    @contextlib.contextmanager
    def _locked(self) -> Iterator[None]:
        """What: an exclusive ``flock`` on ``.open-maestro/.todos.lock`` (no-op without fcntl)."""
        if fcntl is None:  # pragma: no cover - not on POSIX
            yield
            return
        with (self.path.parent / _LOCK_FILENAME).open("a") as handle:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)

    def _write_atomic(self, data: list[dict[str, Any]]) -> None:
        """What: JSON (indent 2, as before) to a temp file beside the target,
        fsync, then ``os.replace``: a reader never sees a half-written file.
        Test: a failing json.dump leaves the old file and no temp file."""
        fd, tmp = tempfile.mkstemp(prefix=".todos.", suffix=".tmp", dir=self.path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.path)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(tmp)
            raise

    def add(
        self,
        title: str,
        description: str | None = None,
        tags: list[str] | None = None,
        agent_id: str | None = None,
        turn: int | None = None,
        status: TodoStatus = TodoStatus.PENDING,
    ) -> TodoItem:
        items = self.load()
        item = TodoItem(
            title=title,
            description=description,
            status=status,
            tags=list(tags or []),
            agent_id=agent_id,
            turn=turn,
        )
        items.append(item)
        self.save(items)
        return item

    def get(self, item_id: str) -> TodoItem | None:
        for item in self.load():
            if item.id == item_id:
                return item
        return None

    def list(
        self,
        status: TodoStatus | list[TodoStatus] | None = None,
        tags: list[str] | None = None,
    ) -> list[TodoItem]:
        items = self.load()
        if status is not None:
            if isinstance(status, TodoStatus):
                statuses = {status}
            else:
                statuses = set(status)
            items = [i for i in items if i.status in statuses]
        if tags:
            tag_set = set(tags)
            items = [i for i in items if tag_set & set(i.tags)]
        return items

    def update(
        self,
        item_id: str,
        *,
        title: str | None = None,
        description: str | None = None,
        status: TodoStatus | None = None,
        tags: list[str] | None = None,
        agent_id: str | None = None,
        turn: int | None = None,
    ) -> TodoItem | None:
        changes = {
            "title": title,
            "description": description,
            "status": status,
            "tags": tags,
            "agent_id": agent_id,
            "turn": turn,
        }
        items = self.load()
        for item in items:
            if item.id == item_id:
                _apply(item, changes)
                self.save(items)
                return item
        return None

    def update_if(self, item_id: str, expected_updated_at: str, **changes: Any) -> TodoItem:
        """Why: the console's PATCH carries ``If-Match: "<updated_at>"`` (DN-e2-9).
        What: applies ``changes`` (``update``'s keyword arguments; ``None``
        leaves a field alone) only when the item's ``updated_at`` equals
        ``expected_updated_at``, checked on the same read the write is based
        on; returns the new item. Raises :class:`TodoNotFoundError` /
        :class:`TodoDrift` with nothing written.
        Test: a stale updated_at raises TodoDrift and the file is unchanged.
        """
        items = self.load()
        item = _guard(items, item_id, expected_updated_at)
        _apply(item, changes)
        self.save(items)
        return item

    def delete_if(self, item_id: str, expected_updated_at: str) -> TodoItem:
        """What: ``delete`` guarded like :meth:`update_if`; returns the deleted item.
        Test: matching updated_at -> gone from load(); stale -> TodoDrift."""
        items = self.load()
        item = _guard(items, item_id, expected_updated_at)
        self.save([i for i in items if i.id != item_id])
        return item

    def delete(self, item_id: str) -> bool:
        items = self.load()
        new_items = [i for i in items if i.id != item_id]
        if len(new_items) == len(items):
            return False
        self.save(new_items)
        return True

    def clear(self) -> None:
        if self.path.exists():
            self.path.unlink()

    def format_open(self) -> str:
        """Return a short Markdown summary of open todos for prompt injection."""
        open_items = self.list(
            status=[TodoStatus.PENDING, TodoStatus.IN_PROGRESS, TodoStatus.BLOCKED]
        )
        if not open_items:
            return ""
        lines = ["## Open project todos", ""]
        for item in open_items:
            tag_str = f" [{', '.join(item.tags)}]" if item.tags else ""
            desc = f" — {item.description}" if item.description else ""
            lines.append(f"- [{item.status.value}] {item.id}: {item.title}{tag_str}{desc}")
        lines.append("")
        lines.append("When you complete one of these tasks, ask the user to run `/todo done <id>`.")
        return "\n".join(lines)


def _guard(items: list[TodoItem], item_id: str, expected_updated_at: str) -> TodoItem:
    """What: the item with ``item_id`` if its ``updated_at`` is the expected one."""
    item = next((i for i in items if i.id == item_id), None)
    if item is None:
        raise TodoNotFoundError(item_id)
    if item.updated_at != expected_updated_at:
        raise TodoDrift(item)
    return item


def _apply(item: TodoItem, changes: dict[str, Any]) -> None:
    """What: sets every non-None change on ``item`` (``tags`` copied) and stamps ``updated_at``."""
    for name, value in changes.items():
        if value is not None:
            setattr(item, name, list(value) if name == "tags" else value)
    item.updated_at = _now()
