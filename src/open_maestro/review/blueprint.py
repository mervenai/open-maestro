"""Blueprint-stage adversarial review: deep review + "resolve, don't list".

Wires the review personas and the gate ledger into the Design Blueprint
milestone.  A design artifact (``docs/blueprint*.md``, ``*contract*``,
``*spec*``) must pass the review profile before the milestone it belongs to
is marked complete — unless the user forces.

Discipline (skill-share m3-blueprint-review):

* **Admission bar.**  A finding enters the register only if it carries a
  failure scenario ("if not fixed: [input] -> [wrong or insecure result]")
  or touches security, tenant isolation, audit trust, or irreversible data.
  Everything else is a post-freeze backlog item, not a blocker.
* **"Resolve, don't list."**  From round 2 on, the review does not dump
  findings; it produces a *resolution pack* (decision table + patch) the
  blueprint owner applies.
* **Stop rule.**  Stop when every admitted item has a resolution or the
  one-round timebox ends.  "No open objection" is NOT a stop criterion.
"""

from __future__ import annotations

import fnmatch
import logging
import os
import re
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from open_maestro.review.gate import PROFILES, GateLedger
from open_maestro.review.persona_guard import (
    ToolGuard,
    in_excluded_state,
    persona_state_read_deny,
    persona_tool_guard,
    scrub_state_refs,
)
from open_maestro.review.personas import render
from open_maestro.review.sampling import (
    BLIND_READER,
    SAMPLES_KEY,
    blind_samples,
    combine_samples,
    sampled_report,
)
from open_maestro.review.staging import StagedReview, staged_review
from open_maestro.runtime.base import (
    COST_BASIS_KEY,
    MAX_TURNS_SUBTYPE,
    MODEL_TURNS,
    RESULT_SUBTYPE,
    TERMINAL_REASON,
    AgentConfig,
    AgentResult,
    AgentRuntime,
)

logger = logging.getLogger(__name__)

BLUEPRINT_PATTERNS: tuple[str, ...] = (
    "docs/blueprint*.md",
    "docs/*contract*.md",
    "docs/*spec*.md",
)

# Auto deep-review thresholds (MSTRO-123). The per-turn artifact-critic gate
# stays at its cheap 50-line tripwire; the 3-persona deep review is an order
# of magnitude more expensive, so it only fires when the change is
# milestone-significant. All knobs are env-tunable, mirroring the
# MAESTRO_ARTIFACT_* convention.
DEFAULT_DEEP_REVIEW_MIN_LINES = 150
DEEP_REVIEW_HEADER_LINES = 50  # version-marker window from the top of the file

# A changed line in the header region that looks like a deliberate version
# event (v3.1, "Version: 2.0", "supersedes ...") — not just any number pair.
VERSION_MARKER_RE = re.compile(r"(?i)(version\s*[:=]?\s*v?\d|\bv\d+\.\d|supersedes)")

# The gate profile every automatic consumer evaluates: what deep_review
# runs (``maestro --review``, the auto deep review) is what ``/complete``
# demands, so a CLI pass clears the milestone gate (MAE-140). The full
# "review" profile (adds noise triage and panel) stays available to callers
# that run those audits themselves.
GATE_PROFILE = "deep-review"
GATING_PERSONAS: tuple[str, ...] = tuple(PROFILES[GATE_PROFILE])

# Recorded when quote-context has nothing to compare the doc against.
NO_COMPANION_REASON = "no companion document"

SECURITY_MARKERS: tuple[str, ...] = (
    "security",
    "tenant isolation",
    "audit trust",
    "irreversible",
    "auth",
    "permission",
)

FAILURE_SCENARIO_RE = re.compile(r"if not fixed", re.IGNORECASE)


@dataclass
class FindingSummary:
    """Admission-bar accounting for one audit report."""

    total: int = 0
    admitted: int = 0
    backlog: int = 0
    admitted_evidence: list[str] = field(default_factory=list)

    @property
    def summary(self) -> str:
        return (
            f"findings: {self.total}, admitted to register: {self.admitted}, "
            f"post-freeze backlog: {self.backlog}"
        )


def find_blueprint_artifacts(project_path: str | Path) -> list[Path]:
    """Design artifacts under *project_path* that the review gate applies to."""
    root = Path(project_path)
    found: list[Path] = []
    for pattern in BLUEPRINT_PATTERNS:
        found.extend(p for p in root.glob(pattern) if p.is_file())
    return sorted(set(found))


def auto_review_enabled() -> bool:
    """Whether the auto deep-review may run (default on, MSTRO-123).

    Mirrors the ``MAESTRO_ARTIFACT_CRITIC`` kill-switch convention: set
    ``MAESTRO_DEEP_REVIEW=off`` (also "0", "false", "no") to disable the
    auto-invocation. The explicit ``maestro --review`` command and the
    ``/complete`` gate are unaffected.
    """
    flag = os.environ.get("MAESTRO_DEEP_REVIEW", "").strip().lower()
    return flag not in {"off", "0", "false", "no"}


def _deep_review_min_lines() -> int:
    """Effective volume threshold, honoring ``MAESTRO_DEEP_REVIEW_MIN_LINES``."""
    raw = os.environ.get("MAESTRO_DEEP_REVIEW_MIN_LINES", "").strip()
    if raw:
        try:
            return int(raw)
        except ValueError:
            logger.debug("deep review: bad MAESTRO_DEEP_REVIEW_MIN_LINES=%r", raw)
    return DEFAULT_DEEP_REVIEW_MIN_LINES


def _matches_blueprint_pattern(rel_path: str) -> bool:
    rel = rel_path.replace(os.sep, "/")
    return any(fnmatch.fnmatch(rel, pattern) for pattern in BLUEPRINT_PATTERNS)


