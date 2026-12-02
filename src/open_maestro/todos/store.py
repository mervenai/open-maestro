"""JSON-backed todo store scoped to a project directory.

Two writers share ``.open-maestro/todos.json``: the REPL's ``/todo`` commands
and the console's ``/api/todos`` routes (e2 B3.1, DN-e2-9). Every write is
**atomic** (temp file in the same directory, then ``os.replace``, keeping the
file's mode) and happens under an advisory lock (``.open-maestro/.todos.lock``).
The store's own operations (``add``, ``update``, ``delete`` and the console's
``update_if``/``delete_if``) read, change and write the file all under that
lock, so two writers are serialised and the console's item-level ``If-Match``
check (:class:`TodoDrift` when the item's ``updated_at`` is not the expected
one) is made on the same read the write is based on. A caller that saves a
list it loaded earlier (:meth:`TodoStore.save`) gets a three-way merge by id
against that load (:func:`merge_todos`), so what another writer added, changed
or deleted in between is kept.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, TypeVar

from open_maestro.todos.models import TodoItem, TodoStatus, _now

try:  # POSIX advisory lock; elsewhere the merge alone narrows the race.
    import fcntl
except ImportError:  # pragma: no cover - not on POSIX
    fcntl = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)

_DEFAULT_FILENAME = "todos.json"
_LOCK_FILENAME = ".todos.lock"

_T = TypeVar("_T")


class TodoNotFoundError(KeyError):
    """Why/What: no todo with this id (the console answers 404 ``unknown_todo``).
    Test: TodoStore(tmp).update_if("nope", "x") raises it."""


class TodosUnreadableError(RuntimeError):
    """Why: a write rewrites the whole file, so a write based on a file that does
    not parse (or holds an entry that does not) would silently drop its content
    (B3 review). What: raised by every write (``add``, ``update``, ``save``,
    ``update_if``...) when ``todos.json`` exists but is not a readable list of
    todos; nothing is written. Reads (``load``/``list``) stay lenient.
    Test: tests/test_todo_store.py::test_unreadable_file_is_never_overwritten."""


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
    loaded, so ``ours`` is taken as is). A deletion wins on either side: an item
    we deleted stays deleted, and an item another writer deleted is not brought
    back by our edit. Otherwise our changed or added items win, an item we left
    unchanged takes the disk version, and an item another writer added is kept.
    Order: ours first, then the other writer's additions in disk order.
    Test: base [], ours [a], disk [b] -> [a, b]; base [a], ours [a'], disk [] -> [].
    """
    if base is None:
        return list(ours)
    on_disk = {item.id: item for item in disk}
    ours_ids = {item.id for item in ours}
    merged: list[TodoItem] = []
    for item in ours:
        before = base.get(item.id)
        if before is not None and item.id not in on_disk:
            continue  # another writer deleted it: the deletion wins
        merged.append(on_disk[item.id] if before is not None and item == before else item)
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

    def _read(self, *, strict: bool = False) -> list[TodoItem]:
        """What: the items on disk ([] when the file is missing). An unreadable
        file or entry is skipped with a warning, or with ``strict`` (the write
        path) raises :class:`TodosUnreadableError`, so it is never overwritten."""
        if not self.path.exists():
            return []
        try:
            with self.path.open("r", encoding="utf-8") as f:
                raw = json.load(f)
        except (json.JSONDecodeError, OSError) as exc:
            return self._unreadable(f"it does not parse ({exc})", strict)
        if not isinstance(raw, list):
            return self._unreadable("it is not a JSON list", strict)
        items: list[TodoItem] = []
        for entry in raw:
            try:
                items.append(TodoItem.from_dict(entry))
            except Exception as exc:
                if strict:
                    msg = self._unreadable_message(f"an entry: {exc}")
                    raise TodosUnreadableError(msg) from exc
                logger.warning("Skipping invalid todo entry: %s", exc)
        return items

    def _unreadable(self, reason: str, strict: bool) -> list[TodoItem]:
        if strict:
            raise TodosUnreadableError(self._unreadable_message(reason))
        logger.warning("Failed to load todos from %s: %s", self.path, reason)
        return []

    def _unreadable_message(self, reason: str) -> str:
        return (
            f"{self.path} cannot be read as todos ({reason}); fix or remove it "
            "(`/todo clear` removes it). Nothing was written."
        )

    def save(self, items: list[TodoItem]) -> None:
        """Why: the REPL and the console both write this file; a write between
        another writer's load and save must not be lost (DN-e2-9).
        What: under the lock, re-reads the file, merges ``items`` into it
        (:func:`merge_todos`, base = the last ``load``), then writes atomically
        (temp file + ``os.replace``); the result becomes the new baseline.
        Test: tests/test_todo_store.py::test_interleaved_writers_keep_both_todos.
        """
        self._mutate(lambda disk: merge_todos(self._baseline, items, disk))

    def _mutate(self, change: Callable[[list[TodoItem]], _T]) -> _T:
        """Why: a read-modify-write must not interleave with another writer's.
        What: under the lock, reads the file (:class:`TodosUnreadableError` when
        it exists but does not parse), calls ``change(items)`` (which
        edits the list in place, or returns the new list when it returns a
        list), writes the result atomically and makes it the baseline; returns
        what ``change`` returned. If ``change`` raises, nothing is written.
        Test: test_concurrent_guarded_writes_with_one_version_let_only_one_win.
        """
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._locked():
            items = self._read(strict=True)
            result = change(items)
            final = result if isinstance(result, list) else items
            self._write_atomic([item.to_dict() for item in final])
        self._baseline = {i.id: i.model_copy(deep=True) for i in final}
        return result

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
        fsync, then ``os.replace``: a reader never sees a half-written file. The
        temp file is created like a plain ``open()`` (``0o666`` less the umask)
        and takes the existing file's mode, so a save never narrows it.
        Test: a failing json.dump leaves the old file and no temp file;
        test_save_keeps_the_file_mode."""
        tmp = self.path.parent / f".todos.{os.getpid()}.{uuid.uuid4().hex}.tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:  # owns fd from here: always closed
                with contextlib.suppress(FileNotFoundError):
                    os.fchmod(f.fileno(), self.path.stat().st_mode & 0o7777)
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
        item = TodoItem(
            title=title,
            description=description,
            status=status,
            tags=list(tags or []),
            agent_id=agent_id,
            turn=turn,
        )
        self._mutate(lambda items: items.append(item))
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

        def change(items: list[TodoItem]) -> TodoItem:
            item = _find(items, item_id)
            _apply(item, changes)
            return item

        try:
            return self._mutate(change)
        except TodoNotFoundError:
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

        def change(items: list[TodoItem]) -> TodoItem:
            item = _guard(items, item_id, expected_updated_at)
            _apply(item, changes)
            return item

        return self._mutate(change)

    def delete_if(self, item_id: str, expected_updated_at: str) -> TodoItem:
        """What: ``delete`` guarded like :meth:`update_if`; returns the deleted item.
        Test: matching updated_at -> gone from load(); stale -> TodoDrift."""

        def change(items: list[TodoItem]) -> TodoItem:
            item = _guard(items, item_id, expected_updated_at)
            items.remove(item)
            return item

        return self._mutate(change)

    def delete(self, item_id: str) -> bool:
        def change(items: list[TodoItem]) -> None:
            items.remove(_find(items, item_id))

        try:
            self._mutate(change)
        except TodoNotFoundError:
            return False
        return True

    def clear(self) -> None:
        """Why: ``/todo clear`` must not race a console write (B3 review).
        What: removes ``todos.json`` under the lock (also an unreadable one).
        Test: tests/test_todo_store.py::test_clear_takes_the_lock."""
        if not self.path.parent.is_dir():
            return
        with self._locked():
            self.path.unlink(missing_ok=True)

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


def _find(items: list[TodoItem], item_id: str) -> TodoItem:
    """What: the item with ``item_id``; :class:`TodoNotFoundError` when there is none."""
    item = next((i for i in items if i.id == item_id), None)
    if item is None:
        raise TodoNotFoundError(item_id)
    return item


def _guard(items: list[TodoItem], item_id: str, expected_updated_at: str) -> TodoItem:
    """What: the item with ``item_id`` if its ``updated_at`` is the expected one."""
    item = _find(items, item_id)
    if item.updated_at != expected_updated_at:
        raise TodoDrift(item)
    return item


def _apply(item: TodoItem, changes: dict[str, Any]) -> None:
    """What: sets every non-None change on ``item`` (``tags`` copied) and stamps ``updated_at``."""
    for name, value in changes.items():
        if value is not None:
            setattr(item, name, list(value) if name == "tags" else value)
    item.updated_at = _now()
