"""Milestone discovery for a project directory (what ``--discover-milestones`` does)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from open_maestro.milestones.detector import MilestoneDetector, summarize_suggestions
from open_maestro.milestones.models import MilestonePlan
from open_maestro.milestones.store import MilestoneStore
from open_maestro.project_state import ensure_state_gitignore


@dataclass
class DiscoveryReport:
    """Result of one discovery run.

    Why: the CLI prints it and the console init API returns it; both need the same data.
    What: the loaded (or freshly created) plan and ``summarize_suggestions`` output.
    Test: tests/test_discover_milestones.py and tests/test_project_init.py.
    """

    plan: MilestonePlan
    summary: dict[str, Any]


def discover_milestones(project_path: Path) -> DiscoveryReport:
    """Why: one reusable implementation of ``maestro --discover-milestones``.
    What: loads the plan (creating the default template if absent), detects artifact-based
    status suggestions without applying them, and returns both. Ensures
    ``.open-maestro/.gitignore`` exists (MAE-168).
    Test: fresh dir -> plan file exists and ``summary["suggestions"]`` is non-empty.
    """
    store = MilestoneStore(project_path)
    plan = store.load()
    ensure_state_gitignore(store.open_maestro_dir)  # also covers a plan created before MAE-168
    suggestions = MilestoneDetector(project_path).detect(plan)
    return DiscoveryReport(plan=plan, summary=summarize_suggestions(suggestions))


def format_discovery_report(report: DiscoveryReport) -> str:
    """Why: keep the CLI output byte-identical across the refactor.
    What: the text ``--discover-milestones`` prints (without the trailing newline).
    Test: tests/test_discover_milestones.py pins the header, row format and idempotence.
    """
    plan = report.plan
    lines = [
        f"Project: {plan.project_id}",
        f"Overall completion: {plan.summary.overall_completion}%",
        "\nDetected milestone suggestions:",
    ]
    for s in report.summary["suggestions"]:
        lines.append(
            f"  {s['epic_id']}/{s['milestone_id']}: {s['suggested_status']} "
            f"(confidence {s['confidence']}) — {s['reason']}"
        )
        lines.extend(f"    missing: {missing}" for missing in s["missing_required"])
    return "\n".join(lines)
