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
doc to bytes a run never saw. TODO(e2 follow-up, MAE-133; not B1.5): compare
with the run's ``git_head`` (records carry it since B1.6).

Pure (no FastAPI); ``ui/routes/gates.py`` serves it as ``GET /api/gates?doc=``.
:func:`list_gate_docs` (the Gates & Review doc picker, ``GET /api/gates/docs``)
and :func:`read_report` (one persona report, ``GET /api/gates/report``) are the
e2 B2 minimum the screen needs. :func:`list_reviews` and
:func:`read_review_report` (``GET /api/reviews``,
``GET /api/reviews/{review_id}/{persona}``, ``ui/routes/reviews.py``) are build
plan B1.5: every stored review and ledger version across docs.

Test: tests/test_ui_gates.py (gates view cases), tests/test_ui_reviews.py.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import Any

from open_maestro.events.redact import redact_text
from open_maestro.milestones.detector import segments_match
from open_maestro.milestones.store import MilestoneStore
from open_maestro.orchestrator.critic import ARTIFACT_EXTENSIONS
from open_maestro.review.blueprint import BLUEPRINT_PATTERNS, find_blueprint_artifacts
from open_maestro.review.gate import PROFILES, THRESHOLDS, GateLedger, default_store, sha
from open_maestro.review.run_record import SURFACE as REVIEW_SURFACE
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


class UnknownReview(LookupError):  # noqa: N818 - reads as a status
    """No stored review ``<stem>-<sha16>`` holds a report of that persona."""


#: The largest persona report the console serves; the rest is cut (redact_text).
REPORT_MAX_BYTES = 256 * 1024
#: ``deep_review`` stores reports under ``.open-maestro/reviews/<doc-stem>-<sha16>/``
#: (``f"{doc.stem}-{sha}"``: any stem a file name allows, spaces and unicode
#: included). Use ``fullmatch`` (``$`` would accept a trailing newline).
REVIEW_ID_RE = re.compile(r"(?P<stem>[^/\\\x00]{1,100})-(?P<sha>[0-9a-f]{16})")
#: The longest ``review_id`` the report route looks up (longer: unknown_review).
REVIEW_ID_MAX = 200
#: Ledger ``at`` has whole seconds; a review run's window is widened by this much.
RUN_MATCH_SLACK = timedelta(seconds=2)
#: A ``running`` review record younger than this is still open; an older one
#: was orphaned (killed before it finalized) and matches no review.
OPEN_RUN_MAX = timedelta(hours=1)


def _matches(clean: str, patterns: list[str] | tuple[str, ...]) -> bool:
    parts = tuple(clean.split("/"))
    return any(segments_match(parts, tuple(p.lstrip("/").split("/"))) for p in patterns)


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
            # DN-e2.1-3: a naive ledger time is local; the browser gets UTC ``Z``.
            at=_iso(_ledger_time(rec.get("at"))),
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
    persona = persona.removeprefix(PERSONA_PREFIX)  # MAE-257: the GateRow name works too
    if persona not in THRESHOLDS:
        raise UnknownPersona(persona)
    clean, path, _gated = resolve_doc(root, doc)
    shas = [sha(path)]
    for rec in GateLedger(default_store(root)).history(path):
        carried = rec.get("carried_from")
        if rec.get("gate") == persona and isinstance(carried, str) and carried not in shas:
            shas.append(carried)
    stem = PurePosixPath(clean).stem
    for digest in shas:
        found = _stored_report(root, f"{stem}-{digest}", persona)
        if found is not None:
            return {"doc": clean, "persona": persona, "sha": digest, **found}
    raise UnknownReport(f"{clean}:{persona}")


def _reviews_root(root: Path) -> Path:
    return (Path(root) / ".open-maestro" / "reviews").resolve()


def _stored_report(root: Path, review_id: str, persona: str) -> dict[str, Any] | None:
    """Why: both report routes read the same files and must cut and redact
    them alike (model-written text may quote secrets; never served raw).
    What: ``{path, text, truncated}`` of ``reviews/<review_id>/<persona>.md``,
    or None when it is missing, a symlink (file or review dir), resolves
    outside the reviews directory or names a path the OS refuses.
    Test: tests/test_ui_reviews.py::test_review_report_serves_a_stored_report_redacted."""
    reviews = _reviews_root(root)
    candidate = reviews / review_id / f"{persona}.md"
    try:  # a symlinked report or review dir is not a stored report
        if candidate.is_symlink() or candidate.parent.is_symlink():
            return None
        report = candidate.resolve()
        if not report.is_relative_to(reviews) or not report.is_file():
            return None
    except OSError:  # a name the OS refuses (too long, invalid)
        return None
    raw = report.read_text(encoding="utf-8", errors="replace")
    return {
        "path": report.relative_to(Path(root).resolve()).as_posix(),
        "text": redact_text(raw, max_bytes=REPORT_MAX_BYTES),
        "truncated": len(raw.encode("utf-8")) > REPORT_MAX_BYTES,
    }


