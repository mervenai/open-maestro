"""The persona-review listing (e2 B1.5, MAE-133).

Build plan ``docs/build-plan-e2-gates-review.md`` §3.1 row B1.5 and §4.2:
``GET /api/reviews?doc=&limit=`` lists every stored review
(``.open-maestro/reviews/<stem>-<sha16>/``) and every ledger version of a
known doc, with persona results, the ledger verdict, the matching
``cli-review`` run and whether the sha is the doc's current bytes;
``GET /api/reviews/{review_id}/{persona}`` serves one stored report. Also
MAE-257: ``GET /api/gates/report`` accepts the ``persona:`` gate name.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("sse_starlette")

from ui_console_support import console_client, init_project  # noqa: E402

from open_maestro.review import gate as gate_mod  # noqa: E402
from open_maestro.review.listing import list_reviews  # noqa: E402
from open_maestro.turns.records import RunRecord, RunRecordStore, RunStatus  # noqa: E402
from open_maestro.ui.contract import PersonaReport, ReviewList, ReviewReport  # noqa: E402

SPEC = "docs/spec-claims.md"
BLUEPRINT = "docs/blueprint-claims.md"
PASS_COUNTS = {
    "blind-reader": {"correct": 10, "reconciles": 0, "blocking": 0},
    "fidelity": {"blockers": 0, "contradictions": 0, "weakened": 0},
}


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """Why/What: the initialised fixture project. Test: fixture."""
    init_project(tmp_path)
    return tmp_path


def write_doc(root: Path, rel: str, text: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def write_ledger(root: Path, digest: str, rows: list[dict[str, Any]]) -> None:
    """Why/What: ledger rows with explicit ``at`` (local, no zone, as
    ``time.strftime`` writes them), so run-window matching is deterministic."""
    store = gate_mod.default_store(root)
    store.mkdir(parents=True, exist_ok=True)
    (store / f"{digest}.json").write_text(json.dumps(rows), encoding="utf-8")


def ledger_rows(at: str, *, fidelity: str = "pass") -> list[dict[str, Any]]:
    fid_counts = PASS_COUNTS["fidelity"] | ({"blockers": 1} if fidelity == "fail" else {})
    return [
        {"gate": "blind-reader", "result": "pass", "counts": PASS_COUNTS["blind-reader"], "at": at},
        {"gate": "fidelity", "result": fidelity, "counts": fid_counts, "at": at},
        {
            "gate": "quote-context",
            "result": "skipped",
            "reason": "no companion document",
            "counts": {},
            "at": at,
        },
    ]


def write_report(root: Path, review_id: str, persona: str, text: str) -> None:
    folder = root / ".open-maestro" / "reviews" / review_id
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{persona}.md").write_text(text, encoding="utf-8")


def local(dt: datetime) -> str:
    return dt.astimezone().strftime("%Y-%m-%dT%H:%M:%S")


def days_ago(n: int) -> str:
    """Why/What: a ledger ``at`` n days before now, in local time like the
    ledger writes it; fixed dates sort after "now" on a UTC runner early in the
    day. Test: helper."""
    return local(datetime.now().astimezone() - timedelta(days=n))


def seed_review_run(
    root: Path, run_id: str, doc_arg: str, started: datetime, ended: datetime, surface: str
) -> None:
    store = RunRecordStore(root)
    record = RunRecord(id=run_id, surface=surface, prompt=f"--review {doc_arg}", agent="review")  # type: ignore[arg-type]
    record.started = started
    store.open(record)
    record.ended, record.status = ended, RunStatus.FAILED
    store.finalize(record)


def by_id(body: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {r["id"]: r for r in body["reviews"]}


# -- the ledger accessors ---------------------------------------------------------


def test_sha_accessors_agree_with_the_doc_ones(tmp_path: Path) -> None:
    """B1.5 reads stored versions by sha; ``history_sha``/``check_sha`` are
    ``history``/``check`` keyed by the sha (no route reads ``_records``)."""
    ledger = gate_mod.GateLedger(tmp_path / "gates")
    doc = write_doc(tmp_path, "d.md", "x\n")
    ledger.record_counts(doc, "blind-reader", PASS_COUNTS["blind-reader"])
    h = gate_mod.sha(doc)
    assert ledger.history_sha(h) == ledger.history(doc)
    assert ledger.check_sha(h, "deep-review") == ledger.check(doc, "deep-review")
    assert len(ledger.check_sha("0" * 16, "deep-review")) == 3


# -- GET /api/reviews ---------------------------------------------------------------


async def test_reviews_needs_an_initialised_project(tmp_path: Path) -> None:
    async with console_client(tmp_path) as (client, _app):
        resp = await client.get("/api/reviews")
        report = await client.get("/api/reviews/spec-0123456789abcdef/fidelity")
    assert resp.status_code == 404 and resp.json()["error"] == "not_initialized"
    assert report.status_code == 404 and report.json()["error"] == "not_initialized"


async def test_reviews_is_empty_without_reviews(project: Path) -> None:
    write_doc(project, SPEC, "# Spec\n")  # a blueprint doc never reviewed
    async with console_client(project) as (client, _app):
        resp = await client.get("/api/reviews")
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"reviews": []}


async def test_reviews_lists_dirs_and_ledger_versions_across_docs(project: Path) -> None:
    """Several docs: a current review with reports, a stale one (the doc changed
    since), a ledger-only version of another doc, and a dir whose doc is gone."""
    old = write_doc(project, SPEC, "# Spec v1\n")
    old_sha = gate_mod.sha(old)
    write_ledger(project, old_sha, ledger_rows(days_ago(3), fidelity="fail"))
    write_report(project, f"spec-claims-{old_sha}", "fidelity", "old\nRESULT blockers=1\n")
    spec = write_doc(project, SPEC, "# Spec v2\n")
    spec_sha = gate_mod.sha(spec)
    write_ledger(project, spec_sha, ledger_rows(days_ago(2)))
    write_report(project, f"spec-claims-{spec_sha}", "blind-reader", "br\nRESULT correct=10\n")
    write_report(project, f"spec-claims-{spec_sha}", "fidelity", "fid\nRESULT blockers=0\n")
    blueprint = write_doc(project, BLUEPRINT, "# Blueprint\n")
    bp_sha = gate_mod.sha(blueprint)
    write_ledger(project, bp_sha, ledger_rows(days_ago(1))[:1])
    write_report(project, "spec-gone-0123456789abcdef", "fidelity", "gone\n")
    (project / ".open-maestro" / "reviews" / "not-a-review").mkdir()
    outside = project.parent / f"{project.name}-outside"
    outside.mkdir()
    (project / ".open-maestro" / "reviews" / "spec-x-fedcba9876543210").symlink_to(outside)

    async with console_client(project) as (client, _app):
        resp = await client.get("/api/reviews")
    assert resp.status_code == 200, resp.text
    body = ReviewList.model_validate(resp.json()).model_dump(mode="json")
    rows = by_id(body)
    assert set(rows) == {
        f"spec-claims-{old_sha}",
        f"spec-claims-{spec_sha}",
        f"blueprint-claims-{bp_sha}",
        "spec-gone-0123456789abcdef",
    }
    current = rows[f"spec-claims-{spec_sha}"]
    assert (current["doc"], current["sha"], current["profile"]) == (SPEC, spec_sha, "deep-review")
    assert (current["current"], current["stale"], current["gate_passed"]) == (True, False, True)
    assert [(p["persona"], p["result"], p["has_report"]) for p in current["personas"]] == [
        ("blind-reader", "pass", True),
        ("fidelity", "pass", True),
        ("quote-context", "skipped", False),
    ]
    assert current["personas"][2]["reason"] == "no companion document"
    assert current["personas"][0]["counts"] == PASS_COUNTS["blind-reader"]
    stale = rows[f"spec-claims-{old_sha}"]
    assert (stale["doc"], stale["current"], stale["stale"], stale["gate_passed"]) == (
        SPEC,
        False,
        True,
        False,
    )
    ledger_only = rows[f"blueprint-claims-{bp_sha}"]
    assert (ledger_only["doc"], ledger_only["current"], ledger_only["gate_passed"]) == (
        BLUEPRINT,
        True,
        False,
    )
    assert [(p["persona"], p["result"]) for p in ledger_only["personas"]] == [
        ("blind-reader", "pass"),
        ("fidelity", "missing"),
        ("quote-context", "missing"),
    ]
    gone = rows["spec-gone-0123456789abcdef"]
    assert (gone["doc"], gone["current"], gone["stale"], gone["gate_passed"]) == (
        None,
        False,
        False,
        False,
    )
    assert [p["has_report"] for p in gone["personas"]] == [False, True, False]
    assert gone["at"] is not None  # no ledger row: the dir's mtime
    # Newest first: the orphan dir's mtime (now), then by ledger time.
    assert [r["id"] for r in body["reviews"]] == [
        "spec-gone-0123456789abcdef",
        f"blueprint-claims-{bp_sha}",
        f"spec-claims-{spec_sha}",
        f"spec-claims-{old_sha}",
    ]


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="needs time.tzset")
async def test_an_old_naive_ledger_reads_as_local_time(
    project: Path, pin_tz: Callable[[str], None]
) -> None:
    """e2.1 S4 (MAE-273/AC2, DN-e2.1-3): a ledger written before e2.1 holds
    naive local times; the reviews list and the gates rows send them as the
    same instant in UTC ``Z`` (never the naive string), and new rows are ``Z``."""
    pin_tz("Pacific/Auckland")
    spec = write_doc(project, SPEC, "# Spec\n")
    write_ledger(project, gate_mod.sha(spec), ledger_rows("2026-12-03T09:44:00"))
    instant = datetime(2026, 12, 2, 20, 44, tzinfo=UTC)  # 09:44 NZDT (UTC+13)

    async with console_client(project) as (client, _app):
        reviews = (await client.get("/api/reviews")).json()["reviews"]
        rows = (await client.get("/api/gates", params={"doc": SPEC})).json()["rows"]
    assert [r["at"] for r in reviews] == ["2026-12-02T20:44:00Z"]
    persona_at = {r["at"] for r in rows if r["kind"] == "persona"}
    assert persona_at == {"2026-12-02T20:44:00Z"}
    assert datetime.fromisoformat(next(iter(persona_at))) == instant
    gate_mod.GateLedger(gate_mod.default_store(project)).record_counts(
        spec, "blind-reader", PASS_COUNTS["blind-reader"]
    )
    latest = gate_mod.GateLedger(gate_mod.default_store(project)).history_sha(gate_mod.sha(spec))
    assert {r["gate"]: r["at"] for r in latest}["blind-reader"].endswith("Z")


async def test_reviews_show_carried_rows(project: Path) -> None:
    """DN-e2-4: rows ``carry()`` wrote read ``carried`` with ``carried_from``,
    still pass the gate, and link no review run (a carry runs no persona)."""
    ledger = gate_mod.GateLedger(gate_mod.default_store(project))
    old = write_doc(project, "snap/spec-claims.md", "# Spec v1\n")
    for persona, counts in PASS_COUNTS.items():
        ledger.record_counts(old, persona, counts)
    ledger.record_skip(old, "quote-context", "no companion document")
    spec = write_doc(project, SPEC, "# Spec v2\n")
    ledger.carry(old, spec, {"changed": 1, "should_fix": 0, "blockers": 0})
    now = datetime.now().astimezone()
    seed_review_run(
        project, "01CARRY", SPEC, now - timedelta(hours=1), now + timedelta(hours=1), "cli-review"
    )

    rows = by_id({"reviews": list_reviews(project)})
    row = rows[f"spec-claims-{gate_mod.sha(spec)}"]
    assert row["current"] is True and row["gate_passed"] is True
    assert [(p["result"], p["carried_from"]) for p in row["personas"]] == [
        ("carried", gate_mod.sha(old)),
        ("carried", gate_mod.sha(old)),
        ("carried", gate_mod.sha(old)),
    ]
    assert row["run_id"] is None


async def test_reviews_link_the_cli_review_run(project: Path) -> None:
    """MAE-248: a ``cli-review`` record whose ``--review <doc>`` names the
    doc's stem and whose window holds the ledger time is the row's run; a
    REPL run or a review run outside the window is not."""
    spec = write_doc(project, SPEC, "# Spec\n")
    digest = gate_mod.sha(spec)
    at = datetime.now().astimezone().replace(microsecond=0) - timedelta(hours=2)
    write_ledger(project, digest, ledger_rows(local(at)))
    seed_review_run(
        project, "01EARLIER", SPEC, at - timedelta(hours=3), at - timedelta(hours=2), "cli-review"
    )
    seed_review_run(
        project, "01REPL", SPEC, at - timedelta(minutes=5), at + timedelta(minutes=1), "repl"
    )
    seed_review_run(
        project,
        "01OTHER",
        "docs/other.md",
        at - timedelta(minutes=5),
        at + timedelta(minutes=1),
        "cli-review",
    )
    absolute = str(project / SPEC)
    seed_review_run(
        project,
        "01REVIEW",
        absolute,
        at - timedelta(minutes=5),
        at + timedelta(seconds=1),
        "cli-review",
    )

    async with console_client(project) as (client, _app):
        resp = await client.get("/api/reviews")
    (row,) = resp.json()["reviews"]
    assert row["run_id"] == "01REVIEW"


async def test_reviews_filter_by_doc_and_limit(project: Path) -> None:
    spec = write_doc(project, SPEC, "# Spec\n")
    write_ledger(project, gate_mod.sha(spec), ledger_rows(days_ago(3)))
    blueprint = write_doc(project, BLUEPRINT, "# Blueprint\n")
    write_ledger(project, gate_mod.sha(blueprint), ledger_rows(days_ago(2)))

    async with console_client(project) as (client, _app):
        only = await client.get("/api/reviews", params={"doc": f"./{SPEC}"})
        newest = await client.get("/api/reviews", params={"limit": 1})
        outside = await client.get("/api/reviews", params={"doc": "../x.md"})
        gone = await client.get("/api/reviews", params={"doc": "docs/spec-gone.md"})
        zero = await client.get("/api/reviews", params={"limit": 0})
    assert [r["doc"] for r in only.json()["reviews"]] == [SPEC]
    assert [r["doc"] for r in newest.json()["reviews"]] == [BLUEPRINT]
    assert outside.status_code == 422 and outside.json()["error"] == "doc_out_of_scope"
    assert gone.status_code == 404 and gone.json()["error"] == "unknown_doc"
    assert zero.status_code == 422


# -- GET /api/reviews/{review_id}/{persona} ----------------------------------------


async def test_review_report_serves_a_stored_report_redacted(project: Path) -> None:
    """Plan §4.2: any stored review's report, the stale ones included (which
    ``/api/gates/report`` cannot reach); ids are checked, never joined raw."""
    key = "OPENAI_API_KEY=sk-" + "a" * 30
    write_report(
        project, "spec-gone-0123456789abcdef", "fidelity", f"# Fid\n{key}\nRESULT blockers=0\n"
    )

    async with console_client(project) as (client, _app):
        ok = await client.get("/api/reviews/spec-gone-0123456789abcdef/fidelity")
        prefixed = await client.get("/api/reviews/spec-gone-0123456789abcdef/persona:fidelity")
        no_report = await client.get("/api/reviews/spec-gone-0123456789abcdef/blind-reader")
        bad_persona = await client.get("/api/reviews/spec-gone-0123456789abcdef/x")
        bad_id = await client.get("/api/reviews/spec-gone-0123/fidelity")
        unknown = await client.get("/api/reviews/spec-gone-fedcba9876543210/fidelity")
        traversal = await client.get("/api/reviews/..%5C..%5Cspec-0123456789abcdef/fidelity")
        # ``%2F`` decodes to ``/`` before routing: no route, the handler never runs.
        slashed = await client.get("/api/reviews/..%2F..%2Fspec-0123456789abcdef/fidelity")
    assert ok.status_code == 200, ok.text
    report = ReviewReport.model_validate(ok.json())
    assert (report.review_id, report.persona, report.sha) == (
        "spec-gone-0123456789abcdef",
        "fidelity",
        "0123456789abcdef",
    )
    assert report.path == ".open-maestro/reviews/spec-gone-0123456789abcdef/fidelity.md"
    assert "sk-aaaa" not in report.text and "[REDACTED]" in report.text
    assert prefixed.status_code == 200 and prefixed.json()["persona"] == "fidelity"
    for resp in (no_report, bad_persona, bad_id, unknown, traversal):
        assert resp.status_code == 404, resp.text
        assert resp.json()["error"] == "unknown_review"
    assert slashed.status_code == 404 and slashed.json()["error"] == "not_found"


async def test_gate_report_accepts_the_persona_prefix(project: Path) -> None:
    """MAE-257: ``persona=persona:fidelity`` (the ``GateRow.gate`` name) reads
    the same report as ``persona=fidelity``."""
    spec = write_doc(project, SPEC, "# Spec\n")
    write_report(project, f"spec-claims-{gate_mod.sha(spec)}", "fidelity", "fid\n")
    async with console_client(project) as (client, _app):
        plain = await client.get("/api/gates/report", params={"doc": SPEC, "persona": "fidelity"})
        prefixed = await client.get(
            "/api/gates/report", params={"doc": SPEC, "persona": "persona:fidelity"}
        )
        bad = await client.get("/api/gates/report", params={"doc": SPEC, "persona": "persona:x"})
    assert prefixed.status_code == 200, prefixed.text
    assert PersonaReport.model_validate(prefixed.json()) == PersonaReport.model_validate(
        plain.json()
    )
    assert prefixed.json()["persona"] == "fidelity"
    assert bad.status_code == 422 and bad.json()["error"] == "unknown_persona"


# -- critique fix pass: review ids beyond [A-Za-z0-9._-] ---------------------------


@pytest.mark.parametrize("rel", ["docs/spec claims v2.md", "docs/spec-café+δ.md"])
async def test_reviews_list_a_doc_whose_stem_has_spaces_or_unicode(project: Path, rel: str) -> None:
    """``deep_review`` names review dirs ``f"{doc.stem}-{sha}"``, so a stem with a
    space, ``+`` or unicode is a real review id: listed, never a 500."""
    doc = write_doc(project, rel, "# Spec\n")
    digest = gate_mod.sha(doc)
    write_ledger(project, digest, ledger_rows(days_ago(1)))
    async with console_client(project) as (client, _app):
        resp = await client.get("/api/reviews")
    assert resp.status_code == 200, resp.text
    (row,) = resp.json()["reviews"]
    assert (row["id"], row["doc"], row["current"]) == (f"{Path(rel).stem}-{digest}", rel, True)


async def test_a_spaced_stem_review_dir_is_listed_and_readable_by_both_routes(
    project: Path,
) -> None:
    """The listing and ``/api/gates/report`` agree: the dir ``deep_review``
    writes for ``docs/spec claims.md`` is listed and its report is served by
    ``/api/reviews/{id}/{persona}`` and ``/api/gates/report``."""
    rel = "docs/spec claims.md"
    doc = write_doc(project, rel, "# Spec\n")
    review_id = f"spec claims-{gate_mod.sha(doc)}"
    write_report(project, review_id, "fidelity", "fid\n")
    async with console_client(project) as (client, _app):
        listed = await client.get("/api/reviews")
        by_review = await client.get(f"/api/reviews/{review_id}/fidelity")
        by_doc = await client.get("/api/gates/report", params={"doc": rel, "persona": "fidelity"})
    assert listed.status_code == 200, listed.text
    (row,) = listed.json()["reviews"]
    assert row["id"] == review_id and row["doc"] == rel
    assert {p["persona"]: p["has_report"] for p in row["personas"]}["fidelity"] is True
    assert by_review.status_code == 200, by_review.text
    assert by_doc.status_code == 200, by_doc.text
    assert by_review.json()["text"] == by_doc.json()["text"]


async def test_review_ids_that_are_not_reviews_are_skipped(project: Path) -> None:
    """A dir name that is not ``<stem>-<sha16>`` (trailing newline, over-long
    stem) is not a review; the listing skips it rather than failing."""
    reviews = project / ".open-maestro" / "reviews"
    (reviews / ("s" * 101 + "-0123456789abcdef")).mkdir(parents=True)
    (reviews / "spec-0123456789abcdef\n").mkdir()
    async with console_client(project) as (client, _app):
        resp = await client.get("/api/reviews")
    assert resp.status_code == 200 and resp.json() == {"reviews": []}


# -- critique fix pass: report hardening -------------------------------------------


async def test_review_report_refuses_symlinks_and_odd_ids(project: Path) -> None:
    """A symlinked report (even to another stored report) is not served; an
    over-long id or one the OS refuses as a path is 404 ``unknown_review``,
    never a 500."""
    write_report(project, "spec-0123456789abcdef", "fidelity", "real\n")
    linked = project / ".open-maestro" / "reviews" / "spec-fedcba9876543210"
    linked.mkdir()
    (linked / "fidelity.md").symlink_to(linked.parent / "spec-0123456789abcdef" / "fidelity.md")
    (linked.parent / "spec-1111111111111111").symlink_to(linked.parent / "spec-0123456789abcdef")
    huge = "\U0001f600" * 100 + "-0123456789abcdef"  # 117 chars, 417 bytes: ENAMETOOLONG
    async with console_client(project) as (client, _app):
        ok = await client.get("/api/reviews/spec-0123456789abcdef/fidelity")
        refused = [
            await client.get("/api/reviews/spec-fedcba9876543210/fidelity"),
            await client.get("/api/reviews/spec-1111111111111111/fidelity"),
            await client.get(f"/api/reviews/{'a' * 300}-0123456789abcdef/fidelity"),
            await client.get(f"/api/reviews/{huge}/fidelity"),
            await client.get("/api/gates/report", params={"doc": SPEC, "persona": "fidelity"}),
        ]
    assert ok.status_code == 200, ok.text
    for resp in refused[:4]:
        assert resp.status_code == 404, resp.text
        assert resp.json()["error"] == "unknown_review"
    assert refused[4].status_code == 404  # no such doc: unknown_doc, not a 500


async def test_review_report_bounds_what_a_404_echoes(project: Path) -> None:
    """v4.2.0 scan V2-04 / MAE-262: ``persona`` is at most 64 chars (422);
    an id over ``REVIEW_ID_MAX`` is echoed cut to 100 chars plus an ellipsis,
    an id within it in full."""
    long_id = "a" * 300 + "-0123456789abcdef"
    short_id = "spec-gone-fedcba9876543210"
    async with console_client(project) as (client, _app):
        long_persona = await client.get(f"/api/reviews/{short_id}/{'p' * 65}")
        max_persona = await client.get(f"/api/reviews/{short_id}/{'p' * 64}")
        over = await client.get(f"/api/reviews/{long_id}/fidelity")
        within = await client.get(f"/api/reviews/{short_id}/fidelity")
    assert long_persona.status_code == 422, long_persona.text
    assert long_persona.json()["error"] == "invalid_request"
    assert "p" * 65 not in long_persona.text
    assert max_persona.status_code == 404 and max_persona.json()["persona"] == "p" * 64
    assert over.status_code == 404 and over.json()["error"] == "unknown_review"
    assert over.json()["review_id"] == "a" * 100 + "…"
    assert "a" * 101 not in over.text
    assert within.status_code == 404 and within.json()["review_id"] == short_id
    assert short_id in within.json()["detail"]


# -- critique fix pass: scan cost ---------------------------------------------------


def test_list_reviews_parses_each_record_once(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Scan cost: ``_review_doc`` runs once per retained record per request, not
    once per (review, record) pair."""
    from open_maestro.review import listing

    calls: list[str] = []
    real = listing._review_doc

    def counting(root: Path, record: RunRecord) -> str | None:
        calls.append(record.id)
        return real(root, record)

    monkeypatch.setattr(listing, "_review_doc", counting)
    at = datetime.now().astimezone().replace(microsecond=0) - timedelta(hours=2)
    for i, rel in enumerate((SPEC, BLUEPRINT, "docs/spec-three.md")):
        doc = write_doc(project, rel, f"# {i}\n")
        write_ledger(project, gate_mod.sha(doc), ledger_rows(local(at - timedelta(hours=i))))
        write_report(project, f"spec-gone{i}-{i:016x}", "fidelity", "x\n")
        seed_review_run(
            project, f"01R{i}", rel, at - timedelta(hours=9), at - timedelta(hours=8), "cli-review"
        )
    entries = list_reviews(project)
    assert len(entries) == 6
    assert sorted(calls) == ["01R0", "01R1", "01R2"]


