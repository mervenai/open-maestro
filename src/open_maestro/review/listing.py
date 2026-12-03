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

In scope: a ``BLUEPRINT_PATTERNS`` doc (persona-gated: milestone exit checks
these), a milestone artifact of the plan, or any other in-project ``.md`` (the
artifact critic gates any markdown, ``orchestrator/critic.py``); the last two
have no persona rows and ``gate_passed`` true, as ``/complete`` checks
blueprint docs only. Patterns match per path segment (``*`` never crosses
``/``; ``**`` spans segments).

``current`` is best-effort: a ``git checkout`` resets mtimes and can rewrite a
doc to bytes a run never saw. TODO(B1.6, MAE-133): compare with the run's
``git_head`` once records carry it.

Pure (no FastAPI); ``ui/routes/gates.py`` serves it as ``GET /api/gates?doc=``.
:func:`list_gate_docs` (the Gates & Review doc picker, ``GET /api/gates/docs``)
and :func:`read_report` (one persona report, ``GET /api/gates/report``) are the
e2 B2 minimum the screen needs; the review listing (``list_reviews``,
``GET /api/reviews``) of build plan B1.5 is not here yet.

Test: tests/test_ui_gates.py (gates view cases).
"""

from __future__ import annotations

import fnmatch
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

from open_maestro.events.redact import redact_text
from open_maestro.milestones.store import MilestoneStore
from open_maestro.orchestrator.critic import ARTIFACT_EXTENSIONS
from open_maestro.review.blueprint import BLUEPRINT_PATTERNS, find_blueprint_artifacts
from open_maestro.review.gate import PROFILES, THRESHOLDS, GateLedger, default_store, sha
from open_maestro.turns.records import DEFAULT_KEEP, RunRecord, RunRecordStore

#: The profile ``maestro --review`` records and ``/complete`` checks (MAE-140).
GATE_PROFILE = "deep-review"
PERSONA_PREFIX = "persona:"


class DocOutOfScope(ValueError):  # noqa: N818 - reads as a status
    """The doc is absolute, escapes the project, or is not a gated doc."""


class UnknownDoc(LookupError):  # noqa: N818 - reads as a status
    """The doc is in scope but does not exist."""


class UnknownPersona(ValueError):  # noqa: N818 - reads as a status
    """The persona is not a gate the review ledger knows."""


class UnknownReport(LookupError):  # noqa: N818 - reads as a status
    """No persona report is stored for the doc's current (or carried-from) bytes."""


#: The largest persona report the console serves; the rest is cut (redact_text).
REPORT_MAX_BYTES = 256 * 1024


def _segments_match(parts: tuple[str, ...], pattern: tuple[str, ...]) -> bool:
    """Why: ``fnmatch``'s ``*`` crosses ``/``, so ``docs/*spec*.md`` would admit
    ``docs/a/x-spec.md``. What: glob match one segment at a time; ``**``
    matches zero or more segments; a trailing ``/`` (a directory) matches no file.
    Test: (("docs", "a", "x-spec.md"), ("docs", "*spec*.md")) is False."""
    if not pattern:
        return not parts
    if pattern[0] == "**":
        return any(_segments_match(parts[i:], pattern[1:]) for i in range(len(parts) + 1))
    return (
        bool(parts)
        and fnmatch.fnmatchcase(parts[0], pattern[0])
        and _segments_match(parts[1:], pattern[1:])
    )


def _matches(clean: str, patterns: list[str] | tuple[str, ...]) -> bool:
    parts = tuple(clean.split("/"))
    return any(_segments_match(parts, tuple(p.lstrip("/").split("/"))) for p in patterns)


def _artifact_patterns(root: Path) -> list[str]:
    """Why/What: every milestone's artifact paths/globs in the plan ([] when the
    plan is unreadable). Test: an initialised project lists "docs/build-plan*.md"."""
    try:
        plan = MilestoneStore(root).load(create_if_missing=False)
    except Exception:  # an unreadable plan narrows the scope; it never 500s
        return []
    return [a.path for e in plan.epics for m in e.milestones for a in m.artifacts]