def blueprint_milestone_in_progress(project_path: str | Path) -> bool:
    """Soft condition: some in-progress milestone owns blueprint artifacts.

    Auto-reviewing every project's docs edits would burn personas on
    projects that have no design milestone. Projects without a milestone
    plan still get reviewed (the plan may not exist yet — e.g. right after
    the first blueprint is drafted).
    """
    from open_maestro.milestones.models import MilestoneStatus
    from open_maestro.milestones.store import MilestoneNotInitialized, MilestoneStore

    root = Path(project_path)
    try:
        # Read only: a review must not write a default plan (MAE-148).
        plan = MilestoneStore(root).load(create_if_missing=False)
    except MilestoneNotInitialized:
        logger.debug("deep review: no milestone plan in %s; reviewing anyway", root)
        return True
    except Exception as exc:  # unreadable plan — do not suppress
        logger.debug("deep review: unreadable milestone plan (%s); reviewing anyway", exc)
        return True
    for epic in plan.epics:
        for milestone in epic.milestones:
            if milestone.status != MilestoneStatus.IN_PROGRESS:
                continue
            if any(_matches_blueprint_pattern(a.path) for a in milestone.artifacts):
                return True
    return False


def _git(root: Path, args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, timeout=30)


def _is_new_file(root: Path, rel: str) -> bool:
    """True when *rel* is not tracked at HEAD (created or still untracked)."""
    out = _git(root, ["cat-file", "-e", f"HEAD:{rel}"])
    if out.returncode == 0:
        return False
    # Non-git fallback (MSTRO-127): "new" = absent from the turn-start mtime
    # snapshot. Without a snapshot we cannot tell pre-existing files from
    # fresh ones, so treat everything as new rather than suppressing review.
    from open_maestro.orchestrator import critic as critic_mod

    if not critic_mod.in_git_repo(root):
        snap = critic_mod.mtime_snapshot(root)
        return True if snap is None else rel not in snap
    return True


def _untracked_blueprint_files(root: Path) -> list[str]:
    out = _git(root, ["ls-files", "--others", "--exclude-standard"])
    if out.returncode != 0:
        return _blueprint_files_new_since_snapshot(root)
    return [
        line.strip()
        for line in out.stdout.splitlines()
        if line.strip() and _matches_blueprint_pattern(line.strip())
    ]


def _blueprint_files_new_since_snapshot(root: Path) -> list[str]:
    """Non-git fallback (MSTRO-127): blueprint-pattern files absent from the
    critic gate's mtime snapshot — i.e. created since the turn-start
    baseline. Pre-existing files are handled as edits via their changed-line
    count, not as "new artifacts"."""
    from open_maestro.orchestrator import critic as critic_mod

    if critic_mod.in_git_repo(root):
        return []
    snap = critic_mod.mtime_snapshot(root)
    if snap is None:
        return []
    found = {
        str(p.relative_to(root))
        for pattern in BLUEPRINT_PATTERNS
        for p in root.glob(pattern)
        if p.is_file()
    }
    return sorted(found - set(snap))


def _version_marker_changed(root: Path, rel: str, before_ref: str | None) -> bool:
    """True when the diff touches a version-marker line in the header region."""
    commands = []
    if before_ref:
        commands.append(["diff", f"{before_ref}..HEAD", "--", rel])
    commands.append(["diff", "HEAD", "--", rel])
    for args in commands:
        out = _git(root, args)
        if out.returncode != 0:
            continue
        new_line = 0
        for line in out.stdout.splitlines():
            hunk = re.match(r"@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@", line)
            if hunk:
                new_line = int(hunk.group(1)) - 1
                continue
            if line.startswith("+") or line.startswith("-"):
                new_line += 1 if line.startswith("+") else 0
                if new_line <= DEEP_REVIEW_HEADER_LINES and VERSION_MARKER_RE.search(line[1:]):
                    return True
            elif not line.startswith("\\"):
                new_line += 1
    return False


def select_deep_review_targets(
    project_path: str | Path,
    changes: list[tuple[str, int]],
    before_ref: str | None = None,
) -> list[tuple[Path, str]]:
    """Blueprint artifacts changed this turn that warrant a deep review.

    *changes* is the raw [(path, changed-lines)] list for the turn (the
    same plumbing the critic gate uses). Returns [(doc, reason)] for docs
    that pass ALL of:

    * kill switch ``MAESTRO_DEEP_REVIEW`` not set to off,
    * an in-progress milestone owns blueprint artifacts (soft condition),
    * the gate ledger has no passing audit for the doc's *current* bytes,
    * and the change is significant: new artifact, >= threshold changed
      lines (``MAESTRO_DEEP_REVIEW_MIN_LINES``, default 150), or a
      version-marker change in the header region.
    """
    root = Path(project_path)
    if not auto_review_enabled():
        return []
    if not blueprint_milestone_in_progress(root):
        return []

    ledger = GateLedger().for_project(root)
    min_lines = _deep_review_min_lines()
    candidates: dict[str, int] = {}
    for rel, n in changes:
        if _matches_blueprint_pattern(rel):
            candidates[rel] = candidates.get(rel, 0) + n
    # Newly created artifacts are often untracked, so git diff misses them.
    for rel in _untracked_blueprint_files(root):
        candidates.setdefault(rel, 0)

    targets: list[tuple[Path, str]] = []
    for rel, n in sorted(candidates.items()):
        doc = root / rel
        if not doc.is_file():
            continue
        try:
            if not ledger.check(doc, profile=GATE_PROFILE):
                continue  # passing audit already recorded for these bytes
        except Exception as exc:
            logger.debug("deep review: ledger check failed for %s: %s", rel, exc)
        if _is_new_file(root, rel):
            reason = "new blueprint artifact"
        elif n >= min_lines:
            reason = f"{n} changed lines (>= {min_lines})"
        elif _version_marker_changed(root, rel, before_ref):
            reason = "version marker changed"
        else:
            continue
        targets.append((doc, reason))
    return targets