# -- critique fix pass: exact run linking ------------------------------------------


def seed_stamped_run(
    root: Path, run_id: str, doc: str, digest: str, started: datetime, ended: datetime | None
) -> None:
    """Why/What: a ``cli-review`` record stamped with ``review_doc``/``review_sha``
    (as ``open_record`` writes them); ``ended=None`` leaves it running."""
    store = RunRecordStore(root)
    record = RunRecord(id=run_id, surface="cli-review", prompt=f"--review {doc}", agent="review")
    record.started, record.review_doc, record.review_sha = started, doc, digest
    store.open(record)
    if ended is not None:
        record.ended, record.status = ended, RunStatus.COMPLETED
        store.finalize(record)


def test_open_record_stamps_the_reviewed_doc(tmp_path: Path) -> None:
    """``maestro --review`` stamps the doc's project-relative path and sha16 on
    its record; a doc outside the project gets neither."""
    from open_maestro.review.run_record import open_record

    doc = write_doc(tmp_path, SPEC, "# Spec\n")
    rec = open_record("A", SPEC, None, tmp_path)
    assert (rec.review_doc, rec.review_sha) == (SPEC, gate_mod.sha(doc))
    assert open_record("B", str(doc), None, tmp_path).review_doc == SPEC
    outside = open_record("C", str(tmp_path.parent / "x.md"), None, tmp_path)
    assert (outside.review_doc, outside.review_sha) == (None, None)
    assert open_record("D", SPEC, None).review_doc is None


