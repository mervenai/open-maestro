"""Merged gate status of one doc (e2, DN-e2-4; spec ``docs/spec-critic-blocking.md`` §5.3).

Why: the console's gate view shows a doc's review-ledger personas next to the
critic gates of the runs that touched it, without writing critic verdicts to
the GateLedger (``GateLedger.check()`` drives milestone completion, so a critic
row there would be ignored or would wrongly block ``/complete``).

What: :func:`gate_status` merges, at read time, the ledger's latest row per
persona (``GateLedger.history``: carried rows read ``carried``, a profile
persona with no row reads ``missing``) with one critic row per gate of each
**retained** run record (the newest ``DEFAULT_KEEP``) whose gate ``files``
include the doc. Critic rows carry the doc's current ``sha`` and ``current``:
true only when the run ended after the last ledger record of the doc's current
bytes or, when those bytes have none (edited since any review), after the
file's last modification; the bytes a run's critic saw are not stored.

Pure (no FastAPI); ``ui/routes/gates.py`` serves it as ``GET /api/gates?doc=``.
The review listing (``list_reviews``) of build plan B1.5 is not here yet.

Test: tests/test_ui_gates.py (gates view cases).
"""

from __future__ import annotations

import fnmatch
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

from open_maestro.review.blueprint import BLUEPRINT_PATTERNS
from open_maestro.review.gate import PROFILES, GateLedger, default_store, sha
from open_maestro.turns.records import DEFAULT_KEEP, RunRecord, RunRecordStore

#: The profile ``maestro --review`` records and ``/complete`` checks (MAE-140).
GATE_PROFILE = "deep-review"
PERSONA_PREFIX = "persona:"


class DocOutOfScope(ValueError):  # noqa: N818 - reads as a status
    """The doc is absolute, escapes the project, or is not a gated doc."""


class UnknownDoc(LookupError):  # noqa: N818 - reads as a status
    """The doc is in scope but does not exist."""


def resolve_doc(root: Path, doc: str) -> tuple[str, Path]:
    """Why: ``doc`` comes from a query string; it must not read outside the
    project or name an arbitrary file (security baseline, build plan §7).
    What: the normalised root-relative POSIX path and the resolved file.
    Raises ``DocOutOfScope`` for an absolute path, ``..``, a symlink escaping
    ``root`` or a path matching no ``BLUEPRINT_PATTERNS``; ``UnknownDoc`` when
    the file does not exist.
    Test: resolve_doc(root, "../x.md") raises DocOutOfScope; "docs/spec-a.md"
    missing raises UnknownDoc.
    """
    rel = PurePosixPath(doc.replace("\\", "/"))
    if "\x00" in doc or rel.is_absolute() or ".." in rel.parts or not rel.parts:
        raise DocOutOfScope(doc)
    clean = rel.as_posix().removeprefix("./")
    if not any(fnmatch.fnmatch(clean, pattern) for pattern in BLUEPRINT_PATTERNS):
        raise DocOutOfScope(doc)
    root = root.resolve()
    try:
        path = (root / clean).resolve()
        inside, exists = path.is_relative_to(root), path.is_file()
    except (OSError, ValueError) as exc:  # a name the OS refuses (too long, invalid)
        raise DocOutOfScope(doc) from exc
    if not inside:
        raise DocOutOfScope(doc)
    if not exists:
        raise UnknownDoc(clean)
    return clean, path


def _ledger_time(value: Any) -> datetime | None:
    """Why/What: ledger ``at`` is local time without a zone
    (``time.strftime``); returns it as an aware datetime, or None.
    Test: _ledger_time("2026-12-01T10:00:00").tzinfo is not None; ("x") is None."""
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value).astimezone()
    except ValueError:
        return None


def _row(gate: str, kind: str, result: str, mode: str, **extra: Any) -> dict[str, Any]:
    """Why/What: one ``GateRow``; every key is always present (null when n/a).
    Test: _row("persona:x", "persona", "missing", "review")["run_id"] is None."""
    keys = ("decision", "run_id", "n", "at", "carried_from", "sha", "current")
    return {"gate": gate, "kind": kind, "result": result, "mode": mode} | {
        key: extra.get(key) for key in keys
    }


def _persona_rows(history: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows = [
        _row(
            f"{PERSONA_PREFIX}{rec['gate']}",
            "persona",
            str(rec.get("result") or "missing"),
            "review",
            at=rec.get("at") if isinstance(rec.get("at"), str) else None,
            carried_from=rec.get("carried_from"),
        )
        for rec in history
    ]
    seen = {rec["gate"] for rec in history}
    rows += [
        _row(f"{PERSONA_PREFIX}{gate}", "persona", "missing", "review")
        for gate in PROFILES[GATE_PROFILE]
        if gate not in seen
    ]
    return rows


def _critic_rows(
    records: list[RunRecord], doc: str, doc_sha: str, since: datetime
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for record in records:
        ended = record.ended or record.started
        for gate in record.critic_gates:
            if doc not in {f.removeprefix("./") for f in gate.files}:
                continue
            rows.append(
                _row(
                    gate.critic,
                    "critic",
                    gate.verdict,
                    gate.mode,
                    decision=gate.decisions[-1].decision if gate.decisions else None,
                    run_id=record.id,
                    n=gate.n,
                    at=ended.astimezone(UTC).isoformat().replace("+00:00", "Z"),
                    sha=doc_sha,
                    current=ended > since,
                )
            )
    return rows


def gate_status(root: Path, doc: str) -> dict[str, Any]:
    """Why: one doc's whole gate picture for the console (DN-e2-4).
    What: ``{doc, sha, profile, gate_passed, problems, rows}``: persona rows
    first (ledger order, then missing profile personas), then critic rows from
    retained records, newest run first. ``gate_passed``/``problems`` are
    ``GateLedger.check(doc, "deep-review")``, so they agree with
    ``maestro --review``; critic rows never change them.
    Test: tests/test_ui_gates.py::test_gates_view_merges_ledger_and_critic_rows.
    """
    clean, path = resolve_doc(root, doc)
    ledger = GateLedger(default_store(root))
    doc_sha = sha(path)
    history = ledger.history(path)
    times = [t for t in (_ledger_time(r.get("at")) for r in history) if t is not None]
    # No ledger record for these bytes: the doc changed after any review, so a
    # run is current only if it ended after the last change (the file's mtime).
    since = max(times, default=None) or datetime.fromtimestamp(path.stat().st_mtime, UTC)
    records = RunRecordStore(root).list_recent(limit=DEFAULT_KEEP)
    problems = ledger.check(path, GATE_PROFILE)
    return {
        "doc": clean,
        "sha": doc_sha,
        "profile": GATE_PROFILE,
        "gate_passed": not problems,
        "problems": problems,
        "rows": _persona_rows(history) + _critic_rows(records, clean, doc_sha, since),
    }