# A finding's first line: "N." / "N)" optionally under a markdown heading or
# bullet marker (MAE-248).
_FINDING_MARKER = r"^(?:#{1,6}[ \t]+|[-*][ \t]+)"
_FINDING_HEAD = r"(?:#{1,6}[ \t]+|[-*][ \t]+)?\d{1,2}[.)]\s"


def admission_summary(report_text: str) -> FindingSummary:
    """Apply the admission bar to a persona report.

    Findings are numbered-defect blocks ("1. ...", "2. ...") per the persona
    output contract, also when headed or bulleted ("### 1.", "## 1.",
    "- 1.": MAE-248, fidelity's headings counted 0).  A finding is admitted
    when it states a failure scenario or names a security/audit/irreversible
    concern.
    """
    summary = FindingSummary()
    blocks = re.split(rf"\n(?={_FINDING_HEAD})", report_text)
    findings = [b for b in blocks if re.match(_FINDING_HEAD, b.strip())]
    if not findings:  # persona found nothing — nothing to admit
        return summary
    for block in findings:
        summary.total += 1
        head = block[:600]
        if FAILURE_SCENARIO_RE.search(head) or any(m in head.lower() for m in SECURITY_MARKERS):
            summary.admitted += 1
            first_line = re.sub(_FINDING_MARKER, "", block.strip().splitlines()[0])
            summary.admitted_evidence.append(first_line[:120])
        else:
            summary.backlog += 1
    return summary


@dataclass
class DeepReviewResult:
    doc: Path
    persona_reports: dict[str, str] = field(default_factory=dict)
    persona_verdicts: dict[str, tuple[str, list[str]]] = field(default_factory=dict)
    admissions: dict[str, FindingSummary] = field(default_factory=dict)
    errors: dict[str, str] = field(default_factory=dict)
    # Personas not run because they do not apply to this doc -> reason.
    skipped: dict[str, str] = field(default_factory=dict)
    # Absolute paths of the persisted per-persona reports (empty when the
    # write failed or nothing ran). The gate ledger keeps only counts; these
    # files carry the quoted findings a later turn needs to act on.
    report_paths: dict[str, str] = field(default_factory=dict)
    # Per-persona usage (MAE-191 review): ``{"runtime", "model", "input",
    # "output", "cost", "is_error"}`` summed over the persona's attempts, so
    # the turn that triggered the review can count what the audit spent.
    # MAE-249: ``num_turns`` (latest attempt) and, after a turn-cap retry,
    # ``turn_cap_retry`` = ``{"num_turns": <capped attempt>, "max_turns": <retry budget>}``.
    # MAE-250: a sampled persona's row also has ``samples`` = per-sample
    # ``{"cost", "seconds"}``, and ``model_turns`` (MAE-251) on claude-cli.
    persona_usage: dict[str, dict[str, Any]] = field(default_factory=dict)
    # MAE-250: persona -> reconciliation note, when its samples disagreed.
    reconciliation: dict[str, str] = field(default_factory=dict)
    # MAE-158: the temp copy of the project the personas ran in (removed when
    # the review ends; kept here for debugging a run's paths).
    staged_root: str | None = None

    @property
    def passed(self) -> bool:
        return bool(self.persona_verdicts) and all(
            v[0] == "pass" for v in self.persona_verdicts.values()
        )

    def register_text(self) -> str:
        lines = [f"# Review register — {self.doc.name}", ""]
        for persona, (verdict, fails) in self.persona_verdicts.items():
            status = "PASS" if verdict == "pass" else f"FAIL ({'; '.join(fails)})"
            lines.append(f"## {persona}: {status}")
            if persona in self.reconciliation:
                lines.append(f"- {self.reconciliation[persona]}")
            adm = self.admissions.get(persona)
            if adm:
                lines.append(f"- {adm.summary}")
                for ev in adm.admitted_evidence:
                    lines.append(f"  - {ev}")
            path = self.report_paths.get(persona)
            if path:
                lines.append(f"- report: {path}")
            lines.append("")
        for persona, reason in self.skipped.items():
            lines.append(f"## {persona}: SKIPPED ({reason})")
            lines.append("")
        if self.errors:
            lines.append("## Errored personas")
            for persona, err in self.errors.items():
                lines.append(f"- {persona}: {err}")
        return "\n".join(lines)


# Personas get a real turn budget, not one: the prompts point at the
# artifact on disk and the citation personas (fidelity, quote-context) are
# multi-file auditors by design — fidelity opens 12+ cited files per its
# prompt. max_turns=1 cut CLI seats mid-tool-use with error_max_turns
# (MSTRO-135), and 4 still wasn't enough for a 56KB contract with ~25
# citations (num_turns=5 on the failed run). 12 covers read+verify+answer
# with headroom while still bounding a stuck agent. A seat that still hits
# the cap retries once at 2x budget on the same seat (see deep_review)
# instead of being recorded as errored.
PERSONA_MAX_TURNS = 12

# MAE-229 (qa-003 D-23): personas only read the document and the files it
# cites, so they run as read-only steps: no edits, no delegation to a Claude
# Code subagent, and (MAE-228) the runtime's read-only mode for shell writes.
PERSONA_BLOCKED_TOOLS: frozenset[str] = frozenset(
    {"Agent", "Task", "Edit", "Write", "MultiEdit", "NotebookEdit"}
)

# MAE-158: personas run in a staged copy of the project (``review.staging``)
# that has no ``.open-maestro/`` and no ``.git/``, so neither the gate ledger
# nor earlier persona reports are reachable by any tool on any runtime. They
# get no shell either: ``Read``, ``Grep`` and ``Glob`` only. What remains is
# defense in depth for the original project (``review.persona_guard``): deny
# rules on Claude seats, a tool guard on the others.
PERSONA_ALLOWED_TOOLS: tuple[str, ...] = ("Read", "Grep", "Glob")
# Runtimes that enforce the deny rules natively. A hooked call on claude-cli
# would hand the persona to claude-sdk whenever ``ANTHROPIC_API_KEY`` is set,
# moving it from the CLI's login to API billing.
_DENY_RULE_RUNTIMES = frozenset({"claude-cli"})


