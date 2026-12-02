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
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from open_maestro.review.gate import PROFILES, GateLedger
from open_maestro.review.personas import render
from open_maestro.runtime.base import AgentConfig, AgentRuntime
from open_maestro.runtime.permissions import STATE_DIR_NAME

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


def admission_summary(report_text: str) -> FindingSummary:
    """Apply the admission bar to a persona report.

    Findings are numbered-defect blocks ("1. ...", "2. ...") per the persona
    output contract.  A finding is admitted when it states a failure
    scenario or names a security/audit/irreversible concern.
    """
    summary = FindingSummary()
    blocks = re.split(r"\n(?=\d{1,2}[.)]\s)", report_text)
    findings = [b for b in blocks if re.match(r"\d{1,2}[.)]\s", b.strip())]
    if not findings:  # persona found nothing — nothing to admit
        return summary
    for block in findings:
        summary.total += 1
        head = block[:600]
        if FAILURE_SCENARIO_RE.search(head) or any(m in head.lower() for m in SECURITY_MARKERS):
            summary.admitted += 1
            first_line = block.strip().splitlines()[0]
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
    persona_usage: dict[str, dict[str, Any]] = field(default_factory=dict)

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

# MAE-158: a persona audits the document, never Maestro's record of earlier
# audits. A live fidelity run opened the gate ledger and the prior persona
# reports and reported their contents as contradictions in the document
# under review. Two layers keep both directories out of every persona's
# readable sources, and the prompts never name them (naming a path invites
# the read):
#
# * Claude runtimes: deny rules (gitignore syntax, relative to the seat's
#   cwd; the ``**/`` form also matches when the cwd is above the project).
#   Claude Code applies ``Read`` rules to Grep and Glob on a best-effort
#   basis, so those tools are named too. Shell reads are already refused on
#   every Claude step by ``Bash(*.open-maestro*)`` (MAE-234).
# * Every other runtime: ``persona_tool_guard`` refuses a tool call whose
#   path, glob or shell command reaches into the excluded state.
#
# Not covered: a repository-wide search rooted above ``.open-maestro`` (the
# guard cannot filter results). ripgrep, which the in-process ``Grep`` tool
# uses, skips the hidden directory by default.
PERSONA_EXCLUDED_STATE: tuple[str, ...] = (
    f"{STATE_DIR_NAME}/gates",
    f"{STATE_DIR_NAME}/reviews",
)
PERSONA_STATE_READ_DENY: tuple[str, ...] = tuple(
    f"{tool}({prefix}{state}/**)"
    for state in PERSONA_EXCLUDED_STATE
    for tool in ("Read", "Grep", "Glob")
    for prefix in ("", "**/")
)

# The excluded directories as a path segment pair, a glob segment standing in
# for the subdirectory included (``.open-maestro/*/x.json``).
_EXCLUDED_REF_RE = re.compile(
    r"(?<![\w.-])\.open-maestro[/\\]+(?:gates|reviews|[^/\\\s]*[*?\[][^/\\\s]*)(?![\w.-])"
)
# The state directory named anywhere in a shell command (``cd .open-maestro``).
_STATE_DIR_RE = re.compile(r"(?<![\w.-])\.open-maestro(?![\w.-])")
_GUARD_PATH_KEYS = frozenset({"file_path", "path", "paths", "notebook_path"})
_GUARD_COMMAND_KEYS = frozenset({"command", "cmd"})
# Runtimes that enforce ``PERSONA_STATE_READ_DENY`` natively. A hooked call
# on claude-cli would hand the persona to claude-sdk whenever
# ``ANTHROPIC_API_KEY`` is set, moving it from the CLI's login to API billing.
_DENY_RULE_RUNTIMES = frozenset({"claude-cli"})


def _persona_config(model: str | None, max_turns: int) -> AgentConfig:
    """Why: MAE-229: persona calls ran with only ``--max-turns 12``, free to
    write or delegate. MAE-158: fidelity read the gate ledger and earlier
    persona reports mid-audit.
    What: the persona's ``AgentConfig``: *model*, *max_turns*,
    ``PERSONA_BLOCKED_TOOLS`` plus ``PERSONA_STATE_READ_DENY`` and
    ``permission_mode="read-only"``.
    Test: claude-cli argv for it has ``--permission-mode dontAsk``, no bare
    ``Bash`` in ``--allowedTools`` and ``--disallowedTools`` with Agent,
    Edit, Task, Write and ``Read(.open-maestro/gates/**)``.
    """
    return AgentConfig(
        model=model,
        max_turns=max_turns,
        blocked_tools=set(PERSONA_BLOCKED_TOOLS) | set(PERSONA_STATE_READ_DENY),
        permission_mode="read-only",
    )


