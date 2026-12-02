"""Which engineer fills a fallback chain's "engineer" slot (MAE-208, MAE-233).

The keyword template (research -> engineer -> qa) used to take the registry's
first ``role: engineer`` agent, which in the qa-003 UAT was
``visual-basic-engineer`` for a Python project (D-9). Now a language-specific
engineer (``python-engineer``, ``php-engineer``, ...) is eligible only when the
project has that language's source files or the task names the language; the
choice is ranked by ``AgentRegistry.select(task)``, then the project's dominant
language, then the generic ``engineer``.
"""

from __future__ import annotations

import os
import re
from collections import Counter
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from open_maestro.agents.definition import AgentDefinition
    from open_maestro.agents.registry import AgentRegistry

ENGINEER_ROLE = "engineer"
GENERIC_ENGINEER = "engineer"

# Agent-id language prefix -> source extensions and words that name it in a task.
LANGUAGES: dict[str, tuple[frozenset[str], tuple[str, ...]]] = {
    "python": (frozenset({".py", ".pyi"}), ("python", "django", "fastapi", "flask")),
    "typescript": (frozenset({".ts", ".tsx"}), ("typescript",)),
    "javascript": (frozenset({".js", ".jsx", ".mjs", ".cjs"}), ("javascript", "node.js")),
    # Not the bare verb ("react to events"): only phrases that name the library.
    "react": (frozenset({".jsx", ".tsx"}), ("reactjs", "react.js", "react app", "react ui")),
    "nextjs": (frozenset(), ("next.js", "nextjs")),
    "nestjs": (frozenset(), ("nestjs",)),
    "svelte": (frozenset({".svelte"}), ("svelte",)),
    "golang": (frozenset({".go"}), ("golang", "go service", "go module")),
    "rust": (frozenset({".rs"}), ("rust",)),
    "java": (frozenset({".java"}), ("java", "spring boot")),
    "ruby": (frozenset({".rb"}), ("ruby", "ruby on rails")),
    "php": (frozenset({".php"}), ("php", "laravel")),
    "dart": (frozenset({".dart"}), ("dart", "flutter")),
    "phoenix": (frozenset({".ex", ".exs"}), ("elixir", "phoenix")),
    "tauri": (frozenset(), ("tauri",)),
    "visual-basic": (frozenset({".vb", ".vbs", ".bas", ".frm", ".cls"}), ("visual basic", "vba")),
}
_SKIP_DIRS = frozenset(
    {".git", ".hg", ".svn", "node_modules", ".venv", "venv", "env", "__pycache__", ".idea"}
    | {".vscode", "dist", "build", ".next", "target", "bin", "obj", ".cache", "vendor"}
    | {".open-maestro", ".mypy_cache", ".pytest_cache", ".ruff_cache", "site-packages"}
)
_MAX_FILES = 5000


def project_languages(root: Path, max_files: int = _MAX_FILES) -> list[str]:
    """Why: the fallback engineer must match the code actually in the project.
    What: language keys (see ``LANGUAGES``) found under *root*, most files first;
    dependency/build dirs are skipped and at most *max_files* files are looked at.
    Test: a tree with three .py files and one .php -> ["python", "php"].
    """
    by_ext: dict[str, list[str]] = {}
    for lang, (exts, _words) in LANGUAGES.items():
        for ext in exts:
            by_ext.setdefault(ext, []).append(lang)
    counts: Counter[str] = Counter()
    seen = 0
    for _dir, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in _SKIP_DIRS]
        for name in files:
            seen += 1
            for lang in by_ext.get(Path(name).suffix.lower(), ()):
                counts[lang] += 1
            if seen >= max_files:
                return [lang for lang, _ in counts.most_common()]
    return [lang for lang, _ in counts.most_common()]


def _language_of(agent: AgentDefinition) -> str | None:
    """Why/What: the language an engineer is specific to, from its id prefix; None
    for the generic engineer and non-language specialities (data-, prompt-, ...).
    Test: python-engineer -> "python"; visual-basic-engineer -> "visual-basic"."""
    prefix = agent.id.removesuffix("-engineer")
    return prefix if prefix != agent.id and prefix in LANGUAGES else None


def _named_in(task: str, lang: str) -> bool:
    """Why/What: True when *task* names *lang* as a word (e.g. "PHP", "Visual Basic").
    Test: _named_in("fix the PHP webhook", "php") is True; ("graphql", "php") False."""
    lowered = task.lower()
    return any(re.search(rf"\b{re.escape(word)}\b", lowered) for word in LANGUAGES[lang][1])


def pick_engineer(registry: AgentRegistry, task: str, root: Path) -> AgentDefinition | None:
    """Why: MAE-208 (D-9): registry order put ``visual-basic-engineer`` on Python work.
    What: among ``role: engineer`` agents eligible for the project (language-specific
    ones only for a detected or task-named language), the first that
    ``registry.select(task)`` ranks for a language the task names, else one
    for the project's dominant language, else the generic ``engineer``, else the
    best-ranked eligible one; None when the registry has no engineer.
    Test: tests/test_chain_planner_fallback.py (Python project -> python-engineer).
    """
    engineers = [a for a in registry.list() if a.role.lower() == ENGINEER_ROLE]
    if not engineers:
        return None
    ranked = [a for a in registry.select(task) if a.role.lower() == ENGINEER_ROLE]
    ranked += [a for a in engineers if a not in ranked]
    detected = project_languages(root)
    named = [lang for lang in LANGUAGES if _named_in(task, lang)]
    eligible = [a for a in ranked if _language_of(a) in (None, *detected, *named)]
    for lang in (*named, *detected):
        match = next((a for a in eligible if _language_of(a) == lang), None)
        if match is not None:
            return match
    generic = next((a for a in eligible if a.id == GENERIC_ENGINEER), None)
    return generic or (eligible[0] if eligible else None)