def _persona_config(
    model: str | None,
    max_turns: int,
    *,
    cwd: Path | None = None,
    project: Path | None = None,
) -> AgentConfig:
    """Why: MAE-229: persona calls ran with only ``--max-turns 12``, free to
    write or delegate. MAE-158: fidelity read the gate ledger and earlier
    persona reports mid-audit, through the shell as well as ``Read``.
    What: the persona's ``AgentConfig``: *model*, *max_turns*, ``cwd`` = the
    staged review root, ``allowed_tools`` and ``sealed_tools`` =
    ``Read``/``Grep``/``Glob`` (no ``Bash`` rule of any kind, no other
    built-in or MCP tool, no operator settings), ``PERSONA_BLOCKED_TOOLS`` plus ``Bash`` and
    the state deny rules (absolute ones for *project*) and
    ``permission_mode="read-only"``.
    Test: claude-cli argv for it has ``--permission-mode dontAsk``,
    ``--tools`` and ``--allowedTools`` ``Read,Grep,Glob`` and ``--disallowedTools`` with Agent,
    Bash, Edit, Task, Write and ``Read(.open-maestro/gates/**)``.
    """
    return AgentConfig(
        model=model,
        max_turns=max_turns,
        cwd=str(cwd) if cwd is not None else None,
        allowed_tools=list(PERSONA_ALLOWED_TOOLS),
        sealed_tools=PERSONA_ALLOWED_TOOLS,
        blocked_tools=set(PERSONA_BLOCKED_TOOLS) | {"Bash"} | set(persona_state_read_deny(project)),
        permission_mode="read-only",
    )


async def _run_persona(
    runtime: AgentRuntime,
    prompt: str,
    config: AgentConfig,
    guard: ToolGuard,
) -> Any:
    """Why: MAE-158: each seat gets the exclusion its runtime can enforce on
    top of the staged root.
    What: claude-cli runs as before (its deny rules hold); every other
    runtime runs with *guard* as its ``tool_guard``.
    Test: a seat named claude-cli sees ``run`` only; a ``fake`` seat sees
    ``run_with_hooks`` with a guard.
    """
    if getattr(runtime, "runtime_name", None) in _DENY_RULE_RUNTIMES:
        return await runtime.run(prompt, config=config)
    return await runtime.run_with_hooks(prompt, tool_guard=guard, config=config)


_MAX_TURNS_MARKERS = (MAX_TURNS_SUBTYPE, "max_turns", "max turns", "maximum number of turns")


def _is_max_turns_error(out: AgentResult) -> bool:
    """Why: MAE-249: claude-cli reports a turn cap only as the result's
    ``subtype`` (``result`` is null), so a text-only check never fired and the
    double-budget retry never ran (MAE-161 run 3).
    What: True when the result's structured ``subtype``/``terminal_reason``
    names the turn cap; when neither is set (kimi, older runtimes), when its
    text carries a turn-cap marker.
    Test: subtype "error_max_turns" -> True; subtype "error_during_execution"
    with text "boom" -> False; no metadata and text "Max turns reached" -> True.
    """
    meta = out.metadata or {}
    structured = [meta.get(RESULT_SUBTYPE), meta.get(TERMINAL_REASON)]
    if any(isinstance(v, str) and v for v in structured):
        return any(
            isinstance(v, str) and any(m in v.lower() for m in _MAX_TURNS_MARKERS)
            for v in structured
        )
    t = (out.text or "").lower()
    return any(marker in t for marker in _MAX_TURNS_MARKERS)


def _persona_error(out: AgentResult, max_turns: int) -> str:
    """Why: MAE-249: a capped persona was recorded with an empty reason
    ("fidelity: ").
    What: ``turn cap (num_turns=N, max_turns=M): <text>`` for a turn cap, else
    the result text, else ``error (no message)``; cut to 200 characters.
    Test: a capped result with num_turns 25 at max 24 -> starts with
    "turn cap (num_turns=25, max_turns=24)".
    """
    text = (out.text or "").strip()
    if _is_max_turns_error(out):
        cap = f"turn cap (num_turns={out.num_turns}, max_turns={max_turns})"
        text = f"{cap}: {text}" if text else cap
    return (text or "error (no message)")[:200]