async def test_reviews_prefer_the_stamped_run(project: Path) -> None:
    """An exact ``review_sha``/``review_doc`` match wins over an unstamped
    record whose window is closer to the ledger time; a stamped record of
    other bytes never window-matches."""
    spec = write_doc(project, SPEC, "# Spec\n")
    digest = gate_mod.sha(spec)
    at = datetime.now().astimezone().replace(microsecond=0) - timedelta(hours=2)
    write_ledger(project, digest, ledger_rows(local(at)))
    seed_stamped_run(
        project, "01EXACT", SPEC, digest, at - timedelta(hours=1), at - timedelta(hours=1)
    )
    seed_stamped_run(project, "01OTHERSHA", SPEC, "f" * 16, at - timedelta(minutes=1), at)
    seed_review_run(project, "01WINDOW", SPEC, at - timedelta(minutes=1), at, "cli-review")
    async with console_client(project) as (client, _app):
        resp = await client.get("/api/reviews")
    (row,) = resp.json()["reviews"]
    assert row["run_id"] == "01EXACT"


async def test_reviews_do_not_cross_link_same_stem_docs(project: Path) -> None:
    """Window matching (records without the stamp) compares the full doc
    path: a review of ``notes/spec-claims.md`` is not ``docs/spec-claims.md``'s run."""
    spec = write_doc(project, SPEC, "# Spec\n")
    write_doc(project, "notes/spec-claims.md", "# Other\n")
    at = datetime.now().astimezone().replace(microsecond=0) - timedelta(hours=2)
    write_ledger(project, gate_mod.sha(spec), ledger_rows(local(at)))
    seed_review_run(
        project, "01NOTES", "notes/spec-claims.md", at - timedelta(minutes=1), at, "cli-review"
    )
    async with console_client(project) as (client, _app):
        resp = await client.get("/api/reviews")
    (row,) = resp.json()["reviews"]
    assert (row["doc"], row["run_id"]) == (SPEC, None)


