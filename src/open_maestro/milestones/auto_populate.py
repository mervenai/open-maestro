"""Auto-populate work epics and a local dashboard after Intake & Discovery.

Why: Once the project process milestone ``intake-discovery`` is complete, the
project is ready to be broken into feature epics. Rather than requiring a
manual migration, this module scans the intake epic breakdown document and
creates the corresponding work epics with the standard lifecycle milestones.
What: ``maybe_populate_work_epics()`` and ``maybe_export_dashboard()`` are
called by ``MilestoneStore.update()`` whenever a milestone status changes,
unless the caller passes ``auto_populate=False``, as the console API does
(MAE-205: completing a milestone there has no discovery side effects).
Test: Mark ``intake-discovery`` complete in a single-epic project that contains
``docs/intake/epics.md``; work epics and ``dashboard.html`` appear.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime
from pathlib import Path

from open_maestro.milestones.dashboard import export_dashboard_html
from open_maestro.milestones.models import Epic, Milestone, MilestonePlan, MilestoneStatus

logger = logging.getLogger(__name__)


# Standard process milestone IDs/names and weights used for every work epic.
_STANDARD_MILESTONES: list[tuple[tuple[str, str], int]] = [
    (("intake-discovery", "Intake & Discovery"), 10),
    (("execution-planning", "Execution Planning"), 10),
    (("design-blueprint", "Design Blueprint"), 15),
    (("build-planning", "Build Planning"), 10),
    (("implementation", "Implementation"), 30),
    (("qa-integration", "QA & Integration"), 15),
    (("demo-delivery", "Demo & Delivery"), 5),
    (("retrospective-findings", "Retrospective & Findings"), 5),
]


def _slugify(name: str) -> str:
    """Return a kebab-case slug suitable for an epic ID."""
    slug = re.sub(r"[^a-z0-9_-]+", "-", name.lower()).strip("-")
    # Collapse repeated hyphens.
    slug = re.sub(r"-+", "-", slug)
    return slug or "epic"


def _find_intake_epics_doc(project_path: Path) -> Path | None:
    """Locate the epic breakdown document produced during Intake & Discovery."""
    candidates = [
        project_path / "docs" / "intake" / "epics.md",
        project_path / "docs" / "epics.md",
        project_path / "epics.md",
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return None


def _find_synthesis_docs(project_path: Path) -> list[Path]:
    """Find intake synthesis documents that can seed an epic breakdown."""
    candidates = [
        project_path / "docs" / "intake" / "synthesis-*.md",
        project_path / "docs" / "intake" / "synthesis.md",
        project_path / "docs" / "synthesis-*.md",
        project_path / "docs" / "synthesis.md",
    ]
    found: set[Path] = set()
    for candidate in candidates:
        if "*" in str(candidate):
            found.update(project_path.glob(str(candidate.relative_to(project_path))))
        elif candidate.exists():
            found.add(candidate)
    return sorted(found, key=lambda p: p.stat().st_mtime, reverse=True)


def _clean_epic_name(raw: str) -> str:
    """Turn a scope bullet into a short epic title."""
    stripped = raw.strip()
    # If the bullet has an emphasized name (common in PRDs), use it directly.
    bold_match = re.search(r"\*\*(.+?)\*\*", stripped)
    if bold_match:
        name = bold_match.group(1).strip().strip('"')
        if name:
            return name[0].upper() + name[1:]

    # Fall back to cleaning the full bullet line.
    text = re.sub(r"^\s*[-*]\s+", "", stripped)
    text = text.replace("**", "")
    # Remove parenthetical references like (FR-05..FR-12), (FR-14/15).
    text = re.sub(r"\s*\([^)]*\)\s*", " ", text)
    # Take the first clause before a delimiter.
    for delimiter in (":", ";", ".", "—", "–", "-"):
        if delimiter in text:
            text = text.split(delimiter, 1)[0]
            break
    # Trim trailing list punctuation and lower-order detail.
    text = re.sub(r"\s*,.*$", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return ""
    text = text.rstrip(".")
    return text[0].upper() + text[1:]


# A section that explicitly lists epics: "## Epics", "## Proposed epics",
# "## Workstreams", "## Epics (in scope)", "## In-scope epics" ... A section
# that *leads* with scope, constraints or risks, or names out-of-scope work /
# non-goals, never qualifies (MAE-205: "Scope IN / OUT" bold paragraphs became
# the epics "Constraints" and "Not mentioned != excluded").
_EPIC_SECTION_RE = re.compile(
    r"^(?:\d+[.)]?\s*)?(?:[\w-]+\s+){0,3}(?:epics?|workstreams?)\b", re.IGNORECASE
)
_NOT_EPIC_SECTION_RE = re.compile(
    r"^(?:\d+[.)]?\s*)?(?:scope|constraints?|risks?|non-goals?)\b"
    r"|\bout[\s-]+of[\s-]+scope\b|\bnon-goals?\b",
    re.IGNORECASE,
)
# A sub-heading inside an epics section naming any of these is not an epic.
_NOT_EPIC_HEADING_RE = re.compile(
    r"\b(?:scope|constraints?|risks?|non-goals?|out of|assumptions?|open questions?)\b",
    re.IGNORECASE,
)
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
_TOP_BULLET_RE = re.compile(r"^(?:[-*+]|\d+[.)])\s+")
_EPIC_ID_PREFIX_RE = re.compile(r"^(?:CE|E)-?\d+\s*[\u2014\u2013:\-]\s*", re.IGNORECASE)


def _heading_title(raw: str) -> str:
    """Why/What: a sub-heading's epic title: bold markers, an ``E1 -``-style
    id prefix and a trailing colon removed. Test: "**E2 - Reports**:" -> "Reports"."""
    text = raw.replace("**", "").strip().rstrip(":").strip()
    return _EPIC_ID_PREFIX_RE.sub("", text).strip()


def _extract_section_epics(text: str) -> list[str]:
    """Extract candidate epic titles from an explicit Epics/Workstreams section.

    Why: the old scope-section scrape turned "Scope IN / OUT" paragraphs into
    work epics (UAT qa-003, D-5); only a section that names epics may.
    What: under a heading such as ``## Epics``, ``## 4. Proposed epics``,
    ``## Epic breakdown``, ``## Epics (in scope)`` or ``## Workstreams`` (not
    one leading with scope, constraints or risks, nor one naming out-of-scope
    work; until the next heading of the same or a higher level), each
    sub-heading exactly one level down that does not name scope, constraints,
    risks, assumptions or open questions is a candidate; top-level bullets
    count only before the first sub-heading (after it they are details).
    Prose, bold paragraphs and tables never count. Returns [] when there is
    no such section.
    Test: a synthesis with only "## Scope IN / OUT" -> []; "## Workstreams"
    with bullets "- Data import", "- Reporting" -> ["Data import", "Reporting"].
    """
    in_section = False
    section_level = 0
    seen_sub_heading = False
    candidates: list[str] = []
    for line in text.splitlines():
        heading = _HEADING_RE.match(line.strip())
        if heading:
            level = len(heading.group(1))
            title = heading.group(2).replace("**", "").strip()
            if in_section and level <= section_level:
                in_section = False
            if not in_section:
                if _EPIC_SECTION_RE.match(title) and not _NOT_EPIC_SECTION_RE.search(title):
                    in_section, section_level, seen_sub_heading = True, level, False
                continue
            seen_sub_heading = True
            if level != section_level + 1 or _NOT_EPIC_HEADING_RE.search(title):
                continue  # a deeper detail heading, or "### Constraints"
            name = _heading_title(title)
        elif in_section and not seen_sub_heading and _TOP_BULLET_RE.match(line):
            name = _clean_epic_name(_TOP_BULLET_RE.sub("", line))
        else:
            continue
        if name and len(name) > 3:
            candidates.append(name)
    return candidates


def maybe_create_epics_doc(
    plan: MilestonePlan,
    project_path: str | Path,
) -> Path | None:
    """Generate ``docs/intake/epics.md`` after Intake & Discovery if it is missing.

    The document is synthesized from the intake synthesis's explicit Epics /
    Workstreams section (never its scope or constraints). If no epics can be
    extracted, a small set of generic software-consulting epics is written so
    the project still has a working breakdown. Only callers that opt in run
    this (``MilestoneStore.update(auto_populate=True)``: the REPL); the console
    never does (MAE-205).
    """
    if len(plan.epics) != 1:
        return None

    process_epic = plan.epics[0]
    intake = process_epic.get_milestone("intake-discovery")
    if intake is None or intake.status != MilestoneStatus.COMPLETED:
        return None

    project_path = Path(project_path)
    target = _find_intake_epics_doc(project_path)
    if target is not None:
        return None

    synthesis_paths = _find_synthesis_docs(project_path)
    candidates: list[str] = []
    for doc_path in synthesis_paths:
        try:
            candidates = _extract_section_epics(doc_path.read_text(encoding="utf-8"))
        except Exception as exc:
            logger.debug("Could not read synthesis %s: %s", doc_path, exc)
            continue
        if candidates:
            break

    if not candidates:
        candidates = [
            "Requirements & Scope",
            "Design & Architecture",
            "Core Implementation",
            "Integration & QA",
            "Deployment & Handoff",
        ]

    today = datetime.now().strftime("%Y-%m-%d")
    lines = [
        "# Feature Epics",
        "",
        f"**Date:** {today}",
        "**Source:** Intake & Discovery synthesis (auto-generated)",
        "",
        "These work epics were created automatically after Intake & Discovery was completed.",
        "Edit the list as the project scope changes.",
        "",
    ]
    for idx, name in enumerate(candidates, start=1):
        lines.append(f"### E{idx} — {name}")
        lines.append("")

    target = project_path / "docs" / "intake" / "epics.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(lines), encoding="utf-8")
    logger.info("Created %s with %d epic(s)", target, len(candidates))
    return target


def _parse_epics(doc_path: Path) -> list[tuple[str, str, str]]:
    """Parse epic prefix/number/name triples from an epic breakdown markdown file.

    Supports two common formats, in document order:
      - Table rows: ``| E1 | Epic Name | ... |`` or ``| CE-1 | Epic Name | ... |``
      - Headings:   ``### E1 — Epic Name``  or  ``### CE-1 — Epic Name``

    Returns ``(prefix, number, name)`` where prefix is the lowercase epic
    prefix (``"e"`` or ``"ce"``), so callers can build epic ids like
    ``e1-audit-capture`` or ``ce1-data-foundation``.
    """
    text = doc_path.read_text(encoding="utf-8")
    found: list[tuple[int, str, str, str]] = []

    heading_pattern = re.compile(
        r"^#{2,6}\s*(?:\*\*)?(CE|E)-?(\d+)(?:\*\*)?\s*[—–\-]\s*(.+?)\s*$",
        re.IGNORECASE,
    )
    table_pattern = re.compile(
        r"\|\s*(?:\*\*)?(CE|E)-?(\d+)(?:\*\*)?\s*\|\s*(?:\*\*)?([^|]+?)(?:\*\*)?\s*\|",
        re.IGNORECASE,
    )

    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        stripped = raw_line.strip()
        match = heading_pattern.match(stripped)
        if match:
            found.append((line_no, match.group(1), match.group(2), match.group(3).strip()))
            continue
        if stripped.startswith("|"):
            match = table_pattern.search(stripped)
            if match:
                found.append((line_no, match.group(1), match.group(2), match.group(3).strip()))

    # Deduplicate by epic prefix+number while preserving first-seen document order.
    seen: set[str] = set()
    result: list[tuple[str, str, str]] = []
    for _, prefix, number, name in sorted(found, key=lambda item: item[0]):
        key = f"{prefix.upper()}{number}"
        if key in seen:
            continue
        if not name or name.lower() == "epic":
            continue
        seen.add(key)
        result.append((prefix.lower(), number, name))
    return result


# Project-wide phases that run once on the default track. Work-epic copies are
# scaffolded as SKIPPED (satisfied by reference) and can be reactivated per
# epic with `/track <epic-id>/<milestone-id> in_progress` when the epic has
# genuine epic-level work (e.g. an epic-specific external dependency gate).
_SKIP_BY_DEFAULT = {"intake-discovery", "execution-planning"}

_SKIP_NOTES = {
    "intake-discovery": (
        "Satisfied by reference to the default track's Intake & Discovery. "
        "Reactivate for an epic-specific pass with: "
        "/track {epic_id}/intake-discovery in_progress"
    ),
    "execution-planning": (
        "Satisfied by reference to the default track's Execution Planning. "
        "Reactivate for an epic-specific pass with: "
        "/track {epic_id}/execution-planning in_progress"
    ),
}


def build_work_epic(
    epic_id: str,
    name: str,
    order: int,
    *,
    skip_intake: bool = True,
    notes: str = "",
) -> Epic:
    """Create a work epic with the standard 8 lifecycle milestones.

    Why: auto-population and ``mutations.add_epic`` must scaffold work epics
    identically, so the template lives in exactly one place.
    What: returns an ``Epic`` whose milestones are the 8 standard lifecycle
    milestones with orders 1..8. When ``skip_intake`` (the default), Intake &
    Discovery and Execution Planning are scaffolded as SKIPPED — they are
    project-wide phases executed on the default track; the work-epic copies
    exist only so an epic with real epic-level work can reactivate them (the
    milestone slot doubles as the parking spot for epic-specific gates such as
    an external dependency). Model validation (id regex, order >= 1) applies.
    Test: ``build_work_epic("e1-x", "X", 2)`` has 8 milestones, two SKIPPED;
    with ``skip_intake=False`` all are NOT_STARTED.
    """
    milestones: list[Milestone] = []
    for milestone_order, ((milestone_id, milestone_name), weight) in enumerate(
        _STANDARD_MILESTONES, start=1
    ):
        skipped = skip_intake and milestone_id in _SKIP_BY_DEFAULT
        milestones.append(
            Milestone(
                id=milestone_id,
                name=milestone_name,
                order=milestone_order,
                weight=weight,
                client_visible=True,
                status=MilestoneStatus.SKIPPED if skipped else MilestoneStatus.NOT_STARTED,
                notes=_SKIP_NOTES[milestone_id].format(epic_id=epic_id) if skipped else "",
            )
        )
    return Epic(
        id=epic_id,
        name=name,
        order=order,
        status=MilestoneStatus.NOT_STARTED,
        milestones=milestones,
        notes=notes,
    )


def _build_work_epic(order: int, prefix: str, number: str, name: str) -> Epic:
    """Build an auto-populated work epic, deriving its id from the epic doc.

    Why: epic-doc entries (``E1 — Name``) map to ids like ``e1-name``.
    What: slugifies ``name`` into ``<prefix><number>-<slug>`` and delegates to
    :func:`build_work_epic` with the project-wide phases skipped.
    Test: ``_build_work_epic(2, "ce", "1", "Data Foundation").id ==
    "ce1-data-foundation"``.
    """
    slug = _slugify(name)
    epic_id = f"{prefix}{number}-{slug}" if slug else f"{prefix}{number}"
    return build_work_epic(epic_id, name, order)


def maybe_populate_work_epics(
    plan: MilestonePlan,
    project_path: str | Path,
) -> tuple[bool, list[str]]:
    """Create work epics if Intake & Discovery is complete and only process exists.

    Returns ``(created, list_of_epic_names)``.
    """
    if len(plan.epics) != 1:
        return False, []

    process_epic = plan.epics[0]
    intake = process_epic.get_milestone("intake-discovery")
    if intake is None or intake.status != MilestoneStatus.COMPLETED:
        return False, []

    doc = _find_intake_epics_doc(Path(project_path))
    if doc is None:
        return False, []

    parsed = _parse_epics(doc)
    if not parsed:
        return False, []

    new_epics: list[Epic] = [process_epic]
    for idx, (prefix, number, name) in enumerate(parsed, start=2):
        new_epics.append(_build_work_epic(idx, prefix, number, name))

    plan.epics = new_epics
    return True, [name for _, _, name in parsed]


def maybe_export_dashboard(
    plan: MilestonePlan,
    project_path: str | Path,
) -> Path | None:
    """Write ``dashboard.html`` to the project root from the current plan."""
    try:
        html = export_dashboard_html(plan)
        target = Path(project_path) / "dashboard.html"
        target.write_text(html, encoding="utf-8")
        return target
    except Exception:
        return None