def _seat_persona_runtime(
    used_models: set[str],
    base_exclude: set[str] | None = None,
    pin: tuple[str, str | None] | None = None,
) -> tuple[AgentRuntime, str]:
    """Seat a review persona on the best *configured* model.

    Without this, ``create_runtime(None)`` lands on the auto-detected
    runtime's SDK default (gpt-4o), which has no endpoint in most setups
    — every persona errors and the gate FAILs spuriously. Personas rotate
    across the configured model families (models already used this review
    are excluded, falling back to reuse when only one qualifies), and
    session-quota-exhausted models are always skipped. Preference is a
    deep-reasoning seat; the profile degrades to LIGHT so the gate still
    runs when no deep-reasoning model is configured.

    *pin* (MAE-191) is the turn's pinned ``(runtime, model | None)``: every
    persona is seated on that runtime — on the pinned model when one is set
    and not quota-exhausted, else on the best model *on that runtime* — and
    never on a cross-runtime pick.
    """
    from open_maestro.config.capabilities import (
        CodingStrength,
        CostLevel,
        LatencyHint,
        ReasoningLevel,
        TaskProfile,
    )
    from open_maestro.runtime import quota as quota_mod
    from open_maestro.runtime.factory import create_runtime, select_runtime_for_task

    exclude = set(base_exclude or ()) | quota_mod.exhausted() | used_models
    attempts = [
        (ReasoningLevel.DEEP, exclude or None),
        (ReasoningLevel.LIGHT, exclude or None),
        (ReasoningLevel.LIGHT, None),
    ]
    last_exc: Exception | None = None
    for reasoning, excl in attempts:
        profile = TaskProfile(
            needs_tools=False,
            reasoning_depth=reasoning,
            coding_strength=CodingStrength.LOW,
            context_tokens_estimate=32000,
            latency_preference=LatencyHint.MEDIUM,
        )
        if pin is not None:
            picked = _pinned_seat(pin, profile, excl)
            if picked is None:
                last_exc = RuntimeError(f"no model on pinned runtime {pin[0]}")
                continue
            runtime_type, model = picked
        else:
            try:
                # Review personas are auditors, not production workloads: a
                # low-cost reasoning seat (e.g. deepseek-flash) is exactly what
                # the rotation wants, so the default MEDIUM cost floor must not
                # exclude it (MSTRO-137).
                runtime_type, model = select_runtime_for_task(
                    profile, exclude=excl, min_cost_level=CostLevel.LOW
                )
            except RuntimeError as exc:
                last_exc = exc
                continue
        used_models.add(model)
        logger.info("Seated review persona on %s via %s", model, runtime_type)
        return create_runtime(runtime_type), model
    raise RuntimeError(f"no configured model available for review personas: {last_exc}")


def _pinned_seat(
    pin: tuple[str, str | None], profile: Any, exclude: set[str] | None
) -> tuple[str, str] | None:
    """Why: MAE-191: a pinned turn's review personas never leave the pin.
    What: ``(pinned runtime, model)`` — the pinned model unless it is
    quota-exhausted, else ``ModelResolver.select_for_task`` on the pinned
    runtime; None when that runtime has no usable model.
    Test: tests/test_review.py TestPinnedPersonaSeating.
    """
    from open_maestro.config.models import ModelResolver
    from open_maestro.runtime import quota as quota_mod

    runtime_name, pinned_model = pin
    if pinned_model and pinned_model not in quota_mod.exhausted():
        return runtime_name, pinned_model
    try:
        model = ModelResolver().select_for_task(runtime_name, profile, exclude=exclude)
    except Exception as exc:  # a broken catalog must not crash the review
        logger.warning("pinned persona seat on %s failed: %s", runtime_name, exc)
        return None
    return (runtime_name, model) if model else None


def _add_persona_usage(
    result: DeepReviewResult, persona_id: str, runtime: AgentRuntime, model: str | None, out: Any
) -> None:
    """Why: persona runs are paid for; the triggering turn must count them.
    MAE-229: the persona's step row must also name the models it used.
    What: adds *out*'s tokens/cost to ``result.persona_usage[persona_id]``
    (None stays None until a value is reported), records where it ran, and
    merges the runtime's ``models_seen`` / ``off_pin_models`` report.
    Test: two attempts with cost 0.1 and None -> cost 0.1; a runtime reporting
    models_seen ["claude-haiku-4-5"] -> the row's models_seen is that list.
    """
    row = result.persona_usage.setdefault(
        persona_id, {"input": None, "output": None, "cost": None, "is_error": False}
    )
    row["runtime"] = getattr(runtime, "runtime_name", None)
    row["model"] = model
    for key, value in (
        ("input", out.input_tokens),
        ("output", out.output_tokens),
        ("cost", out.cost_usd),
    ):
        if value is not None:
            row[key] = (row[key] or 0) + value
    row["is_error"] = bool(out.is_error)
    turns = getattr(out, "num_turns", None)
    if turns is not None:
        row["num_turns"] = turns  # MAE-249: the latest attempt's turns
    meta = getattr(out, "metadata", None) or {}
    if meta.get(MODEL_TURNS) is not None:
        row[MODEL_TURNS] = meta[MODEL_TURNS]  # MAE-251: what --max-turns caps
    seen = meta.get("models_seen") or []
    if seen:
        row["models_seen"] = sorted(set(row.get("models_seen") or []) | set(seen))
    if meta.get("off_pin_models"):
        row["off_pin_models"] = {**(row.get("off_pin_models") or {}), **meta["off_pin_models"]}
    if meta.get(COST_BASIS_KEY):
        row[COST_BASIS_KEY] = meta[COST_BASIS_KEY]  # e3 S4: the latest attempt's


def _default_persona_kwargs(doc: Path, project_path: Path) -> dict[str, str]:
    """Sensible default substitutions for the gating personas.

    Companions exclude the doc itself (MAE-140) and anything that resolves
    into the excluded review state (MAE-158), e.g. a symlinked report.
    """
    docs_dir = project_path / "docs"
    me = doc.resolve()

    def companion(p: Path) -> bool:
        return p.is_file() and p.resolve() != me and not in_excluded_state(p, project_path)

    # Companions exclude the doc itself: pointing quote-context's blueprint
    # input at the doc guaranteed an INPUT-1 blocker (MAE-140).
    blueprints = sorted(p for p in docs_dir.glob("blueprint*.md") if companion(p))
    prds = sorted(
        p
        for p in list(docs_dir.glob("*PRD*.md"))
        + list((project_path / "requirements").glob("*.md"))
        if companion(p)
    )
    questions = "\n".join(
        f"{i}. {q}"
        for i, q in enumerate(
            [
                "What is the verdict of this document, in one sentence?",
                "How many findings are open, by severity?",
                "Which findings block freezing the design?",
                "What changed since the previous round?",
                "Who owns each open decision?",
                "What is the fix for the first open blocker?",
                "Which sections are marked final vs conditional?",
                "What does the design explicitly exclude?",
                "Which external service or contract does it depend on?",
                "Where does a reader report a correction?",
            ],
            start=1,
        )
    )
    return {
        "doc": str(doc),
        "questions": questions,
        "source_of_truth": str(doc),
        "inputs": f"- {doc.name}: the design artifact under review.",
        "repos_dir": str(project_path),
        "id_mapping": "(identity mapping)",
        "blueprint": str(blueprints[0]) if blueprints else str(doc),
        "prd": str(prds[0]) if prds else "(none available)",
        "prototype": "(none available)",
        "delta_diff": "(delta runs supply this)",
        "final_doc": str(doc),
        "sources": str(doc),
        "screenshots": "(none provided)",
        "dom_snapshot": "(none provided)",
        "prototype_authority": "binding",
        "common_components": "(none listed)",
    }


