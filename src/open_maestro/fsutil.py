"""Filesystem helpers shared across packages (milestones, sources)."""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path


def atomic_write_text(path: Path, text: str) -> None:
    """Why: a crash or a concurrent reader (the console reads plans, sources.yaml
    and run state from worker threads) must never see a half-written file.
    What: writes *text* to a temp file of its own (``mkstemp`` in the same
    directory), fsyncs it, keeps *path*'s permission bits, then ``os.replace``s
    it over *path*; on failure only that temp file is removed.
    Test: after a save no ``*.tmp`` file is left; two threads saving at once
    both succeed and the file holds one of the two texts.
    """
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        if path.exists():
            shutil.copymode(path, tmp)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
