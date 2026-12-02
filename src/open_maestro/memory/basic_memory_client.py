"""Thin async wrapper around the Basic Memory CLI (``bm``).

Basic Memory stores knowledge as plain Markdown notes inside the project
directory (``memory/`` by convention) with a local SQLite index — project
memory stays human-readable, git-committable, and independent of any single
vendor's database format.  This client implements the same surface maestro
previously sourced from kuzu-memory (``recall``/``enhance``/``store``), so
the rest of the codebase is backend-agnostic.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

NOTES_FOLDER = "memory"
_SEARCH_TIMEOUT = 60.0
_WRITE_TIMEOUT = 45.0
_PROJECT_TIMEOUT = 180.0

_SLUG_RE = re.compile(r"[^a-z0-9]+")
_SNIPPET_CHARS = 280


class MemoryTimeoutError(RuntimeError):
    """Why: the console answers ``504 memory_timeout`` for a slow ``bm`` (DN-e2-8),
    distinct from a ``bm`` failure. What: raised by ``_run`` when its timeout
    expires (the process is killed). A ``RuntimeError``, so existing callers
    that catch ``RuntimeError`` behave as before.
    Test: tests/test_ui_memory.py::test_slow_bm_is_504_memory_timeout."""


@dataclass(frozen=True)
class SearchHit:
    """One ``search`` result: the note's title, permalink and a short snippet."""

    title: str
    permalink: str
    snippet: str


@dataclass(frozen=True)
class StoredNote:
    """What ``store_note`` wrote, or found already stored (``duplicate``).

    ``path`` is the note's file path relative to the project (``memory/<slug>.md``).
    """

    title: str
    permalink: str
    path: str
    duplicate: bool


def _slug(text: str, max_len: int = 48) -> str:
    slug = _SLUG_RE.sub("-", text.lower()).strip("-")
    return slug[:max_len].strip("-") or "memory"