def _skip_reason(persona_id: str, doc: Path, kwargs: dict[str, str]) -> str | None:
    """Why *persona_id* does not apply to *doc*, or None when it should run.

    Why: quote-context audits "$doc (a review of a blueprint)" against that
    blueprint; with no companion the only candidate is the doc itself, and
    the persona reports the self-reference as a blocker (MAE-140).
    What: returns NO_COMPANION_REASON for quote-context when the blueprint
    input (default or caller-supplied) resolves to the doc; else None.
    Test: doc docs/blueprint-a.md with no other blueprint -> reason; add
    docs/blueprint-b.md -> None.
    """
    if persona_id != "quote-context":
        return None
    blueprint = kwargs.get("blueprint", "")
    if not blueprint or Path(blueprint).resolve() == doc.resolve():
        return NO_COMPANION_REASON
    return None


def _kwarg_files(extra_kwargs: dict[str, str] | None, project: Path) -> list[Path]:
    """Why: a caller's companion (``blueprint=...``) must exist in the staged
    root even when gitignored.
    What: the caller kwarg values that are existing files under *project*.
    Test: {"blueprint": "<p>/docs/x.md"} -> [<p>/docs/x.md]; {"prd": "n/a"} -> [].
    """
    out: list[Path] = []
    for value in (extra_kwargs or {}).values():
        try:
            path = Path(value)
            if path.is_file() and path.resolve().is_relative_to(project.resolve()):
                out.append(path)
        except (OSError, ValueError):
            continue
    return out


def _path_prefix_re(root: Path) -> re.Pattern[str]:
    """Why/What: *root* (as given and resolved) as a whole-path-prefix regex.
    Test: matches "/p" in "/p/a.md" and "/p", not in "/pq/a.md" or "/p.md".
    """
    spellings = sorted({str(root.absolute()), str(root.resolve())}, key=len, reverse=True)
    alternatives = "|".join(re.escape(s) for s in spellings)
    return re.compile(rf"(?:{alternatives})(?![\w.-])")


def _restage_kwargs(
    extra_kwargs: dict[str, str] | None, project: Path, root: Path
) -> dict[str, str]:
    """Why: MAE-158: a caller's paths into the project must point at the stage.
    What: *extra_kwargs* with the *project* path prefix rewritten to *root*.
    Test: {"blueprint": "<p>/docs/b.md"} -> {"blueprint": "<root>/docs/b.md"}.
    """
    prefix = _path_prefix_re(project)
    return {k: prefix.sub(lambda _m: str(root), v) for k, v in (extra_kwargs or {}).items()}


def _unstage_text(text: str, root: Path, project: Path) -> str:
    """Why: a report citing the (deleted) staged copy would be unusable later.
    What: *text* with the staged *root* prefix rewritten to *project*.
    Test: "<root>/docs/a.md:3" -> "<project>/docs/a.md:3".
    """
    return _path_prefix_re(root).sub(lambda _m: str(project.absolute()), text or "")


async def deep_review(
    doc: str | Path,
    *,
    project_path: str | Path | None = None,
    personas: tuple[str, ...] = GATING_PERSONAS,
    runtime_factory: Callable[..., AgentRuntime] | None = None,
    ledger: GateLedger | None = None,
    extra_kwargs: dict[str, str] | None = None,
    model_exclude: set[str] | None = None,
    pin: tuple[str, str | None] | None = None,
) -> DeepReviewResult:
    """Run the gating personas against *doc* as fresh, isolated agents.

    Each persona gets its own runtime instance (fresh context — the agent
    has not seen the author's reasoning or another audit's output).  RESULT
    lines are recorded to the gate ledger.

    When *runtime_factory* is None (production), personas are seated on the
    best configured models via the capability router — never the runtime
    SDK default, which is usually unconfigured. Seats rotate across model
    families, skip *model_exclude* and session-quota-exhausted models,
    re-seat once when a run comes back with a quota-exhausted error, and
    retry once at double the turn budget when a seat is cut off by its
    turn cap.

    *pin* (MAE-191): the triggering turn's pinned ``(runtime, model | None)``;
    personas are then seated only on that runtime (see
    ``_seat_persona_runtime``). Each persona's usage lands in
    ``persona_usage``.

    MAE-158: the personas run with their cwd in a staged copy of *project*
    (``review.staging``: no ``.open-maestro/``, no ``.git/``), removed when
    the review ends; ``staged_root`` records where it was. Raises
    ``StagingError`` when the project is too large to stage.
    """
    doc = Path(doc)
    project = Path(project_path) if project_path else doc.parent
    seat_models = runtime_factory is None
    if seat_models:
        from open_maestro.runtime.factory import create_runtime

        runtime_factory = create_runtime
    if ledger is None:
        ledger = GateLedger().for_project(project)

    result = DeepReviewResult(doc=doc)
    # MAE-158: the personas run in a staged copy of the project; the ledger
    # and the persisted reports keep the original paths.
    with staged_review(project, doc, extra=_kwarg_files(extra_kwargs, project)) as staged:
        result.staged_root = str(staged.root)
        await _run_gating_personas(
            result,
            staged,
            project,
            personas=personas,
            runtime_factory=runtime_factory,
            seat_models=seat_models,
            ledger=ledger,
            extra_kwargs=extra_kwargs,
            model_exclude=model_exclude,
            pin=pin,
        )
    _persist_persona_reports(result, project)
    return result


