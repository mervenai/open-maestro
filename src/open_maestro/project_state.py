"""Per-project state directory helpers (MAE-168, scan finding S-05)."""

from __future__ import annotations

import logging
import os
from pathlib import Path

logger = logging.getLogger(__name__)

STATE_DIRNAME = ".open-maestro"
GITIGNORE_CONTENT = "*\n"


def ensure_state_gitignore(state_dir: Path) -> bool:
    """Make ``<project>/.open-maestro/`` ignore itself in git.

    Why: run records, prompts and results must not be one ``git add -A`` away from a
    client repo, and this must work whatever the repo's own ``.gitignore`` says.
    What: creates the directory and ``.gitignore`` (just ``*``: it matches the file itself,
    and git still honours an ignored ``.gitignore``) if the file is absent, atomically
    (temp file, then ``os.link`` which refuses to replace). An existing file, even a
    user-edited one, is never touched. Never raises; returns True only when this call
    created the file.
    Test: tests/test_state_gitignore.py (fresh, existing untouched, real ``git status``).
    """
    target = state_dir / ".gitignore"
    tmp = state_dir / f".gitignore.{os.getpid()}.tmp"
    try:
        state_dir.mkdir(parents=True, exist_ok=True)
        if target.exists() or target.is_symlink():
            return False
        tmp.write_text(GITIGNORE_CONTENT, encoding="utf-8")
        try:
            os.link(tmp, target)
        except FileExistsError:
            return False
        except OSError:
            if target.exists():
                return False
            os.replace(tmp, target)  # filesystem without hard links
        return True
    except OSError:
        logger.warning("Could not create %s", target, exc_info=True)
        return False
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