async def test_reviews_ignore_a_stale_running_record(project: Path) -> None:
    """A ``running`` record with no ``ended`` older than ``OPEN_RUN_MAX`` was
    orphaned: it no longer matches every later review; a young one does."""
    spec = write_doc(project, SPEC, "# Spec\n")
    blueprint = write_doc(project, BLUEPRINT, "# Blueprint\n")
    now = datetime.now().astimezone().replace(microsecond=0)
    write_ledger(project, gate_mod.sha(spec), ledger_rows(local(now - timedelta(minutes=30))))
    write_ledger(project, gate_mod.sha(blueprint), ledger_rows(local(now - timedelta(minutes=5))))
    store = RunRecordStore(project)
    for run_id, doc, started in (
        ("01ORPHAN", SPEC, now - timedelta(hours=2)),
        ("01LIVE", BLUEPRINT, now - timedelta(minutes=10)),
    ):
        record = RunRecord(
            id=run_id, surface="cli-review", prompt=f"--review {doc}", agent="review"
        )
        record.started = started
        store.open(record)
    async with console_client(project) as (client, _app):
        resp = await client.get("/api/reviews")
    runs = {r["doc"]: r["run_id"] for r in resp.json()["reviews"]}
    assert runs == {SPEC: None, BLUEPRINT: "01LIVE"}