async def _run_gating_personas(
    result: DeepReviewResult,
    staged: StagedReview,
    project: Path,
    *,
    personas: tuple[str, ...],
    runtime_factory: Callable[..., AgentRuntime],
    seat_models: bool,
    ledger: GateLedger,
    extra_kwargs: dict[str, str] | None,
    model_exclude: set[str] | None,
    pin: tuple[str, str | None] | None,
) -> None:
    """Why: the persona loop of :func:`deep_review`, run inside the staged root.
    What: renders each persona against the staged doc (MAE-158: no prompt
    names the excluded state, caller inputs included), seats and runs it with
    ``cwd`` = the staged root, maps staged paths in its report back to
    *project*, and records verdicts against the original ``result.doc``.
    Test: tests/test_review_staging.py — the seat's cwd is the staged root and
    its report names the project path.
    """
    doc = result.doc
    kwargs = scrub_state_refs(
        {
            **_default_persona_kwargs(staged.doc, staged.root),
            **_restage_kwargs(extra_kwargs, project, staged.root),
        }
    )
    guard = persona_tool_guard(project, staged.root)
    used_models: set[str] = set()
    for persona_id in personas:
        from open_maestro.review.personas import PERSONAS

        if persona_id not in PERSONAS:
            result.errors[persona_id] = "unknown persona"
            continue
        reason = _skip_reason(persona_id, staged.doc, kwargs)
        if reason is not None:
            try:
                ledger.record_skip(doc, persona_id, reason)
                result.skipped[persona_id] = reason
            except Exception as exc:
                result.errors[persona_id] = f"ledger: {exc}"
            continue
        prompt = render(persona_id, **kwargs)

        async def run_sample(pool: set[str]) -> str:
            """Why/What: one seated run of *prompt* (quota re-seat, turn-cap
            retry), its usage added to the persona's row; the unstaged report,
            or raises with the persona's error.
            Test: tests/test_review_max_turns.py, tests/test_review_sampling.py.
            """
            reseats = 0
            while True:
                seated_model: str | None = None
                if seat_models:
                    # Production path: seat on a configured model, not the
                    # runtime SDK default (gpt-4o) — see _seat_persona_runtime.
                    runtime, seated_model = _seat_persona_runtime(pool, model_exclude, pin=pin)
                    cfg = _persona_config(
                        seated_model, PERSONA_MAX_TURNS, cwd=staged.root, project=project
                    )
                else:
                    # Test/caller-supplied factory: honor it verbatim.
                    runtime = runtime_factory(None)
                    cfg = _persona_config(None, 1, cwd=staged.root, project=project)
                out = await _run_persona(runtime, prompt, cfg, guard)
                _add_persona_usage(result, persona_id, runtime, seated_model, out)
                if out.is_error:
                    quota_reason = out.metadata.get("quota_exhausted")
                    if seated_model and quota_reason and reseats < 1:
                        from open_maestro.runtime import quota as quota_mod

                        quota_mod.mark_exhausted(seated_model)
                        logger.warning(
                            "persona %s: model %s quota exhausted (%s); "
                            "re-seating on another model",
                            persona_id,
                            seated_model,
                            quota_reason,
                        )
                        reseats += 1
                        continue
                    if seat_models and seated_model and _is_max_turns_error(out):
                        # MSTRO-135 follow-up: the seat was cut off mid-audit
                        # by its turn cap. The prompts instruct a budget-aware
                        # audit, so one bigger-budget attempt on the same seat
                        # often completes; without the retry the persona is
                        # recorded as errored and its report is lost. MAE-251:
                        # a fresh session (no --resume), capped at 2x.
                        result.persona_usage[persona_id]["turn_cap_retry"] = {
                            "num_turns": out.num_turns,
                            "max_turns": PERSONA_MAX_TURNS * 2,
                        }
                        logger.warning(
                            "persona %s hit the turn cap on %s; retrying with %d turns",
                            persona_id,
                            doc,
                            PERSONA_MAX_TURNS * 2,
                        )
                        cfg = _persona_config(
                            seated_model,
                            PERSONA_MAX_TURNS * 2,
                            cwd=staged.root,
                            project=project,
                        )
                        out = await _run_persona(runtime, prompt, cfg, guard)
                        _add_persona_usage(result, persona_id, runtime, seated_model, out)
                    if out.is_error:
                        raise RuntimeError(_persona_error(out, cfg.max_turns or 0))
                return _unstage_text(out.text, staged.root, project)

        # MAE-250: blind-reader runs N samples, one after the other. Later
        # samples seat from the pool sample 1 saw, so they land on its seat.
        samples = blind_samples() if persona_id == BLIND_READER else 1
        seat_pool = set(used_models)
        reports: list[str] = []
        for i in range(samples):
            started = time.monotonic()
            cost_before = result.persona_usage.get(persona_id, {}).get("cost")
            try:
                reports.append(await run_sample(used_models if i == 0 else set(seat_pool)))
            except Exception as exc:
                result.errors[persona_id] = str(exc)[:300]
                logger.warning("persona %s failed on %s: %s", persona_id, doc, exc)
                break
            if samples > 1:
                row = result.persona_usage[persona_id]
                cost = None if row["cost"] is None else row["cost"] - (cost_before or 0.0)
                row.setdefault(SAMPLES_KEY, []).append(
                    {"cost": cost, "seconds": round(time.monotonic() - started, 1)}
                )
        if persona_id not in result.errors:
            _record_reports(result, ledger, persona_id, reports)


