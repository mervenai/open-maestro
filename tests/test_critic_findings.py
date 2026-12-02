"""Critic output parsing for the gate event (e2 slice B1.2; DN-e2-5, CB-2, MAE-204).

``parse_findings`` feeds ``chain.critic_gate`` and the run record and is
uncapped; ``extract_findings`` stays the REPL's 6-line summary.
``parse_verdict`` also reads a bare ``VERDICT: BLOCK`` line (qa-003 round 3 D-4).
"""

from __future__ import annotations

from open_maestro.orchestrator.critic import (
    extract_findings,
    gate_event,
    normalize_verdict,
    parse_findings,
    parse_verdict,
)

NINE_ROW_TABLE = "\n".join(
    [
        "## Verdict: BLOCK",
        "",
        "## Findings",
        "",
        "| Severity | File | Line | Issue | Fix |",
        "|----------|------|------|-------|-----|",
        *[
            f"| HIGH | src/mod{i}.py | {10 * i} | issue number {i} | fix number {i} |"
            for i in range(1, 10)
        ],
        "",
        "## Required Changes",
        "",
        "1. do the thing",
    ]
)

#: The chain's critic step in the qa-003 round 3 paid UAT (D-4,
#: docs/qa/e1-console-mvp-uat-playbook.md:143): no ``## Verdict:`` heading.
ROUND3_D4 = (
    "I reviewed the intake synthesis step.\n\n"
    "VERDICT: BLOCK\n\n"
    "CRITICAL `docs/intake/synthesis-2026-12-01.md` — Required output artifact "
    "was never persisted\n"
)


class TestParseFindings:
    def test_all_nine_rows_and_no_header_or_separator(self) -> None:
        findings = parse_findings(NINE_ROW_TABLE)
        assert len(findings) == 9
        assert findings[0] == {
            "loc": "src/mod1.py:10",
            "text": "HIGH — issue number 1 — fix number 1",
        }
        assert findings[8]["loc"] == "src/mod9.py:90"
        texts = " ".join(f["text"] for f in findings)
        assert "Severity" not in texts and "---" not in texts
        assert "do the thing" not in texts  # stops at the next heading

    def test_extract_findings_is_unchanged_for_the_repl(self) -> None:
        lines = extract_findings(NINE_ROW_TABLE)
        assert len(lines) == 6
        assert lines[0].startswith("| Severity")
        assert lines[1].startswith("|---")

    def test_bullets_take_the_first_file_line_as_loc(self) -> None:
        text = "## Verdict: BLOCK\n\n## Findings\n- hardcoded secret in src/app.py:12\n- vague"
        assert parse_findings(text) == [
            {"loc": "src/app.py:12", "text": "hardcoded secret in src/app.py:12"},
            {"text": "vague"},
        ]

    def test_table_without_a_file_column_finds_a_path_cell(self) -> None:
        text = "## Findings\n| Where | What |\n|---|---|\n| `docs/a.md:3` | stale cite |\n"
        assert parse_findings(text) == [{"loc": "docs/a.md:3", "text": "stale cite"}]

    def test_a_url_is_not_a_loc(self) -> None:
        assert parse_findings("## Findings\n- see http://example.com:8080") == [
            {"text": "see http://example.com:8080"}
        ]

    def test_file_column_with_a_line_is_not_doubled(self) -> None:
        text = "## Findings\n| File | Line | Issue |\n|---|---|---|\n| a.py:12 | 12 | bad |\n"
        assert parse_findings(text) == [{"loc": "a.py:12", "text": "bad"}]

    def test_a_huge_line_parses_quickly(self) -> None:
        import time

        line = "x" * 20_000 + " src/app.py:3"
        started = time.perf_counter()
        (finding,) = parse_findings(f"## Findings\n- {line}\n")
        assert time.perf_counter() - started < 0.5
        assert finding["text"] == line and "loc" not in finding  # loc past the search window

    def test_findings_under_severity_subheadings(self) -> None:
        """A deeper heading (### P0) stays inside ## Findings (e2 B1.2 review)."""
        text = (
            "## Findings\n### P0\n- a.py:1 bad\n### P1\n- b.py:2 worse\n"
            "### P2\n- nit in c.md\n## Verdict: BLOCK\n- not a finding d.py:4\n"
        )
        assert parse_findings(text) == [
            {"loc": "a.py:1", "text": "a.py:1 bad"},
            {"loc": "b.py:2", "text": "b.py:2 worse"},
            {"text": "nit in c.md"},
        ]

    def test_a_same_or_higher_heading_ends_the_section(self) -> None:
        text = "### Findings\n- a.py:1 bad\n### Notes\n- b.py:2\n"
        assert parse_findings(text) == [{"loc": "a.py:1", "text": "a.py:1 bad"}]
        text = "### Findings\n- a.py:1 bad\n# Summary\n- b.py:2\n"
        assert parse_findings(text) == [{"loc": "a.py:1", "text": "a.py:1 bad"}]

    def test_table_without_leading_pipes(self) -> None:
        text = (
            "## Findings\n"
            "Severity | File | Line | Issue\n"
            "---|---|---|---\n"
            "P0 | src/a.py | 3 | crash\n"
            "P1 | docs/b.md | 7 | stale cite\n"
            "\n"
            "- trailing note in c.py:9\n"
        )
        assert parse_findings(text) == [
            {"loc": "src/a.py:3", "text": "P0 — crash"},
            {"loc": "docs/b.md:7", "text": "P1 — stale cite"},
            {"loc": "c.py:9", "text": "trailing note in c.py:9"},
        ]

    def test_aligned_separator_and_horizontal_rule(self) -> None:
        text = "## Findings\nFile | Issue\n:--- | ---:\na.py:1 | bad\n---\n- b.py:2 x\n"
        assert parse_findings(text) == [
            {"loc": "a.py:1", "text": "bad"},
            {"loc": "b.py:2", "text": "b.py:2 x"},
        ]

    def test_no_findings_section_or_none_row(self) -> None:
        assert parse_findings("## Verdict: APPROVE\n\nNo issues found.") == []
        assert parse_findings("## Findings\n\nNone.\n") == []
        assert parse_findings("") == []


