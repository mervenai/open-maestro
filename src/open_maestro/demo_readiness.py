"""Pre-demo readiness gate for ``demo-002`` (Pre-demo V4, MAE-320, X-PV-4).

Why: in all three M3RFP projects clients tested deployed demo builds while
``qa-integration`` was still ``not_started``. Before ``demo-002`` marks a build
ready for a client, the smoke report must pass on the current commit and the
UI-conformance map must be green on its current bytes (or not applicable).
A lead may waive the gate for an early look, which records a Pre-QA waiver so
``demo-003`` stamps the build "Pre-QA demo — not UAT-tested".
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from open_maestro.fsutil import atomic_write_text
from open_maestro.project_state import STATE_DIRNAME, ensure_state_gitignore
from open_maestro.review.gate import GateLedger

WAIVERS_PATH = Path(STATE_DIRNAME) / "demo-waivers.yaml"
_NO_SCREENS = "Not applicable: no screens"
_COUNT_RE = re.compile(r"\b(passed|failed|failures|failing)\b\s*[:=]?\s*(\d+)", re.IGNORECASE)
_SHA_RE = re.compile(r"\b[0-9a-f]{40}\b")


@dataclass(frozen=True)
class ReadinessReport:
    ready: bool
    waived_reason: str | None
    problems: tuple[str, ...]
    open_risks: tuple[str, ...] = ()

    @property
    def proceeds(self) -> bool:
        return self.ready or self.waived_reason is not None

    @property
    def pre_qa(self) -> bool:
        return not self.ready and self.waived_reason is not None

    def format(self, epic_id: str) -> str:
        if self.ready:
            return f"demo-readiness {epic_id}: READY (smoke + UI conformance green)"
        if self.waived_reason is not None:
            return (
                f"demo-readiness {epic_id}: Pre-QA demo — not UAT-tested "
                f"(waiver: {self.waived_reason})\n"
                + "\n".join(f"WAIVED: {p}" for p in self.problems)
            )
        lines = [f"demo-readiness {epic_id}: BLOCKED"]
        lines.extend(f"  - {p}" for p in self.problems)
        lines.append(
            "Run the smoke + conformance steps, or record an operator waiver with: "
            f'maestro --demo-readiness {epic_id} --waive "<reason>"'
        )
        return "\n".join(lines)


def _head_sha(project: Path) -> str | None:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=project,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return out.stdout.strip() if out.returncode == 0 else None


def smoke_problems(project: Path, epic_id: str) -> list[str]:
    report = project / "docs" / "qa" / f"{epic_id}-smoke-report.md"
    if not report.is_file():
        return [f"smoke report missing: {report.relative_to(project)}"]
    text = report.read_text(encoding="utf-8")
    problems: list[str] = []
    counts = [(m.group(1).lower(), int(m.group(2))) for m in _COUNT_RE.finditer(text)]
    if any(n > 0 for key, n in counts if key != "passed"):
        problems.append(f"smoke report has failing tests: {report.relative_to(project)}")
    if not any(key == "passed" and n > 0 for key, n in counts):
        problems.append(
            f"smoke report records no passed smoke tests: {report.relative_to(project)}"
        )
    head = _head_sha(project)
    if head is not None:
        shas = _SHA_RE.findall(text)
        if head not in shas and not any(head.startswith(s) and len(s) >= 7 for s in shas):
            problems.append(
                f"smoke report commit {shas[0][:7] if shas else '(none recorded)'} "
                f"does not match current HEAD {head[:7]}"
            )
    return problems


def ui_conformance_problems(project: Path, epic_id: str) -> list[str]:
    doc = project / "docs" / f"ui-conformance-{epic_id}.md"
    if not doc.is_file():
        return [f"UI conformance map missing: {doc.relative_to(project)}"]
    if _NO_SCREENS in doc.read_text(encoding="utf-8"):
        return []
    problems = GateLedger().for_project(project).check(doc, profile="ui-conformance")
    if problems:
        return [f"UI conformance not green on current bytes ({'; '.join(problems[:3])})"]
    return problems


def load_waivers(project: Path) -> dict[str, Any]:
    path = project / WAIVERS_PATH
    if not path.is_file():
        return {}
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    return raw if isinstance(raw, dict) else {}


def waive_demo_readiness(project: Path, epic_id: str, reason: str) -> Path:
    reason = reason.strip()
    if not reason:
        raise ValueError("a waiver requires a non-empty reason")
    ensure_state_gitignore(project / STATE_DIRNAME)
    waivers = load_waivers(project)
    waivers[epic_id] = {
        "reason": reason,
        "commit": _head_sha(project) or "",
        "at": datetime.now(UTC).isoformat(),
    }
    path = project / WAIVERS_PATH
    atomic_write_text(path, yaml.safe_dump(waivers, sort_keys=True))
    return path


def _open_risks(project: Path) -> tuple[str, ...]:
    from open_maestro.verification import DEFAULT_LEDGER_PATH, LedgerError, load_ledger

    try:
        ledger = load_ledger(project / DEFAULT_LEDGER_PATH)
    except LedgerError:
        return ()
    return tuple(
        f"{i.id} ({i.severity}, {i.status})" for i in ledger.items if i.status != "verified"
    )


def check_demo_readiness(project: Path, epic_id: str) -> ReadinessReport:
    problems = tuple(
        [*smoke_problems(project, epic_id), *ui_conformance_problems(project, epic_id)]
    )
    waiver = load_waivers(project).get(epic_id)
    waived_reason = waiver.get("reason") if isinstance(waiver, dict) else None
    open_risks = _open_risks(project) if (problems or waived_reason) else ()
    return ReadinessReport(
        ready=not problems,
        waived_reason=waived_reason,
        problems=problems,
        open_risks=open_risks,
    )