def resolve_doc(root: Path, doc: str) -> tuple[str, Path, bool]:
    """Why: ``doc`` comes from a query string; it must not read outside the
    project or name an arbitrary file (security baseline, build plan §7).
    What: the normalised root-relative POSIX path, the resolved file and
    whether the doc is persona-gated (matches ``BLUEPRINT_PATTERNS``). In scope:
    a blueprint doc, a milestone artifact, or any ``.md``; patterns match per
    segment. Raises ``DocOutOfScope`` for an absolute path, ``..``, a symlink
    escaping ``root`` or an out-of-scope path; ``UnknownDoc`` when the file
    does not exist.
    Test: resolve_doc(root, "../x.md") raises DocOutOfScope; "docs/spec-a.md"
    missing raises UnknownDoc; "README.md" is in scope and not gated.
    """
    rel = PurePosixPath(doc.replace("\\", "/"))
    if "\x00" in doc or rel.is_absolute() or ".." in rel.parts or not rel.parts:
        raise DocOutOfScope(doc)
    clean = rel.as_posix().removeprefix("./")
    gated = _matches(clean, BLUEPRINT_PATTERNS)
    markdown = PurePosixPath(clean).suffix.lower() in ARTIFACT_EXTENSIONS
    if not (gated or markdown or _matches(clean, _artifact_patterns(root))):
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
    return clean, path, gated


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
    ``maestro --review``; critic rows never change them. A doc that is not
    persona-gated (a milestone artifact or other ``.md``) has critic rows only,
    ``gate_passed`` true and no problems.
    Test: tests/test_ui_gates.py::test_gates_view_merges_ledger_and_critic_rows.
    """
    clean, path, gated = resolve_doc(root, doc)
    ledger = GateLedger(default_store(root))
    doc_sha = sha(path)
    history = ledger.history(path) if gated else []
    times = [t for t in (_ledger_time(r.get("at")) for r in history) if t is not None]
    # No ledger record for these bytes: the doc changed after any review, so a
    # run is current only if it ended after the last change (the file's mtime).
    since = max(times, default=None) or datetime.fromtimestamp(path.stat().st_mtime, UTC)
    records = RunRecordStore(root).list_recent(limit=DEFAULT_KEEP)
    problems = ledger.check(path, GATE_PROFILE) if gated else []
    return {
        "doc": clean,
        "sha": doc_sha,
        "profile": GATE_PROFILE,
        "gate_passed": not problems,
        "problems": problems,
        "rows": (_persona_rows(history) if gated else [])
        + _critic_rows(records, clean, doc_sha, since),
    }


def list_gate_docs(root: Path) -> list[dict[str, Any]]:
    """Why: the Gates & Review screen needs a doc picker before it can call
    ``gate_status`` (e2 B2; B1.5's ``GET /api/reviews`` is not built).
    What: one entry per in-scope doc that is either a blueprint artifact on
    disk (``find_blueprint_artifacts``: persona-gated, reviewed or not) or named
    in the ``files`` of a critic gate of a retained run record:
    ``{doc, gated, sha, reviewed, gate_passed, critic_gates, open_blocks}``.
    ``reviewed`` is true when the ledger has a row for the doc's current bytes;
    ``gate_passed`` is ``GateLedger.check(doc, "deep-review")`` (true for a doc
    that is not persona-gated, as in ``gate_status``); ``open_blocks`` counts
    BLOCK gates with no decision yet. Missing or out-of-scope files are left
    out. Order: open BLOCKs first, then gates not passed, then by path.
    Test: tests/test_ui_gates.py::test_gate_docs_lists_blueprints_and_critic_docs.
    """
    root = Path(root)
    records = RunRecordStore(root).list_recent(limit=DEFAULT_KEEP)
    names = {p.relative_to(root).as_posix() for p in find_blueprint_artifacts(root)}
    gates_by_file: dict[str, list[Any]] = {}
    for record in records:
        for gate in record.critic_gates:
            for name in {f.removeprefix("./") for f in gate.files}:
                names.add(name)
                gates_by_file.setdefault(name, []).append(gate)
    ledger = GateLedger(default_store(root))
    entries: dict[str, dict[str, Any]] = {}
    for name in sorted(names):
        try:
            clean, path, gated = resolve_doc(root, name)
        except (DocOutOfScope, UnknownDoc):
            continue
        if clean in entries:
            continue
        gates = gates_by_file.get(clean, [])
        entries[clean] = {
            "doc": clean,
            "gated": gated,
            "sha": sha(path),
            "reviewed": bool(ledger.history(path)) if gated else False,
            "gate_passed": not ledger.check(path, GATE_PROFILE) if gated else True,
            "critic_gates": len(gates),
            "open_blocks": sum(1 for g in gates if g.verdict == "BLOCK" and not g.decisions),
        }
    return sorted(entries.values(), key=lambda e: (-e["open_blocks"], e["gate_passed"], e["doc"]))


def read_report(root: Path, doc: str, persona: str) -> dict[str, Any]:
    """Why: a persona row's RESULT counts say pass or fail; the operator needs
    the quoted findings, which ``deep_review`` writes to
    ``.open-maestro/reviews/<doc-stem>-<sha>/<persona>.md`` (MAE-133).
    What: ``{doc, persona, sha, path, text, truncated}`` for the report of the
    doc's current bytes, else (a ``carried`` row) of the version its ledger row
    was carried from (one hop). ``text`` is redacted and cut at
    ``REPORT_MAX_BYTES``; it is model-written markdown, served as text.
    Raises ``UnknownPersona`` (not a ledger gate), ``DocOutOfScope`` /
    ``UnknownDoc`` (``resolve_doc``) or ``UnknownReport``.
    Test: tests/test_ui_gates.py::test_gate_report_reads_current_or_carried_report.
    """
    if persona not in THRESHOLDS:
        raise UnknownPersona(persona)
    clean, path, _gated = resolve_doc(root, doc)
    shas = [sha(path)]
    for rec in GateLedger(default_store(root)).history(path):
        carried = rec.get("carried_from")
        if rec.get("gate") == persona and isinstance(carried, str) and carried not in shas:
            shas.append(carried)
    reviews = (Path(root) / ".open-maestro" / "reviews").resolve()
    stem = PurePosixPath(clean).stem
    for digest in shas:
        report = (reviews / f"{stem}-{digest}" / f"{persona}.md").resolve()
        if not report.is_relative_to(reviews) or not report.is_file():
            continue
        raw = report.read_text(encoding="utf-8", errors="replace")
        return {
            "doc": clean,
            "persona": persona,
            "sha": digest,
            "path": report.relative_to(Path(root).resolve()).as_posix(),
            "text": redact_text(raw, max_bytes=REPORT_MAX_BYTES),
            "truncated": len(raw.encode("utf-8")) > REPORT_MAX_BYTES,
        }
    raise UnknownReport(f"{clean}:{persona}")