def read_review_report(root: Path, review_id: str, persona: str) -> dict[str, Any]:
    """Why: build plan §4.2: a listed review's report, stale ones included
    (``read_report`` reaches only a doc's current or carried-from bytes).
    What: ``{review_id, persona, sha, path, text, truncated}``; ``persona`` may
    carry the ``persona:`` prefix. Raises ``UnknownReview`` for an id that is
    not ``<stem>-<sha16>`` (stem: 1-100 chars, no ``/``, ``\\`` or NUL), an
    unknown persona or no stored report.
    Test: tests/test_ui_reviews.py::test_review_report_serves_a_stored_report_redacted."""
    persona = persona.removeprefix(PERSONA_PREFIX)
    match = REVIEW_ID_RE.fullmatch(review_id)
    found = _stored_report(root, review_id, persona) if match and persona in THRESHOLDS else None
    if match is None or found is None:
        raise UnknownReview(f"{review_id}:{persona}")
    return {"review_id": review_id, "persona": persona, "sha": match["sha"], **found}


def _iso(dt: datetime | None) -> str | None:
    return None if dt is None else dt.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _review_doc(root: Path, record: RunRecord) -> str | None:
    """Why/What: the root-relative doc a ``cli-review`` record reviewed: its
    ``review_doc`` (stamped since the PR #103 fix pass), else parsed from its
    ``--review <doc>`` prompt (relative to the project, where the CLI runs, or
    absolute); None for another surface or a path outside the project.
    Callers check the result with ``resolve_doc`` (records are writable).
    Test: tests/test_ui_reviews.py::test_reviews_link_the_cli_review_run."""
    prompt = record.prompt or ""
    if record.surface != REVIEW_SURFACE:
        return None
    if record.review_doc:
        return record.review_doc
    if not prompt.startswith("--review "):
        return None
    arg = Path(prompt.removeprefix("--review ").strip()).expanduser()
    try:
        return (arg if arg.is_absolute() else root / arg).resolve().relative_to(root).as_posix()
    except (OSError, ValueError):
        return None


def _review_persona(gate: str, rec: dict[str, Any] | None, folder: Path | None) -> dict[str, Any]:
    """Why/What: one ``ReviewPersona``: the ledger row's result (``missing``
    when none), its integer counts, reason, ``carried_from`` and ``at``, and
    whether the review dir holds the persona's report.
    Test: tests/test_ui_reviews.py (several docs)."""
    rec = rec or {}
    counts = rec.get("counts")
    reason = rec.get("reason")
    carried = rec.get("carried_from")
    return {
        "persona": gate,
        "result": str(rec.get("result") or "missing"),
        "counts": {k: v for k, v in (counts or {}).items() if isinstance(v, int)}
        if isinstance(counts, dict)
        else {},
        "reason": reason if isinstance(reason, str) else None,
        "at": _iso(_ledger_time(rec.get("at"))),  # DN-e2.1-3: naive ledger time is local
        "carried_from": carried if isinstance(carried, str) else None,
        "has_report": folder is not None and (folder / f"{gate}.md").is_file(),
    }


def _review_docs(root: Path, reviewed: dict[str, str | None]) -> dict[str, list[tuple[str, str]]]:
    """Why/What: the docs a stored review can belong to, by stem: blueprint
    artifacts on disk and the docs ``cli-review`` records name (``reviewed``:
    record id -> ``_review_doc``), each as ``(doc, current sha)`` hashed once;
    out-of-scope or missing ones are left out.
    Test: tests/test_ui_reviews.py (several docs)."""
    names = {p.relative_to(root).as_posix() for p in find_blueprint_artifacts(root)}
    names |= {d for d in reviewed.values() if d is not None}
    by_stem: dict[str, list[tuple[str, str]]] = {}
    for name in sorted(names):
        try:
            clean, path, _gated = resolve_doc(root, name)
        except (DocOutOfScope, UnknownDoc):
            continue
        docs = by_stem.setdefault(PurePosixPath(clean).stem, [])
        if all(d != clean for d, _h in docs):
            docs.append((clean, sha(path)))
    return by_stem