def _in_excluded_state(path: Path, project: Path) -> bool:
    """Why: MAE-158: ``..`` segments and symlinks must not reach the state.
    What: True when *path* (relative paths taken from *project*) resolves to
    the state directory itself or anywhere under an excluded directory.
    Test: ``docs/../.open-maestro/gates/x.json`` and a symlink to it -> True;
    ``src/app.py`` -> False.
    """
    try:
        target = path.expanduser()
        target = (target if target.is_absolute() else project / target).resolve()
        if target == (project / STATE_DIR_NAME).resolve():
            return True
        return any(
            target.is_relative_to((project / state).resolve()) for state in PERSONA_EXCLUDED_STATE
        )
    except (OSError, ValueError, RuntimeError):
        return False


def _input_strings(value: Any) -> list[str]:
    """Why/What: the strings in a tool-input value (a string or a list of them).
    Test: "a" -> ["a"]; ["a", 1, "b"] -> ["a", "b"]; 3 -> [].
    """
    if isinstance(value, str):
        return [value]
    if isinstance(value, list | tuple):
        return [item for item in value if isinstance(item, str)]
    return []


def names_excluded_state(tool_name: str, tool_input: dict[str, Any], project: Path) -> bool:
    """Why: MAE-158: the guard's decision, testable without a runtime.
    What: True when a path-like input (``file_path``, ``path``, ``paths``,
    ``notebook_path``, and a Glob ``pattern``) names or resolves into an
    excluded directory, or a shell command names ``.open-maestro`` at all
    (as the Claude ``Bash(*.open-maestro*)`` rule does). A Grep ``pattern``
    is search text, not a path, and is never refused.
    Test: ("Read", {"file_path": ".open-maestro/gates/x.json"}) -> True;
    ("Grep", {"pattern": ".open-maestro/gates", "path": "src"}) -> False.
    """
    for key, value in tool_input.items():
        for text in _input_strings(value):
            if key in _GUARD_COMMAND_KEYS:
                if _STATE_DIR_RE.search(text):
                    return True
            elif key in _GUARD_PATH_KEYS or (key == "pattern" and tool_name == "Glob"):
                if _EXCLUDED_REF_RE.search(text) or _in_excluded_state(Path(text), project):
                    return True
    return False


def persona_tool_guard(
    project: Path,
) -> Callable[[str, dict[str, Any]], Coroutine[Any, Any, bool]]:
    """Why: MAE-158: runtimes without Claude's deny rules need a tool guard.
    What: an async ``tool_guard`` that refuses (False) any call
    :func:`names_excluded_state` flags for *project*, and allows the rest.
    Test: deep_review with a seat whose guard is asked to ``Read``
    ``.open-maestro/gates/x.json`` -> False; ``docs/blueprint-a.md`` -> True.
    """

    async def guard(tool_name: str, tool_input: dict[str, Any]) -> bool:
        if names_excluded_state(tool_name, tool_input or {}, project):
            logger.info("review persona refused %s into Maestro state: %s", tool_name, tool_input)
            return False
        return True

    return guard


async def _run_persona(
    runtime: AgentRuntime,
    prompt: str,
    config: AgentConfig,
    guard: Callable[[str, dict[str, Any]], Coroutine[Any, Any, bool]],
) -> Any:
    """Why: MAE-158: each seat gets the exclusion its runtime can enforce.
    What: claude-cli runs as before (its deny rules hold the exclusion);
    every other runtime runs with *guard* as its ``tool_guard``.
    Test: a seat named claude-cli sees ``run`` only; a ``fake`` seat sees
    ``run_with_hooks`` with a guard.
    """
    if getattr(runtime, "runtime_name", None) in _DENY_RULE_RUNTIMES:
        return await runtime.run(prompt, config=config)
    return await runtime.run_with_hooks(prompt, tool_guard=guard, config=config)


def _scrub_state_refs(kwargs: dict[str, str]) -> dict[str, str]:
    """Why: MAE-158: a persona prompt never names the excluded state, even
    when a caller's input points there.
    What: *kwargs* with every line naming an excluded directory dropped; a
    value left empty becomes ``(none available)``.
    Test: {"inputs": "- a.md\\n- .open-maestro/reviews/x.md"} -> {"inputs": "- a.md"}.
    """
    out: dict[str, str] = {}
    for key, value in kwargs.items():
        if not _EXCLUDED_REF_RE.search(value):
            out[key] = value
            continue
        kept = [line for line in value.splitlines() if not _EXCLUDED_REF_RE.search(line)]
        out[key] = "\n".join(kept) if kept else "(none available)"
    return out