class TestParseVerdict:
    def test_heading_form_still_parses(self) -> None:
        assert parse_verdict("## Verdict: APPROVE") == "APPROVE"
        assert parse_verdict("text\n## Verdict: warn\n") == "WARN"

    def test_round3_d4_bare_verdict_line(self) -> None:
        assert parse_verdict(ROUND3_D4) == "BLOCK"

    def test_bare_line_variants(self) -> None:
        assert parse_verdict("**VERDICT: BLOCK**") == "BLOCK"
        assert parse_verdict("Verdict - WARN (two HIGH findings)") == "WARN"
        assert parse_verdict("> verdict: approve") == "APPROVE"

    def test_list_marker_bold_and_final_prefixes(self) -> None:
        assert parse_verdict("- **Verdict:** BLOCK") == "BLOCK"
        assert parse_verdict("1. Verdict: BLOCK") == "BLOCK"
        assert parse_verdict("Final verdict: BLOCK") == "BLOCK"
        assert parse_verdict("* Overall verdict - warn") == "WARN"

    def test_template_echo_is_not_a_verdict(self) -> None:
        assert parse_verdict("Verdict: APPROVE | WARN | BLOCK") is None
        assert parse_verdict("- Verdict: APPROVE, WARN or BLOCK") is None
        # The echo is skipped; a later real verdict line still counts.
        assert parse_verdict("Verdict: APPROVE | WARN | BLOCK\n\nVerdict: WARN") == "WARN"

    def test_heading_wins_over_an_earlier_bare_line(self) -> None:
        assert parse_verdict("Verdict: WARN\n\n## Verdict: BLOCK") == "BLOCK"

    def test_prose_mention_is_not_a_verdict(self) -> None:
        assert parse_verdict("The verdict is BLOCK if anything is CRITICAL.") is None
        assert parse_verdict("no verdict here") is None


def test_one_verdict_rank_for_chain_and_record() -> None:
    from open_maestro.orchestrator.chain import worst_verdict as chain_worst
    from open_maestro.turns.critic_gates import verdict_rank, worst_verdict

    assert [verdict_rank(v) for v in ("approve", "PASS", "warn", "BLOCK", "maybe")] == [
        0,
        0,
        1,
        2,
        1,
    ]
    for verdicts in (["APPROVE", "WARN"], ["PASS", "BLOCK", None], ["approve"]):
        assert normalize_verdict(chain_worst(verdicts)) == worst_verdict(verdicts)
    assert chain_worst(["APPROVE"]) == "APPROVE"  # the chain keeps the critic's word


def test_normalize_verdict() -> None:
    assert normalize_verdict("APPROVE") == "PASS"
    assert normalize_verdict(" warn ") == "WARN"
    assert normalize_verdict("garbage") is None
    assert normalize_verdict(None) is None


def test_gate_event_payload() -> None:
    event = gate_event(
        verdict="APPROVE",
        scope="chain",
        step=1,
        total=2,
        step_agent="engineer",
        files=["src/app.py"],
        review_text="## Findings\n- nit in src/app.py:3",
    )
    assert event == {
        "verdict": "PASS",
        "critic": "code-critic",
        "scope": "chain",
        "mode": "advisory",
        "step": 1,
        "total": 2,
        "step_agent": "engineer",
        "files": ["src/app.py"],
        "findings": [{"loc": "src/app.py:3", "text": "nit in src/app.py:3"}],
    }
    turn = gate_event(
        verdict="WARN",
        critic="artifact-critic",
        scope="turn",
        step_agent="research",
        files=["docs/a.md"],
        review_text="",
        review_path="docs/reviews/x.md",
    )
    assert "step" not in turn and turn["review_path"] == "docs/reviews/x.md"