def _record_reports(
    result: DeepReviewResult, ledger: GateLedger, persona_id: str, reports: list[str]
) -> None:
    """Why: MAE-250: one sample records as before; N samples record ONE
    combined row (``record_counts``) that fails unless every sample passed.
    What: sets the persona's report, admissions, verdict and (on disagreement)
    reconciliation note; a ledger failure becomes ``errors[persona]``.
    Test: tests/test_review_sampling.py::test_one_combined_ledger_row.
    """
    doc = result.doc
    if len(reports) == 1:
        result.persona_reports[persona_id] = reports[0]
        result.admissions[persona_id] = admission_summary(reports[0])
        try:
            result.persona_verdicts[persona_id] = ledger.record(doc, persona_id, reports[0])
        except Exception as exc:
            result.errors[persona_id] = f"ledger: {exc}"
        return
    try:
        sampled = combine_samples(persona_id, reports)
        result.persona_verdicts[persona_id] = ledger.record_counts(doc, persona_id, sampled.counts)
    except Exception as exc:
        result.persona_reports[persona_id] = sampled_report(reports, None)
        result.errors[persona_id] = f"ledger: {exc}"
        return
    result.persona_reports[persona_id] = sampled_report(reports, sampled.note)
    result.admissions[persona_id] = admission_summary(reports[sampled.pick])
    if sampled.note:
        result.reconciliation[persona_id] = sampled.note
        logger.warning("deep review %s: %s", doc, sampled.note)


def _persist_persona_reports(result: DeepReviewResult, project: Path) -> None:
    """Write each full persona report under
    ``.open-maestro/reviews/<doc-stem>-<sha>/<persona>.md``.

    The gate ledger records only RESULT counts, so without this the quoted
    findings (the blocking confusions, the citation mismatches) live only in
    terminal scrollback and a later turn — interactive or otherwise — cannot
    act on them. Best-effort: a write failure must not fail the review.
    """
    if not result.persona_reports:
        return
    from open_maestro.review.gate import sha as _sha

    out_dir = project / ".open-maestro" / "reviews" / f"{result.doc.stem}-{_sha(result.doc)}"
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        for persona_id, report_text in result.persona_reports.items():
            report_path = out_dir / f"{persona_id}.md"
            report_path.write_text(report_text)
            result.report_paths[persona_id] = str(report_path)
    except OSError as exc:
        logger.warning("deep review: could not persist persona reports: %s", exc)


def blueprint_gate(project_path: str | Path, profile: str = GATE_PROFILE) -> list[str]:
    """Problems blocking milestone exit: blueprint artifacts whose review
    gates have not passed on their current bytes.  Empty = clear."""
    ledger = GateLedger().for_project(project_path)
    problems: list[str] = []
    for artifact in find_blueprint_artifacts(project_path):
        probs = ledger.check(artifact, profile=profile)
        for p in probs:
            problems.append(f"{artifact.relative_to(project_path)}: {p}")
    return problems


def milestone_review_problems(project_path: str | Path, milestone: Any) -> list[str]:
    """Review-gate problems for the artifacts *milestone* owns.

    A milestone owns a design artifact when one of its artifact patterns
    matches the on-disk blueprint file.  Milestones with no blueprint
    artifacts are not review-gated.
    """
    root = Path(project_path)
    owned = [
        artifact
        for artifact in find_blueprint_artifacts(root)
        if any(
            fnmatch.fnmatch(str(artifact.relative_to(root)), pattern)
            for pattern in (a.path for a in milestone.artifacts)
        )
    ]
    if not owned:
        return []
    ledger = GateLedger().for_project(root)
    problems: list[str] = []
    for artifact in owned:
        for prob in ledger.check(artifact, profile=GATE_PROFILE):
            problems.append(f"{artifact.relative_to(root)}: {prob}")
    return problems


def gate_advisory(project_path: str | Path) -> str:
    """Non-blocking advisory shown for in-progress milestones."""
    problems = blueprint_gate(project_path)
    if not problems:
        return ""
    return "\nReview gate (not passed — run `maestro --review <doc>`):\n" + "\n".join(
        f"  - {p}" for p in problems
    )


async def resolution_pack(
    review: DeepReviewResult,
    *,
    runtime_factory: Callable[..., AgentRuntime] | None = None,
    output_path: str | Path | None = None,
) -> Path | None:
    """Round 2+: 'resolve, don't list'.

    A writer agent turns the admitted findings into a resolution pack —
    a decision table (finding -> accept/reject + rationale -> exact patch
    text) the blueprint owner applies.  Returns the pack path.
    """
    admitted = {persona: adm for persona, adm in review.admissions.items() if adm.admitted}
    if not admitted:
        return None
    if runtime_factory is None:
        from open_maestro.runtime.factory import create_runtime

        runtime_factory = create_runtime
    register = review.register_text()
    prompt = (
        "You are the blueprint owner applying an adversarial review. Below is "
        "the review register for your design artifact. Produce a RESOLUTION "
        "PACK: a Markdown decision table with one row per admitted finding — "
        "finding, your decision (ACCEPT / REJECT), rationale, and the exact "
        "replacement text (or edit instruction) to apply. Resolve, don't "
        "list: every admitted row must end with applicable text, not a plan "
        "to think about it. Post-freeze backlog items get one line each. "
        "Do not re-litigate findings that lack a failure scenario.\n\n"
        f"Artifact: {review.doc}\n\n{register}"
    )
    runtime = runtime_factory(None)
    # MAE-229: the pack is returned as text and written by Maestro.
    out = await runtime.run(prompt, config=_persona_config(None, 3))
    if out.is_error or not out.text.strip():
        raise RuntimeError(f"resolution pack generation failed: {out.text[:200]}")
    if output_path is None:
        output_path = review.doc.with_suffix(".resolution-pack.md")
    pack = Path(output_path)
    pack.write_text(out.text)
    return pack