def _is_max_turns_error(text: str | None) -> bool:
    """True when an error string means the seat was cut off by its turn cap."""
    t = (text or "").lower()
    return any(
        marker in t
        for marker in (
            "error_max_turns",
            "max_turns_reached",
            "max turns",
            "maximum number of turns",
        )
    )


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
    meta = getattr(out, "metadata", None) or {}
    seen = meta.get("models_seen") or []
    if seen:
        row["models_seen"] = sorted(set(row.get("models_seen") or []) | set(seen))
    if meta.get("off_pin_models"):
        row["off_pin_models"] = {**(row.get("off_pin_models") or {}), **meta["off_pin_models"]}


def _default_persona_kwargs(doc: Path, project_path: Path) -> dict[str, str]:
    """Sensible default substitutions for the gating personas.

    Companions exclude the doc itself (MAE-140) and anything that resolves
    into the excluded review state (MAE-158), e.g. a symlinked report.
    """
    docs_dir = project_path / "docs"
    me = doc.resolve()

    def companion(p: Path) -> bool:
        return p.is_file() and p.resolve() != me and not _in_excluded_state(p, project_path)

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
    """
    doc = Path(doc)
    project = Path(project_path) if project_path else doc.parent
    seat_models = runtime_factory is None
    if seat_models:
        from open_maestro.runtime.factory import create_runtime

        runtime_factory = create_runtime
    if ledger is None:
        ledger = GateLedger().for_project(project)

    # MAE-158: no prompt names the excluded state, caller inputs included.
    kwargs = _scrub_state_refs({**_default_persona_kwargs(doc, project), **(extra_kwargs or {})})
    guard = persona_tool_guard(project)

    result = DeepReviewResult(doc=doc)
    used_models: set[str] = set()
    for persona_id in personas:
        from open_maestro.review.personas import PERSONAS

        if persona_id not in PERSONAS:
            result.errors[persona_id] = "unknown persona"
            continue
        reason = _skip_reason(persona_id, doc, kwargs)
        if reason is not None:
            try:
                ledger.record_skip(doc, persona_id, reason)
                result.skipped[persona_id] = reason
            except Exception as exc:
                result.errors[persona_id] = f"ledger: {exc}"
            continue
        prompt = render(persona_id, **kwargs)
        reseats = 0
        budget_retries = 0
        while True:
            seated_model: str | None = None
            try:
                if seat_models:
                    # Production path: seat on a configured model, not the
                    # runtime SDK default (gpt-4o) — see _seat_persona_runtime.
                    runtime, seated_model = _seat_persona_runtime(
                        used_models, model_exclude, pin=pin
                    )
                    cfg = _persona_config(seated_model, PERSONA_MAX_TURNS)
                else:
                    # Test/caller-supplied factory: honor it verbatim.
                    runtime = runtime_factory(None)
                    cfg = _persona_config(None, 1)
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
                    if (
                        seat_models
                        and seated_model
                        and budget_retries < 1
                        and _is_max_turns_error(out.text)
                    ):
                        # MSTRO-135 follow-up: the seat was cut off mid-audit
                        # by its turn cap. The prompts instruct a budget-aware
                        # audit, so one bigger-budget attempt on the same seat
                        # often completes; without the retry the persona is
                        # recorded as errored and its report is lost.
                        budget_retries += 1
                        logger.warning(
                            "persona %s hit the turn cap on %s; retrying with %d turns",
                            persona_id,
                            doc,
                            PERSONA_MAX_TURNS * 2,
                        )
                        cfg = _persona_config(seated_model, PERSONA_MAX_TURNS * 2)
                        out = await _run_persona(runtime, prompt, cfg, guard)
                        _add_persona_usage(result, persona_id, runtime, seated_model, out)
                    if out.is_error:
                        raise RuntimeError(out.text[:200])
                report = out.text
                break
            except Exception as exc:
                result.errors[persona_id] = str(exc)[:300]
                logger.warning("persona %s failed on %s: %s", persona_id, doc, exc)
                break
        if persona_id in result.errors:
            continue
        result.persona_reports[persona_id] = report
        result.admissions[persona_id] = admission_summary(report)
        try:
            result.persona_verdicts[persona_id] = ledger.record(doc, persona_id, report)
        except Exception as exc:
            result.errors[persona_id] = f"ledger: {exc}"
    _persist_persona_reports(result, project)
    return result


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
