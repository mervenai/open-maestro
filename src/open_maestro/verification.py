"""Verification ledger for intake/design "verify X" risks (Pre-demo V1, MAE-317).

Why: PMS row 10 (partial save) was flagged at intake, specified in the
blueprint, and never became a build task or test. The ledger makes every
"verify X" flag a machine-checked row: each one names a build task in a plan
file and a verification test whose file (and optional case) exists on disk.
Agents write ``docs/intake/verification-ledger.yaml`` with ordinary file tools;
nothing here ever writes under ``.open-maestro/`` (MAE-234).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

DEFAULT_LEDGER_PATH = Path("docs/intake/verification-ledger.yaml")
CATEGORIES = frozenset({"transaction", "timezone", "state-sync", "perf", "contract", "ui", "other"})
STATUSES = frozenset({"planned", "in_progress", "verified", "waived"})
SEVERITIES = frozenset({"high", "medium", "low"})
_SKIP_DIRS = frozenset(
    {".git", "node_modules", ".venv", "venv", "dist", "__pycache__", ".pytest_cache"}
)
_TEST_ROOTS = ("tests", "ui", "src", "e2e")


class LedgerError(ValueError):
    """Raised when the ledger file is missing or fails schema validation."""


class VerificationItem(BaseModel):
    """One verify-X risk. Extra keys are refused so typos never drop a check."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    id: str = Field(pattern=r"^V-[0-9]+$")
    statement: str = Field(min_length=1)
    category: str = "other"
    severity: str = "medium"
    source: str = ""
    task: str = ""
    test: str = ""
    status: str = "planned"
    waiver_reason: str = ""

    @field_validator("category")
    @classmethod
    def _known_category(cls, value: str) -> str:
        if value not in CATEGORIES:
            raise ValueError(f"unknown category {value!r}; expected one of {sorted(CATEGORIES)}")
        return value

    @field_validator("severity")
    @classmethod
    def _known_severity(cls, value: str) -> str:
        if value not in SEVERITIES:
            raise ValueError(f"unknown severity {value!r}; expected one of {sorted(SEVERITIES)}")
        return value

    @field_validator("status")
    @classmethod
    def _known_status(cls, value: str) -> str:
        if value not in STATUSES:
            raise ValueError(f"unknown status {value!r}; expected one of {sorted(STATUSES)}")
        return value


class VerificationLedger(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = 1
    items: list[VerificationItem] = Field(default_factory=list)


@dataclass(frozen=True)
class ValidationReport:
    errors: tuple[str, ...]
    waived: tuple[str, ...] = ()
    count: int = 0
    notes: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors

    def format(self) -> str:
        lines = [f"ERROR: {e}" for e in self.errors]
        for note in self.waived:
            lines.append(f"WAIVED: {note}")
        status = "OK" if self.ok else f"{len(self.errors)} error(s)"
        summary = f"verification ledger: {self.count} item(s), {len(self.waived)} waived"
        lines.append(f"{summary} — {status}")
        return "\n".join(lines)


def load_ledger(path: Path) -> VerificationLedger:
    """Load and validate *path*; raise ``LedgerError`` on any problem."""
    if not path.is_file():
        raise LedgerError(f"verification ledger not found: {path}")
    try:
        raw: Any = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise LedgerError(f"cannot read {path}: {exc}") from exc
    if not isinstance(raw, dict):
        raise LedgerError(f"{path}: expected a YAML mapping with 'items'")
    try:
        return VerificationLedger.model_validate(raw)
    except ValidationError as exc:
        raise LedgerError(f"{path}: {exc}") from exc


def dump_ledger(ledger: VerificationLedger) -> str:
    """Render *ledger* as deterministic YAML (used by tests and tooling)."""
    return yaml.safe_dump(ledger.model_dump(), sort_keys=False, allow_unicode=True)


def _plan_files(project: Path) -> list[Path]:
    docs = project / "docs"
    if not docs.is_dir():
        return []
    seen: dict[Path, None] = {}
    for pattern in ("build-plan*.md", "build-plan-bundles-*.md", "maestro-user-stories.csv"):
        for path in sorted(docs.glob(pattern)):
            if path.is_file():
                seen[path] = None
    return list(seen)


def _fragment_present(text: str, fragment: str) -> bool:
    frag = fragment.strip()
    if not frag:
        return True
    if frag in text:
        return True
    # Markdown headings / table cells often wrap the id in backticks or links.
    return re.search(rf"(?<![\w.-]){re.escape(frag)}(?![\w.-])", text) is not None


def _resolve_task(project: Path, task: str) -> str | None:
    """Return an error string, or None when *task* resolves to a plan file (+ fragment)."""
    task = task.strip("` ").strip()
    if not task:
        return "no build task"
    ref, sep, fragment = task.partition("#")
    ref = ref.strip()
    frag = fragment.strip()
    if not sep and "::" in task:
        ref, _, frag = task.partition("::")
        ref, frag = ref.strip(), frag.strip()

    candidates: list[Path] = []
    if "/" in ref or "." in ref:
        for base in (project, project / "docs"):
            p = (base / ref).resolve()
            if p.is_file() and p.is_relative_to(project.resolve()):
                candidates.append(p)
        if not candidates:
            return f"task file not found: {ref}"
    else:
        plans = _plan_files(project)
        for p in plans:
            if ref in p.read_text(encoding="utf-8"):
                candidates.append(p)
        if not candidates:
            return f"task id {ref!r} not found in any build plan or story file"
        return None

    for p in candidates:
        text = p.read_text(encoding="utf-8")
        if _fragment_present(text, frag):
            return None
    return f"task anchor #{frag} not found in {ref}"


def _find_test_file(project: Path, rel: str) -> Path | None:
    rel = rel.strip()
    direct = (project / rel).resolve()
    if direct.is_file() and direct.is_relative_to(project.resolve()):
        return direct
    if "/" in rel:
        return None
    matches: list[Path] = []
    for root in _TEST_ROOTS:
        base = project / root
        if not base.is_dir():
            continue
        for p in base.rglob(rel):
            if any(part in _SKIP_DIRS for part in p.parts):
                continue
            if p.is_file():
                matches.append(p)
    return matches[0] if len(matches) == 1 else None


def _resolve_test(project: Path, test: str) -> str | None:
    """Return an error string, or None when the test file (and case) exists."""
    test = test.strip("` ").strip()
    if not test:
        return "no verification test"
    rel, sep, case = test.partition("::")
    path = _find_test_file(project, rel)
    if path is None:
        return f"test file not found: {rel}"
    case = case.strip().strip('"').strip("'")
    if sep and case:
        if case not in path.read_text(encoding="utf-8"):
            return f"test case {case!r} not found in {rel}"
    return None


def validate_ledger(project: Path, ledger: VerificationLedger) -> ValidationReport:
    """Check every item for duplicate ids, waived rows, and task/test existence."""
    project = project.resolve()
    errors: list[str] = []
    waived: list[str] = []
    seen: set[str] = set()
    for item in ledger.items:
        if item.id in seen:
            errors.append(f"{item.id}: duplicate id")
            continue
        seen.add(item.id)
        if item.status == "waived":
            if not item.waiver_reason:
                errors.append(f"{item.id}: waived without a waiver_reason")
            else:
                waived.append(f"{item.id}: {item.waiver_reason}")
            continue
        if (problem := _resolve_task(project, item.task)) is not None:
            errors.append(f"{item.id}: {problem}")
        if (problem := _resolve_test(project, item.test)) is not None:
            errors.append(f"{item.id}: {problem}")
    return ValidationReport(tuple(errors), tuple(waived), len(ledger.items))
