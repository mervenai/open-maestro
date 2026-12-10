"""Review gate: an artifact passes only if every required audit passed on
THIS exact version.

Ported from the skill-share ``gate.py`` discipline:

* Every audit report ends with a machine-parseable ``RESULT k=v ...`` line
  (see ``review.personas``); the gate parses it and enforces numeric
  thresholds — a gate is never passed on vibes.
* Records are keyed by the sha256 of the artifact, so any edit after an
  audit makes that audit stale and forces re-runs.  Records append only.
* Full fresh re-audits never converge (measured: 25→17→13 new noise items
  per run), so after a full round the findings are fixed and a *delta*
  persona checks only the changed lines; ``carry`` moves the old records to
  the fixed version when the delta check is clean.

What this does not stop: the agent that wrote the artifact can also write a
false report.  The gate stops skipped and stale audits; honesty rests on
fresh agents and fixed prompts.

Stdlib only.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from pathlib import Path

from open_maestro.timeutil import iso_z

logger = logging.getLogger(__name__)

RESULT_RE = re.compile(r"^RESULT\s+(.+)$", flags=re.M)

# The only copy of the pass thresholds.  Measured rationale (skill-share
# round 3): first render 10/10 correct but 8 confusions (fails blind-reader);
# fidelity 3 contradictions, 2 weakened merges (fails).  confusions is
# reported but not gated — it calibrates the quiz, it does not block.
THRESHOLDS: dict[str, dict[str, tuple[str, int]]] = {
    "blind-reader": {
        "correct": ("==", 10),
        "reconciles": ("<=", 2),
        "blocking": ("==", 0),
    },
    "fidelity": {
        "blockers": ("==", 0),
        "contradictions": ("==", 0),
        "weakened": ("==", 0),
    },
    "quote-context": {"blockers": ("==", 0), "framing": ("==", 0)},
    # noise takes the author's triage of the last run: every item fixed or
    # kept with a reason (noise_open=0).
    "noise": {"noise_open": ("==", 0), "ai_or_person": ("==", 0)},
    # panel: voices = answered + recorded-unreachable; a silent voice is
    # recorded as unreachable, never counted as approval.
    "panel": {"voices": (">=", 3), "blockers_open": ("==", 0)},
    "comment-audit": {"blockers": ("==", 0)},
    "ui-conformance": {"blockers": ("==", 0), "missing_components": ("==", 0)},
}

PROFILES: dict[str, list[str]] = {
    "review": ["blind-reader", "fidelity", "quote-context", "noise", "panel"],
    "brief": ["blind-reader", "fidelity", "noise"],
    # What ``deep_review`` runs (``maestro --review``, the auto deep review)
    # and therefore what ``/complete`` can demand (MAE-140). noise and panel
    # stay in "review" for callers that run them; nothing records them
    # automatically, so requiring them made the CLI gate unpassable.
    "deep-review": ["blind-reader", "fidelity", "quote-context"],
    # Screen-touching bundles (Pre-demo V3, MAE-319): audits the built UI map
    # and rendered screenshots against the prototype, separate from doc gates.
    "ui-conformance": ["ui-conformance"],
}

# Gates that may be recorded as skipped (not applicable to this artifact)
# instead of run. quote-context audits a review against the blueprint it
# reviews; with no companion document there is nothing to audit (MAE-140).
SKIPPABLE: frozenset[str] = frozenset({"quote-context"})

OPS = {"==": lambda a, b: a == b, "<=": lambda a, b: a <= b, ">=": lambda a, b: a >= b}

# Carry: which zero-count key each gate must show on the old version before
# its record may move to the fixed successor.
CARRY: dict[str, str] = {
    "blind-reader": "blocking",
    "fidelity": "blockers",
    "quote-context": "blockers",
    # ui-conformance is deliberately not carried: every build gets a fresh
    # render and a fresh audit rather than inheriting a pass on old pixels.
}


class GateError(Exception):
    """A refused gate operation (bad report, missing record, ...)."""


def sha(path: str | Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()[:16]


def parse_result(text: str) -> dict[str, int] | None:
    """Extract the counts from the last ``RESULT k=v ...`` line, or None.

    Markdown around the line (bold, backticks, quotes, ``>``/list/heading markers,
    ``Result:``, commas) is tolerated (MAE-243); rules in ``review/result_line.py``.
    """
    from open_maestro.review.result_line import parse_result_line

    return parse_result_line(text)


def verdict(gate: str, counts: dict[str, int]) -> tuple[str, list[str]]:
    """Return (pass|fail, list of failed threshold descriptions)."""
    fails = [
        f"{k}={counts.get(k)} (needs {op} {v})"
        for k, (op, v) in THRESHOLDS[gate].items()
        if counts.get(k) is None or not OPS[op](counts[k], v)
    ]
    return ("pass" if not fails else "fail"), fails


def default_store(project_path: str | Path) -> Path:
    return Path(project_path) / ".open-maestro" / "gates"


class GateLedger:
    """Append-only audit records keyed by artifact sha256."""

    def __init__(self, store_dir: str | Path | None = None):
        self.store = Path(store_dir) if store_dir else None

    def for_project(self, project_path: str | Path) -> GateLedger:
        return GateLedger(default_store(project_path))

    def _records(self, h: str) -> list[dict]:
        if self.store is None:
            raise GateError("GateLedger has no store directory")
        try:
            return json.loads((self.store / f"{h}.json").read_text())
        except (OSError, ValueError):
            return []

    def _append(self, h: str, rec: dict) -> None:
        assert self.store is not None
        self.store.mkdir(parents=True, exist_ok=True)
        records = self._records(h) + [rec]
        (self.store / f"{h}.json").write_text(json.dumps(records, indent=1))

    def record(self, doc: str | Path, gate: str, report_text: str) -> tuple[str, list[str]]:
        """Record an audit from its RESULT line. Returns (verdict, fails)."""
        if gate not in THRESHOLDS:
            raise GateError(
                f"unknown gate {gate!r}; agent/panel gates: " + " ".join(sorted(THRESHOLDS))
            )
        counts = parse_result(report_text)
        if counts is None:
            raise GateError(f"report has no 'RESULT k=v ...' line (see persona {gate!r})")
        v, fails = verdict(gate, counts)
        self._append(
            sha(doc),
            {
                "gate": gate,
                "result": v,
                "counts": counts,
                "at": iso_z(),
            },
        )
        logger.info("gate %s on %s: %s", gate, sha(doc), v)
        return v, fails

    def record_counts(
        self, doc: str | Path, gate: str, counts: dict[str, int]
    ) -> tuple[str, list[str]]:
        """Record directly from pre-parsed counts (e.g. from the panel)."""
        if gate not in THRESHOLDS:
            raise GateError(f"unknown gate {gate!r}")
        v, fails = verdict(gate, counts)
        self._append(
            sha(doc),
            {
                "gate": gate,
                "result": v,
                "counts": counts,
                "at": iso_z(),
            },
        )
        return v, fails

    def record_skip(self, doc: str | Path, gate: str, reason: str) -> None:
        """Record that *gate* does not apply to this version of *doc*.

        Why: a persona whose inputs do not exist (quote-context without a
        companion blueprint) must not be run against the doc itself, which
        guarantees a spurious blocker, nor block the gate as "not run".
        What: appends ``{"result": "skipped", "reason": ...}``; ``check``
        treats it as satisfied. Only gates in ``SKIPPABLE`` may be skipped.
        Test: record_skip quote-context then check(profile="deep-review")
        has no quote-context problem; record_skip fidelity raises GateError.
        """
        if gate not in SKIPPABLE:
            raise GateError(f"gate {gate!r} cannot be skipped; skippable: {sorted(SKIPPABLE)}")
        self._append(
            sha(doc),
            {
                "gate": gate,
                "result": "skipped",
                "reason": reason,
                "counts": {},
                "at": iso_z(),
            },
        )
        logger.info("gate %s on %s: skipped (%s)", gate, sha(doc), reason)

    def check(self, doc: str | Path, profile: str = "review") -> list[str]:
        """Return problems; empty means the artifact may pass the gate."""
        return self.check_sha(sha(doc), profile)

    def check_sha(self, h: str, profile: str = "review") -> list[str]:
        """Why: the console's review listing (e2 B1.5) judges stored versions
        whose bytes are gone, so it can only name them by sha.
        What: ``check`` for the records keyed ``h``.
        Test: check_sha(sha(doc)) == check(doc); an unknown sha lists every gate."""
        latest: dict[str, dict] = {}
        for rec in self._records(h):
            latest[rec["gate"]] = rec
        probs: list[str] = []
        for gate in PROFILES[profile]:
            rec = latest.get(gate)
            if rec is None:
                probs.append(f"{gate}: not run on this version ({h})")
            elif rec["result"] not in ("pass", "skipped"):
                probs.append(f"{gate}: failed {rec['counts']}")
        return probs

    def history(self, doc: str | Path) -> list[dict]:
        """Why: the console's gate view reads the ledger (DN-e2-4); routes must
        not reach into ``_records``, and a persona whose record was moved by
        ``carry()`` must read ``carried``, not ``missing``.
        What: the latest record per gate for the current bytes of ``doc``, in
        the order each gate was first recorded, as copies. A row written by
        ``carry()`` has ``result: "carried"``, keeps ``carried_from`` and holds
        the stored result in ``carried_result`` (``pass`` or ``skipped``); every
        other row is as stored. An empty or unreadable ledger gives ``[]``.
        Test: tests/test_ui_gates.py (carry -> carried rows; a later fresh record
        on the same sha replaces the carried one).
        """
        return self.history_sha(sha(doc))

    def history_sha(self, h: str) -> list[dict]:
        """Why/What: ``history`` for the records keyed ``h`` (e2 B1.5: a stored
        review whose doc has changed since). Test: tests/test_review_listing.py."""
        latest: dict[str, dict] = {}
        for rec in self._records(h):
            if isinstance(rec, dict) and isinstance(rec.get("gate"), str):
                latest[rec["gate"]] = rec
        rows: list[dict] = []
        for rec in latest.values():
            row = dict(rec)
            if row.get("carried_from"):
                row["carried_result"] = row.get("result")
                row["result"] = "carried"
            rows.append(row)
        return rows

    def status(self, doc: str | Path) -> str:
        h = sha(doc)
        lines = [f"{doc} sha {h}"]
        for rec in self._records(h):
            detail = rec.get("reason") or rec["counts"]
            lines.append(f"  {rec['at']} {rec['gate']:<14} {rec['result']:<5} {detail}")
        return "\n".join(lines)

    def carry(
        self,
        old: str | Path,
        new: str | Path,
        delta_counts: dict[str, int],
    ) -> list[str]:
        """Move full-round records to the fixed successor after a clean delta."""
        d = delta_counts
        if not d.get("changed") or d.get("blockers") != 0 or d.get("should_fix") != 0:
            raise GateError(f"delta needs changed=<n> with should_fix=0 blockers=0, got {d}")
        old_sha = sha(old)
        latest = {r["gate"]: r for r in self._records(old_sha)}
        for gate, key in CARRY.items():
            rec = latest.get(gate)
            if rec is not None and rec["result"] == "skipped":
                continue  # not applicable on the old version; carried as skipped
            if rec is None or rec["counts"].get(key) != 0:
                raise GateError(f"{gate} on {old_sha} is missing or has {key} != 0")
            if gate == "blind-reader" and rec["result"] != "pass":
                raise GateError("blind-reader did not pass on the old version")
        moved = []
        for gate in CARRY:
            self._append(
                sha(new),
                {
                    "gate": gate,
                    "result": "skipped" if latest[gate]["result"] == "skipped" else "pass",
                    **({"reason": latest[gate]["reason"]} if "reason" in latest[gate] else {}),
                    "counts": latest[gate]["counts"],
                    "carried_from": old_sha,
                    "delta": d,
                    "at": iso_z(),
                },
            )
            moved.append(gate)
        logger.info("carried %s from %s to %s", moved, old_sha, sha(new))
        return moved