def list_reviews(root: Path, doc: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
    """Why: MAE-133 asks to list persona reviews; the gates view shows one
    doc's current bytes only, so earlier and orphaned reviews need a list.
    What: one ``ReviewEntry`` per stored review dir (``<stem>-<sha16>``) and per
    ledger version of a known doc's current bytes (a carry writes no dir):
    ``{id, doc, sha, profile, gate_passed, current, stale, at, run_id,
    personas}``. ``doc`` is the known doc with that stem whose bytes match,
    else the only doc with that stem, else null; ``current``: the sha is the
    doc's current bytes; ``stale``: the doc exists and changed since
    (OQ-e2-4). ``gate_passed`` is ``GateLedger.check_sha`` (deep-review).
    ``personas``: the profile personas, then any other ledger gate. ``at``:
    the latest ledger time (UTC), else the dir's mtime. ``run_id``: see
    :func:`_review_run`. ``doc`` filters (``resolve_doc`` refusals
    propagate). Newest first, at most ``limit``; every entry is built first
    (records parsed and docs hashed once per call), then cut.
    Test: tests/test_ui_reviews.py.
    """
    root = Path(root).resolve()
    wanted = resolve_doc(root, doc)[0] if doc is not None else None
    records = RunRecordStore(root).list_recent(limit=DEFAULT_KEEP)
    reviewed = {r.id: _review_doc(root, r) for r in records}
    by_stem = _review_docs(root, reviewed)
    reviews = _reviews_root(root)
    ids: dict[str, tuple[re.Match[str], Path | None]] = {}
    if reviews.is_dir():  # a symlinked dir may point outside the project: not a review
        for f in reviews.iterdir():
            match = REVIEW_ID_RE.fullmatch(f.name)
            if match and f.is_dir() and not f.is_symlink():
                ids[f.name] = (match, f)
    ledger = GateLedger(default_store(root))
    for stem, docs in by_stem.items():
        for _clean, digest in docs:
            match = REVIEW_ID_RE.fullmatch(f"{stem}-{digest}")
            if match and ledger.history_sha(digest):  # an over-long stem is no review id
                ids.setdefault(match.string, (match, None))
    now = datetime.now(UTC)
    entries = [
        _review_entry(match, folder, by_stem, ledger, records, reviewed, now)
        for match, folder in ids.values()
    ]
    if wanted is not None:
        entries = [e for e in entries if e["doc"] == wanted]
    entries.sort(key=lambda e: (e["at"] or "", e["id"]), reverse=True)
    return entries[:limit]


def _review_entry(
    match: re.Match[str],
    folder: Path | None,
    by_stem: dict[str, list[tuple[str, str]]],
    ledger: GateLedger,
    records: list[RunRecord],
    reviewed: dict[str, str | None],
    now: datetime,
) -> dict[str, Any]:
    """Why/What: one ``ReviewEntry`` of :func:`list_reviews` (fields there)
    for a ``REVIEW_ID_RE`` full match.
    Test: tests/test_ui_reviews.py."""
    review_id, stem, digest = match.string, match["stem"], match["sha"]
    docs = by_stem.get(stem, [])
    doc = next((d for d, h in docs if h == digest), docs[0][0] if len(docs) == 1 else None)
    current = (doc, digest) in docs
    history = {rec["gate"]: rec for rec in ledger.history_sha(digest)}
    profile = PROFILES[GATE_PROFILE]
    times = {g: _ledger_time(r.get("at")) for g, r in history.items()}
    fresh = [t for g, t in times.items() if t and not history[g].get("carried_from")]
    mtime = datetime.fromtimestamp(folder.stat().st_mtime, UTC) if folder is not None else None
    ran = max(fresh, default=None) or (mtime if not history else None)
    return {
        "id": review_id,
        "doc": doc,
        "sha": digest,
        "profile": GATE_PROFILE,
        "gate_passed": not ledger.check_sha(digest, GATE_PROFILE),
        "current": current,
        "stale": doc is not None and not current,
        "at": _iso(max((t for t in times.values() if t), default=None) or mtime),
        "run_id": _review_run(records, reviewed, (stem, doc, digest), ran, now),
        "personas": [
            _review_persona(g, history.get(g), folder)
            for g in [*profile, *(g for g in history if g not in profile)]
        ],
    }


def _review_run(
    records: list[RunRecord],
    reviewed: dict[str, str | None],
    review: tuple[str, str | None, str],
    ran: datetime | None,
    now: datetime,
) -> str | None:
    """Why: MAE-248 records each ``maestro --review`` as a ``cli-review`` run;
    the listing links a review to the run that produced it (and its spend).
    What: for ``review`` = ``(stem, doc, sha)``, the newest record stamped
    with ``review_sha`` == sha and ``review_doc`` == doc (the doc's stem when
    ``doc`` is unknown). Else, for records written before the stamp only, the
    newest whose reviewed doc (``reviewed``: id -> ``_review_doc``) is ``doc``
    and whose ``started``..``ended`` (widened by ``RUN_MATCH_SLACK``) holds
    ``ran``; a record with no ``ended`` is open until ``now`` only while
    younger than ``OPEN_RUN_MAX`` (else orphaned, never matched). Else None.
    Test: tests/test_ui_reviews.py::test_reviews_link_the_cli_review_run,
    ::test_reviews_prefer_the_stamped_run.
    """
    stem, doc, digest = review
    newest = sorted(records, key=lambda r: r.started, reverse=True)
    for record in newest:
        stamped = record.review_doc
        if record.review_sha == digest and stamped is not None:
            if stamped == doc or (doc is None and PurePosixPath(stamped).stem == stem):
                return record.id
    if ran is None or doc is None:
        return None
    for record in newest:
        if record.review_sha is not None or reviewed.get(record.id) != doc:
            continue
        ended = record.ended or (now if now - record.started < OPEN_RUN_MAX else None)
        if ended is None:
            continue
        if record.started - RUN_MATCH_SLACK <= ran <= ended + RUN_MATCH_SLACK:
            return record.id
    return None