class BasicMemoryClient:
    """Recall and store project memories via Basic Memory.

    The client is bound to a project root directory.  The project is
    registered with ``bm`` on first use (``ensure_initialized``); memory
    notes land in ``<project_root>/memory/``.
    """

    def __init__(self, project_root: str | None = None):
        self.project_root = project_root
        if not shutil.which("bm"):
            raise RuntimeError("Basic Memory CLI ('bm') is not installed or not on PATH")
        self._project_name: str | None = None

    @property
    def project_name(self) -> str | None:
        """What: the bm project name once resolved (``ensure_initialized``), else None.
        Never runs ``bm``. Test: None on a fresh client."""
        return self._project_name

    # -- project registration ---------------------------------------------

    def _root_path(self) -> Path | None:
        return Path(self.project_root).expanduser().resolve() if self.project_root else None

    async def _registered_projects(self, timeout: float | None = None) -> dict[str, str]:
        """Return {project_name: resolved local path} for local projects."""
        stdout = await self._run(
            ["bm", "project", "list", "--local", "--json"],
            timeout=timeout or _PROJECT_TIMEOUT,
        )
        try:
            data = json.loads(stdout)
        except json.JSONDecodeError:
            return {}
        items = data.get("projects") if isinstance(data, dict) else None
        projects: dict[str, str] = {}
        for item in items if isinstance(items, list) else []:
            if not isinstance(item, dict):
                continue
            path, name = item.get("local_path") or "", item.get("name")
            if path and isinstance(path, str) and isinstance(name, str) and name:
                projects[name] = str(Path(path).expanduser().resolve())
        return projects

    async def _resolve_project_name(
        self, register: bool, timeout: float | None = None
    ) -> str | None:
        if self._project_name:
            return self._project_name
        root = self._root_path()
        if root is None:
            return None
        projects = await self._registered_projects(timeout)
        root_str = str(root)
        for name, path in projects.items():
            if path == root_str:
                self._project_name = name
                return name
        if not register:
            return None
        base = _slug(root.name)
        name = base
        if name in projects:  # same name bound to a different directory
            name = f"{base}-{hashlib.sha1(str(root).encode()).hexdigest()[:8]}"
        await self._run(
            ["bm", "project", "add", name, str(root), "--no-wait"],
            timeout=timeout or _PROJECT_TIMEOUT,
        )
        self._project_name = name
        return name

    def is_initialized(self) -> bool:
        """True when the project is registered and has a memory directory.

        Synchronous by necessity (matches the legacy client contract used by
        the MCP server, which may run inside an event loop); uses a blocking
        subprocess, so keep it off hot paths.
        """
        try:
            root = self._root_path()
            if root is None or not (root / NOTES_FOLDER).is_dir():
                return False
            proc = subprocess.run(
                ["bm", "project", "list", "--local", "--json"],
                capture_output=True,
                timeout=30,
            )
            data = json.loads(proc.stdout.decode("utf-8", errors="replace") or "{}")
            for item in data.get("projects", []):
                path = item.get("local_path") or ""
                if path and Path(path).expanduser().resolve() == root:
                    self._project_name = item["name"]
                    return True
            return False
        except Exception as exc:  # never break callers on a memory check
            logger.debug("basic-memory is_initialized failed: %s", exc)
            return False

    async def ensure_initialized(self) -> bool:
        """Register the project with bm and create its memory directory."""
        try:
            root = self._root_path()
            if root is not None:
                (root / NOTES_FOLDER).mkdir(parents=True, exist_ok=True)
            name = await self._resolve_project_name(register=True)
            return name is not None
        except Exception as exc:
            logger.warning("Failed to initialize project memory: %s", exc)
            return False

    # -- memory operations --------------------------------------------------

    async def recall(self, prompt: str, limit: int = 5) -> list[str]:
        """Return memory texts most relevant to *prompt*."""
        name = await self._resolve_project_name(register=False)
        if name is None:
            return []
        stdout = await self._run(_search_args(prompt, name, limit), timeout=_SEARCH_TIMEOUT)
        try:
            data = json.loads(stdout)
        except json.JSONDecodeError:
            return []
        results = data.get("results") or []
        memories: list[str] = []
        for item in results[:limit]:
            text = (item.get("matched_chunk") or item.get("content") or "").strip()
            if text:
                memories.append(text)
        return memories

    async def search(
        self, query: str, limit: int = 10, *, timeout: float | None = None
    ) -> list[SearchHit]:
        """Why: the console's notes panel needs titles and permalinks; ``recall``
        returns bare text (DN-e2-8).
        What: ``bm tool search --project <p> --page-size <limit> --json -- <query>``
        mapped to :class:`SearchHit` (``permalink`` falls back to ``entity`` then
        ``file_path``; ``snippet`` is ``matched_chunk`` or ``content``,
        whitespace-collapsed, at most 280 chars). [] when the project is not
        registered or the output is not JSON. ``timeout`` bounds each ``bm``
        call (:class:`MemoryTimeoutError`).
        Test: tests/test_basic_memory.py::TestSearch.
        """
        name = await self._resolve_project_name(register=False, timeout=timeout)
        if name is None:
            return []
        stdout = await self._run(
            _search_args(query, name, limit), timeout=timeout or _SEARCH_TIMEOUT
        )
        try:
            data = json.loads(stdout)
        except json.JSONDecodeError:
            return []
        results = data.get("results") if isinstance(data, dict) else None
        hits: list[SearchHit] = []
        for item in (results or [])[:limit]:
            if isinstance(item, dict):
                hit = _search_hit(item)
                if hit is not None:
                    hits.append(hit)
        return hits

    async def enhance(self, prompt: str) -> str:
        """Return *prompt* prefixed with relevant project memories."""
        memories = await self.recall(prompt)
        if not memories:
            return prompt
        block = "\n".join(f"- {text}" for text in memories)
        return f"## Relevant project memories\n{block}\n\n{prompt}"

    async def store(
        self,
        content: str,
        memory_type: str = "note",
        metadata: dict[str, Any] | None = None,
    ) -> str | None:
        """Store a memory note; idempotent on identical content.

        Returns the note's permalink, or the existing note's permalink when
        identical content is already stored (DN-e2-8); None when no project
        resolves.
        """
        note = await self.store_note(content, memory_type, metadata)
        return note.permalink if note is not None else None

    async def store_note(
        self,
        content: str,
        memory_type: str = "note",
        metadata: dict[str, Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> StoredNote | None:
        """Why: the console's "Remember" needs the saved note's permalink and
        path, and whether it was a duplicate (``201`` vs ``200``, DN-e2-8).
        What: writes the note under ``memory/`` (``--directory memory``) with a
        ``memory_hash`` of the content; on a title clash it looks the hash up and
        returns the existing note (``duplicate=True``), else retries with a
        suffixed title. None when no project resolves. ``timeout`` bounds each
        ``bm`` call (:class:`MemoryTimeoutError`).
        Test: tests/test_basic_memory.py::TestStore.
        """
        name = await self._resolve_project_name(register=True, timeout=timeout)
        if name is None:
            return None
        content_hash = hashlib.sha256(content.lower().strip().encode()).hexdigest()
        meta = dict(metadata or {})
        meta["memory_hash"] = content_hash
        meta.setdefault("source", "maestro")
        title = self._title_for(content)
        try:
            return await self._write(name, title, content, memory_type, meta, timeout)
        except MemoryTimeoutError:
            raise
        except RuntimeError as exc:
            if "already exists" not in str(exc).lower():
                raise
        # Same title, different content (or a repeat store): dedupe on hash.
        existing = await self._run(
            [
                "bm",
                "find",
                "--meta",
                f"memory_hash={content_hash}",
                "--project",
                name,
                "--json",
            ],
            timeout=timeout or _SEARCH_TIMEOUT,
        )
        try:
            found = json.loads(existing)
            hits = found.get("results") or found.get("files") or []
        except (json.JSONDecodeError, AttributeError):
            hits = []
        if hits:  # identical memory already stored
            hit = hits[0] if isinstance(hits[0], dict) else {}
            return _stored(name, hit, title, duplicate=True)
        suffix = hashlib.sha1(content.encode()).hexdigest()[:8]
        return await self._write(
            name, f"{title[:40]}-{suffix}", content, memory_type, meta, timeout
        )

    def _title_for(self, content: str) -> str:
        first_line = next(
            (line.strip() for line in content.splitlines() if line.strip()),
            "memory",
        )
        first_line = first_line.lstrip("#").strip()
        return _slug(first_line, max_len=60)

    async def _write(
        self,
        project: str,
        title: str,
        content: str,
        memory_type: str,
        meta: dict[str, Any],
        timeout: float | None = None,
    ) -> StoredNote:
        args = [
            "bm",
            "tool",
            "write",
            "--title",
            title,
            "--directory",
            NOTES_FOLDER,
            "--note-type",
            _slug(memory_type, max_len=20) or "note",
            "--metadata",
            json.dumps(meta),
            "--content",
            content,
            "--project",
            project,
            "--json",
        ]
        stdout = await self._run(args, timeout=timeout or _WRITE_TIMEOUT)
        try:
            data = json.loads(stdout) if stdout.strip() else {}
        except json.JSONDecodeError:
            data = {}
        return _stored(project, data if isinstance(data, dict) else {}, title, duplicate=False)

    # -- subprocess ---------------------------------------------------------

    async def _run(self, args: list[str], timeout: float) -> str:
        kwargs: dict[str, Any] = {
            "stdout": asyncio.subprocess.PIPE,
            "stderr": asyncio.subprocess.PIPE,
        }
        root = self._root_path()
        if root is not None:
            kwargs["cwd"] = str(root)
        process = await asyncio.create_subprocess_exec(*args, **kwargs)
        try:
            stdout_bytes, stderr_bytes = await asyncio.wait_for(
                process.communicate(), timeout=timeout
            )
        except TimeoutError:
            process.kill()
            await process.wait()
            raise MemoryTimeoutError(
                f"bm timed out after {timeout:.0f}s: {' '.join(args[:4])}"
            ) from None
        except asyncio.CancelledError:  # a cancelled request must not leave bm running
            with contextlib.suppress(ProcessLookupError):
                process.kill()
            with contextlib.suppress(BaseException):
                await asyncio.shield(process.wait())  # reap it: no zombie, no transport warning
            raise
        stdout = stdout_bytes.decode("utf-8", errors="replace")
        stderr = stderr_bytes.decode("utf-8", errors="replace")

        if process.returncode != 0:
            raise RuntimeError(f"bm failed: {stderr.strip() or stdout.strip()}")
        return stdout.strip()


def _search_args(query: str, project: str, limit: int) -> list[str]:
    """Why: a query is user text; as a bare positional, ``-foo`` parses as an
    unknown option ("No such option") and memory reads as down (B3 review).
    What: the ``bm tool search`` argv with every option first and the query
    last, after ``--`` (bm 1.0.0 parses ``-- "-foo"`` as the query).
    Test: tests/test_basic_memory.py::TestSearch::test_query_goes_last_after_double_dash."""
    return [
        "bm",
        "tool",
        "search",
        "--project",
        project,
        "--page-size",
        str(limit),
        "--json",
        "--",
        query,
    ]


def _snippet(text: str) -> str:
    """What: ``text`` with whitespace collapsed, cut to 280 chars (``…`` appended)."""
    flat = " ".join(text.split())
    return flat if len(flat) <= _SNIPPET_CHARS else flat[: _SNIPPET_CHARS - 1].rstrip() + "…"


def _search_hit(item: dict[str, Any]) -> SearchHit | None:
    """What: one ``bm tool search --json`` result as a :class:`SearchHit`; None
    without a title or any permalink-like key.
    Test: {"title": "t", "permalink": "p/memory/t", "matched_chunk": "x"} -> SearchHit."""
    permalink = item.get("permalink") or item.get("entity") or item.get("file_path") or ""
    title = item.get("title") or ""
    if not isinstance(title, str) or not isinstance(permalink, str) or not title or not permalink:
        return None
    text = item.get("matched_chunk") or item.get("content") or ""
    return SearchHit(title=title, permalink=permalink, snippet=_snippet(str(text)))


def _stored(project: str, data: dict[str, Any], title: str, *, duplicate: bool) -> StoredNote:
    """What: a :class:`StoredNote` from a ``bm`` write result (or a ``find`` hit),
    falling back to the ``<project>/memory/<title>`` permalink and the
    ``memory/<title>.md`` path bm uses for a titled note in ``memory/``.
    Test: _stored("p", {}, "t", duplicate=False).path == "memory/t.md"."""
    note_title = str(data.get("title") or title)
    path = str(data.get("file_path") or data.get("path") or f"{NOTES_FOLDER}/{title}.md")
    permalink = str(data.get("permalink") or f"{project}/{NOTES_FOLDER}/{_slug(note_title, 200)}")
    return StoredNote(title=note_title, permalink=permalink, path=path, duplicate=duplicate)
