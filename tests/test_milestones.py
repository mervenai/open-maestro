"""Tests for the milestone-guided lifecycle module."""

from __future__ import annotations

import json
from datetime import date
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread

import pytest
import yaml

from open_maestro.milestones import (
    Blocker,
    Epic,
    Milestone,
    MilestoneDetector,
    MilestoneStatus,
)
from open_maestro.milestones.auto_populate import _build_work_epic, _parse_epics
from open_maestro.milestones.commands import (
    format_prompt_context,
    handle_blocker_command,
    handle_complete_command,
    handle_next_command,
    handle_track_command,
)
from open_maestro.milestones.dashboard import (
    export_dashboard_html,
    export_dashboard_json,
    export_dashboard_markdown,
)
from open_maestro.milestones.publisher import DashboardPublisher, PublishError
from open_maestro.milestones.server import serve_dashboard, stop_dashboard_server
from open_maestro.milestones.store import (
    MilestoneNotInitialized,
    MilestoneStore,
    _normalize_project_id,
)
from open_maestro.milestones.supabase_publisher import (
    SupabaseDashboardPublisher,
    load_project_token,
    save_project_token,
)
from open_maestro.milestones.templates import default_software_template


class TestModels:
    def test_milestone_completion_status(self):
        m = Milestone(id="m1", name="Test", order=1, weight=10, status=MilestoneStatus.COMPLETED)
        assert m.completion() == 100

        m.status = MilestoneStatus.NOT_STARTED
        assert m.completion() == 0

        m.status = MilestoneStatus.IN_PROGRESS
        assert m.completion() == 50

    def test_invalid_dates(self):
        with pytest.raises(ValueError):
            Milestone(
                id="m1",
                name="Test",
                order=1,
                weight=10,
                started_at=date(2026, 7, 10),
                completed_at=date(2026, 7, 1),
            )

    def test_epic_completion_averaged_across_milestones(self):
        epic = Epic(
            id="e1",
            name="Epic",
            order=1,
            milestones=[
                Milestone(id="m1", name="M1", order=1, weight=10, status=MilestoneStatus.COMPLETED),
                Milestone(
                    id="m2", name="M2", order=2, weight=10, status=MilestoneStatus.NOT_STARTED
                ),
            ],
        )
        assert epic.completion() == 50

    def test_duplicate_milestone_orders_in_epic(self):
        with pytest.raises(ValueError):
            Epic(
                id="e1",
                name="Epic",
                order=1,
                milestones=[
                    Milestone(id="m1", name="M1", order=1, weight=10),
                    Milestone(id="m2", name="M2", order=1, weight=10),
                ],
            )


class TestMilestonePlan:
    def test_default_template(self):
        plan = default_software_template("test-project")
        assert plan.project_id == "test-project"
        assert len(plan.epics) == 1
        assert plan.epics[0].id == "default"
        assert len(plan.epics[0].milestones) == 8
        assert plan.epics[0].milestones[0].id == "intake-discovery"
        assert plan.summary.overall_completion == 0

    def test_summary_recomputed(self):
        plan = default_software_template("test-project")
        plan.epics[0].milestones[0].status = MilestoneStatus.COMPLETED
        plan._recompute_summary()
        assert plan.summary.overall_completion == 10
        assert plan.summary.current_milestone_ids == []
        assert plan.summary.next_milestone_ids == ["default/execution-planning"]

    def test_overlapping_milestones(self):
        plan = default_software_template("test-project")
        plan.epics[0].milestones[4].status = MilestoneStatus.IN_PROGRESS  # implementation
        plan.epics[0].milestones[5].status = MilestoneStatus.IN_PROGRESS  # qa
        plan._recompute_summary()
        assert set(plan.summary.current_milestone_ids) == {
            "default/implementation",
            "default/qa-integration",
        }

    def test_blocker_rollup(self):
        plan = default_software_template("test-project")
        plan.epics[0].milestones[4].status = MilestoneStatus.BLOCKED
        plan.epics[0].milestones[4].blockers.append(
            Blocker(
                description="Missing test env",
                epic_id="default",
                milestone_id="implementation",
            )
        )
        plan._recompute_summary()
        assert len(plan.summary.active_blockers) == 1
        assert plan.summary.active_blockers[0].epic_id == "default"
        assert plan.summary.active_blockers[0].milestone_id == "implementation"

    def test_get_milestone(self):
        plan = default_software_template("test-project")
        assert plan.get_milestone("default", "implementation") is not None
        assert plan.get_milestone("default", "missing") is None

    def test_find_milestone(self):
        plan = default_software_template("test-project")
        epic, milestone = plan.find_milestone("implementation")
        assert epic.id == "default"
        assert milestone.id == "implementation"
        assert plan.find_milestone("missing") is None


class TestMilestoneStore:
    def test_creates_default_template(self, tmp_path):
        store = MilestoneStore(tmp_path)
        assert not store.exists()
        plan = store.load()
        assert store.exists()
        assert plan.project_id == tmp_path.name
        assert len(plan.epics) == 1
        assert len(plan.epics[0].milestones) == 8

    def test_load_without_create_raises_and_writes_nothing(self, tmp_path):
        """MAE-115: a read-only load must not bootstrap a plan."""
        store = MilestoneStore(tmp_path)
        with pytest.raises(MilestoneNotInitialized) as exc:
            store.load(create_if_missing=False)
        assert isinstance(exc.value, FileNotFoundError)
        assert str(store.file_path) in str(exc.value)
        assert list(tmp_path.iterdir()) == []

    def test_load_default_still_creates_plan(self, tmp_path):
        """MAE-115: default arguments keep the create-on-load behaviour."""
        store = MilestoneStore(tmp_path)
        plan = store.load()
        assert store.file_path.is_file()
        assert plan.project_id == tmp_path.name

    def test_load_without_create_reads_existing_plan(self, tmp_path):
        store = MilestoneStore(tmp_path)
        created = store.load()
        before = store.file_path.read_bytes()
        loaded = store.load(create_if_missing=False)
        assert loaded.project_id == created.project_id
        assert [e.id for e in loaded.epics] == [e.id for e in created.epics]
        assert store.file_path.read_bytes() == before

    def test_roundtrip(self, tmp_path):
        store = MilestoneStore(tmp_path)
        plan = store.load()
        plan.epics[0].milestones[0].status = MilestoneStatus.COMPLETED
        # Persist without store.update(): update() auto-populates work epics once
        # intake-discovery is complete (covered by TestEpicParser / _build_work_epic
        # tests). This test isolates save/load persistence of a single-epic plan.
        plan._recompute_summary()
        store.save(plan)

        loaded = store.load()
        assert loaded.epics[0].milestones[0].status == MilestoneStatus.COMPLETED
        # Default plan: 8 milestones, weights summing to 100; intake-discovery
        # (weight 10) complete => 10/100 = 10%.
        assert loaded.summary.overall_completion == 10

    def test_export_dashboard(self, tmp_path):
        store = MilestoneStore(tmp_path)
        plan = store.load()
        plan.epics[0].milestones[0].status = MilestoneStatus.COMPLETED
        plan.epics[0].milestones[1].status = MilestoneStatus.IN_PROGRESS
        # Persist without store.update(): update() would auto-populate work epics
        # once intake-discovery is complete (that expansion is covered separately).
        plan._recompute_summary()
        store.save(plan)

        dashboard = store.export_dashboard(plan)
        assert dashboard["project_id"] == tmp_path.name
        # intake completed (10) + execution in-progress at 50% (5)
        assert dashboard["overall_completion"] == 15
        assert len(dashboard["epics"]) == 1
        assert dashboard["current_milestone"] == ["default/execution-planning"]

    def test_yaml_format(self, tmp_path):
        store = MilestoneStore(tmp_path)
        store.load()
        raw = yaml.safe_load(store.file_path.read_text())
        assert raw["project_id"] == tmp_path.name
        assert raw["schema_version"] == "2.0"
        assert len(raw["epics"]) == 1
        assert len(raw["epics"][0]["milestones"]) == 8

    def test_rejects_old_schema(self, tmp_path):
        store = MilestoneStore(tmp_path)
        store.open_maestro_dir.mkdir(parents=True, exist_ok=True)
        store.file_path.write_text(
            yaml.safe_dump(
                {
                    "project_id": tmp_path.name,
                    "schema_version": "1.0",
                    "milestones": [{"id": "m1", "name": "M1", "order": 1, "weight": 10}],
                }
            ),
            encoding="utf-8",
        )
        with pytest.raises(RuntimeError):
            store.load()

    def test_project_id_normalization(self, tmp_path):
        project = tmp_path / "M3 Budget Upload"
        project.mkdir()
        store = MilestoneStore(project)
        plan = store.load()
        assert plan.project_id == "m3-budget-upload"


def test_normalize_project_id():
    assert _normalize_project_id("M3BudgetUpload") == "m3budgetupload"
    assert _normalize_project_id("My Project.Name") == "my-project-name"
    assert _normalize_project_id("---") == "project"


class TestMilestoneCommands:
    def test_next_shows_current_milestones(self, tmp_path):
        store = MilestoneStore(tmp_path)
        plan = store.load()
        plan.epics[0].milestones[2].status = MilestoneStatus.IN_PROGRESS
        store.update(plan)

        result = handle_next_command(tmp_path)
        assert "Design Blueprint" in result
        assert "Exit criteria:" in result

    def test_next_shows_next_when_nothing_in_progress(self, tmp_path):
        store = MilestoneStore(tmp_path)
        store.load()
        result = handle_next_command(tmp_path)
        assert "Intake & Discovery" in result

    def test_complete_mark_milestone_completed(self, tmp_path):
        store = MilestoneStore(tmp_path)
        plan = store.load()
        (tmp_path / "requirements").mkdir()
        (tmp_path / "requirements" / "PRD.md").write_text("PRD")
        _write_synthesis(tmp_path)

        result = handle_complete_command(tmp_path, ["intake-discovery"])
        assert "completed" in result
        plan = store.load()
        assert plan.get_milestone("default", "intake-discovery").status == MilestoneStatus.COMPLETED

    def test_complete_warns_when_artifacts_missing(self, tmp_path):
        store = MilestoneStore(tmp_path)
        store.load()
        result = handle_complete_command(tmp_path, ["intake-discovery"])
        assert "Not all required artifacts" in result

    def test_complete_force_overrides_warning(self, tmp_path):
        store = MilestoneStore(tmp_path)
        store.load()
        result = handle_complete_command(tmp_path, ["intake-discovery", "--force", "signed", "off"])
        assert "completed" in result

    def test_complete_with_epic_prefix(self, tmp_path):
        store = MilestoneStore(tmp_path)
        store.load()
        result = handle_complete_command(
            tmp_path, ["default/intake-discovery", "--force", "signed off"]
        )
        assert "completed" in result
        plan = store.load()
        assert plan.get_milestone("default", "intake-discovery").status == MilestoneStatus.COMPLETED

    def test_blocker_records_blocker(self, tmp_path):
        store = MilestoneStore(tmp_path)
        store.load()
        result = handle_blocker_command(tmp_path, ["implementation", "Missing test env"])
        assert "Recorded blocker" in result
        plan = store.load()
        assert len(plan.summary.active_blockers) == 1

    def test_track_updates_milestone_status(self, tmp_path):
        store = MilestoneStore(tmp_path)
        store.load()
        result = handle_track_command(tmp_path, ["design-blueprint", "in_progress"])
        assert "Updated milestone" in result
        plan = store.load()
        assert (
            plan.get_milestone("default", "design-blueprint").status == MilestoneStatus.IN_PROGRESS
        )

    def test_prompt_context_includes_current_milestones(self, tmp_path):
        store = MilestoneStore(tmp_path)
        plan = store.load()
        plan.epics[0].milestones[2].status = MilestoneStatus.IN_PROGRESS
        store.update(plan)

        context = format_prompt_context(tmp_path)
        assert "Project milestone context" in context
        assert "Design Blueprint" in context

    def test_prompt_context_marks_names_as_process_labels(self, tmp_path):
        """MSTRO-124: epic/milestone names must not be read as subject matter."""
        store = MilestoneStore(tmp_path)
        plan = store.load()
        plan.epics[0].milestones[2].status = MilestoneStatus.IN_PROGRESS
        store.update(plan)

        context = format_prompt_context(tmp_path)
        assert "workflow stage, not the subject" in context
        assert "never describe or design the milestone-tracking tooling" in context

    def test_prompt_context_empty_when_no_plan(self, tmp_path):
        context = format_prompt_context(tmp_path / "nonexistent")
        assert context == ""


class TestMilestoneDetector:
    def test_detects_required_artifact(self, tmp_path):
        store = MilestoneStore(tmp_path)
        plan = store.load()
        # Create a requirements file to satisfy intake-discovery.
        (tmp_path / "requirements").mkdir()
        (tmp_path / "requirements" / "PRD.md").write_text("PRD")
        _write_synthesis(tmp_path)

        detector = MilestoneDetector(tmp_path)
        suggestions = detector.detect(plan)
        by_key = {(s.epic_id, s.milestone_id): s for s in suggestions}
        assert by_key[("default", "intake-discovery")].suggested_status == MilestoneStatus.COMPLETED

    def test_detects_in_progress(self, tmp_path):
        store = MilestoneStore(tmp_path)
        plan = store.load()
        # Create only one required artifact for design-blueprint.
        (tmp_path / "docs").mkdir()
        (tmp_path / "docs" / "blueprint.md").write_text("blueprint")

        detector = MilestoneDetector(tmp_path)
        suggestions = detector.detect(plan)
        by_key = {(s.epic_id, s.milestone_id): s for s in suggestions}
        assert (
            by_key[("default", "design-blueprint")].suggested_status == MilestoneStatus.IN_PROGRESS
        )

    def test_ordering_constraint_prevents_later_complete(self, tmp_path):
        store = MilestoneStore(tmp_path)
        plan = store.load()
        # Only QA artifacts present, no earlier milestones.
        (tmp_path / "docs").mkdir()
        (tmp_path / "docs" / "qa").mkdir()
        (tmp_path / "docs" / "qa" / "report.md").write_text("report")

        detector = MilestoneDetector(tmp_path)
        suggestions = detector.detect(plan)
        by_key = {(s.epic_id, s.milestone_id): s for s in suggestions}
        assert by_key[("default", "qa-integration")].suggested_status == MilestoneStatus.IN_PROGRESS

    def test_apply_suggestions_confirmed_only(self, tmp_path):
        store = MilestoneStore(tmp_path)
        plan = store.load()
        (tmp_path / "requirements").mkdir()
        (tmp_path / "requirements" / "PRD.md").write_text("PRD")
        _write_synthesis(tmp_path)

        detector = MilestoneDetector(tmp_path)
        suggestions = detector.detect(plan)
        plan = detector.apply_suggestions(
            plan, suggestions, confirmed_ids={"default/intake-discovery"}
        )
        assert plan.get_milestone("default", "intake-discovery").status == MilestoneStatus.COMPLETED
        assert (
            plan.get_milestone("default", "execution-planning").status
            == MilestoneStatus.NOT_STARTED
        )

    def test_detected_flag_set_on_artifacts(self, tmp_path):
        store = MilestoneStore(tmp_path)
        plan = store.load()
        (tmp_path / "requirements").mkdir()
        (tmp_path / "requirements" / "PRD.md").write_text("PRD")

        detector = MilestoneDetector(tmp_path)
        detector.detect(plan)
        milestone = plan.get_milestone("default", "intake-discovery")
        assert any(a.path == "requirements/*" and a.detected for a in milestone.artifacts)

    def test_no_git_history_does_not_crash(self, tmp_path):
        detector = MilestoneDetector(tmp_path)
        assert detector.git_commit_dates() == []


class TestDashboard:
    def test_json_export(self, tmp_path):
        store = MilestoneStore(tmp_path)
        plan = store.load()
        plan.epics[0].milestones[0].status = MilestoneStatus.COMPLETED
        # Persist without store.update() so the single default epic is not
        # auto-populated into work epics (expansion covered by TestEpicParser).
        plan._recompute_summary()
        store.save(plan)
        data = json.loads(export_dashboard_json(plan))
        assert data["project_id"] == tmp_path.name
        assert data["overall_completion"] == 10
        # The single default epic becomes the process_track; work epics (data["epics"])
        # only appear after auto-population. The 8 lifecycle milestones live here.
        assert data["epics"] == []
        assert len(data["process_track"]["milestones"]) == 8

    def test_markdown_export(self, tmp_path):
        store = MilestoneStore(tmp_path)
        plan = store.load()
        plan.epics[0].milestones[0].status = MilestoneStatus.COMPLETED
        # Persist without store.update() to keep the single-epic plan (no
        # auto-populated work epics); intake-discovery complete => 10%.
        plan._recompute_summary()
        store.save(plan)
        md = export_dashboard_markdown(plan)
        assert "# Test" in md or "Project Dashboard" in md
        assert "Overall completion:** 10%" in md
        assert "Intake & Discovery" in md
        assert "Epics" in md

    def test_zero_blockers_render_explicit_section(self, tmp_path):
        """Transparency: an empty blocker list must render an explicit
        zero-state, never silently omit the section (a missing heading
        reads as 'not tracked')."""
        store = MilestoneStore(tmp_path)
        plan = store.load()
        html = export_dashboard_html(plan)
        assert "<h2>Active Blockers</h2>" in html
        assert "No active blockers recorded." in html
        md = export_dashboard_markdown(plan)
        assert "## Active Blockers" in md
        assert "No active blockers recorded." in md

    def test_html_export_uses_merven_colors(self, tmp_path):
        store = MilestoneStore(tmp_path)
        plan = store.load()
        html = export_dashboard_html(plan)
        assert "#02040b" in html  # merven background
        assert "#00bfaf" in html  # merven primary teal
        assert "Inter" in html  # merven font
        assert "Project progress dashboard" in html

    def test_html_escapes_content(self, tmp_path):
        store = MilestoneStore(tmp_path)
        plan = store.load()
        plan.project_id = "test"
        plan.epics[0].milestones[0].name = "<script>alert('xss')</script>"
        html = export_dashboard_html(plan)
        assert "<script>" not in html
        assert "&lt;script&gt;" in html

    def test_milestone_bar_class_matches_css_selectors(self, tmp_path):
        """Every emitted milestone-bar status class must have a CSS ::before rule.

        Regression guard for the class/selector mismatch where the bar class was
        hyphenated (``in-progress``) but the selectors were underscored
        (``.in_progress``), so in-progress/not-started bars silently fell back to
        the muted color. The emitted class and the selector must use the same
        (underscored) convention, and every status must have a rule.
        """
        store = MilestoneStore(tmp_path)
        plan = store.load()
        # Exercise multiple statuses in the process track so several bar classes
        # are emitted (in_progress, blocked, completed alongside not_started).
        plan.epics[0].milestones[0].status = MilestoneStatus.COMPLETED
        plan.epics[0].milestones[1].status = MilestoneStatus.IN_PROGRESS
        plan.epics[0].milestones[2].status = MilestoneStatus.BLOCKED
        plan._recompute_summary()
        html = export_dashboard_html(plan)

        # Underscored classes are emitted, never hyphenated ones.
        assert 'class="milestone-bar in_progress"' in html
        assert 'class="milestone-bar not_started"' in html
        assert "milestone-bar in-progress" not in html
        assert "milestone-bar not-started" not in html

        # Every status value has a matching ::before selector (no silent fallback).
        for status in MilestoneStatus:
            selector = f".milestone-bar.{status.value}::before"
            assert selector in html, f"missing CSS rule for {selector}"

        # The previously-missing not_started rule exists and is intentional (muted).
        assert ".milestone-bar.not_started::before { --fill-color: #79818d; }" in html
        # in_progress keeps its blue fill via a correctly-matched selector.
        assert ".milestone-bar.in_progress::before { --fill-color: #3b82f6; }" in html

    def test_json_export_includes_design_tokens(self, tmp_path):
        """export_dashboard_json must carry the shared theme/design tokens.

        The remote Lovable renderer themes the dashboard from these tokens, so
        the color palette and status->color map must be present and sourced from
        the Python constants (not re-hardcoded on the frontend).
        """
        store = MilestoneStore(tmp_path)
        plan = store.load()
        data = json.loads(export_dashboard_json(plan))

        tokens = data["design_tokens"]
        assert tokens["version"] == 1

        # Palette is the Merven color map.
        assert tokens["colors"]["primary"] == "#00bfaf"
        assert tokens["colors"]["background"] == "#02040b"
        assert tokens["colors"]["muted_foreground"] == "#79818d"

        # Status -> color mapping covers every MilestoneStatus plus derived
        # "planning", each with a solid color and translucent background.
        status_colors = tokens["status_colors"]
        for status in MilestoneStatus:
            assert status.value in status_colors
            entry = status_colors[status.value]
            assert entry["color"].startswith("#")
            assert entry["background"].startswith("rgba(")
        assert status_colors["in_progress"]["color"] == "#3b82f6"
        assert status_colors["completed"]["color"] == "#00bfaf"
        assert status_colors["not_started"]["color"] == "#79818d"
        assert "planning" in status_colors


class TestDashboardServer:
    def test_server_serves_html_and_json(self, tmp_path):
        store = MilestoneStore(tmp_path)
        store.load()
        server = serve_dashboard(tmp_path, host="127.0.0.1", port=18080, blocking=False)
        try:
            import urllib.request

            with urllib.request.urlopen("http://127.0.0.1:18080/", timeout=5) as resp:
                assert resp.status == 200
                body = resp.read().decode("utf-8")
                assert "Project progress dashboard" in body

            with urllib.request.urlopen("http://127.0.0.1:18080/api/dashboard", timeout=5) as resp:
                assert resp.status == 200
                assert resp.headers.get_content_type() == "application/json"
        finally:
            stop_dashboard_server(server)

    def test_server_returns_404_when_not_initialized(self, tmp_path):
        """MAE-115: GETs on an uninitialised project answer 404 and write nothing."""
        import urllib.error
        import urllib.request

        server = serve_dashboard(tmp_path, host="127.0.0.1", port=0, blocking=False)
        port = server.server_address[1]
        try:
            for path in ("/", "/api/dashboard", "/dashboard.md"):
                with pytest.raises(urllib.error.HTTPError) as exc:
                    urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5)
                assert exc.value.code == 404
                assert b"not initialized" in exc.value.read()
        finally:
            stop_dashboard_server(server)
        assert not (tmp_path / ".open-maestro").exists()


class TestMervenSync:
    def test_sync_preserves_local_progress_when_merven_is_pending(self, tmp_path):
        """Re-syncing must not reset locally-recorded progress when Merven still says pending."""
        from open_maestro.milestones.merven_sync import _plan_from_merven_payload

        existing = _plan_from_merven_payload(
            "proj-123",
            {
                "project_id": "proj-123",
                "name": "Test Project",
                "epics": [
                    {
                        "name": "Import Flow",
                        "milestones": [],
                    }
                ],
            },
        )
        existing.epics[0].milestones[0].status = MilestoneStatus.IN_PROGRESS
        store = MilestoneStore(tmp_path)
        store.save(existing)

        refreshed = _plan_from_merven_payload(
            "proj-123",
            {
                "project_id": "proj-123",
                "name": "Test Project",
                "epics": [
                    {
                        "name": "Import Flow",
                        "milestones": [],
                    }
                ],
            },
        )

        # Simulate the merge logic from sync_from_merven.
        from open_maestro.milestones.merven_sync import _merge_status

        existing_by_key = {(e.id, m.id): m for e in existing.epics for m in e.milestones}
        for epic in refreshed.epics:
            for milestone in epic.milestones:
                local = existing_by_key.get((epic.id, milestone.id))
                if local is not None:
                    milestone.status = _merge_status(local.status, milestone.status)

        # Local IN_PROGRESS beats Merven pending.
        assert refreshed.epics[0].milestones[0].status == MilestoneStatus.IN_PROGRESS

    def test_sync_uses_merven_completion(self):
        """Merven's done/acked status must advance local in-progress milestones."""
        from open_maestro.milestones.merven_sync import _merge_status

        assert (
            _merge_status(MilestoneStatus.IN_PROGRESS, MilestoneStatus.COMPLETED)
            == MilestoneStatus.COMPLETED
        )
        assert (
            _merge_status(MilestoneStatus.NOT_STARTED, MilestoneStatus.COMPLETED)
            == MilestoneStatus.COMPLETED
        )

    def test_sync_creates_standard_milestones_per_epic(self):
        from open_maestro.milestones.merven_sync import _plan_from_merven_payload

        plan = _plan_from_merven_payload(
            "proj-123",
            {
                "project_id": "proj-123",
                "name": "Test Project",
                "epics": [
                    {"name": "Import Flow"},
                    {"name": "Audit Log"},
                ],
            },
        )
        assert len(plan.epics) == 2
        assert plan.epics[0].id == "import-flow"
        assert plan.epics[1].id == "audit-log"
        assert len(plan.epics[0].milestones) == 8
        assert plan.epics[1].milestones[0].id == "intake-discovery"


class TestDashboardPublisher:
    def test_publishes_dashboard_to_mock_receiver(self, tmp_path):
        store = MilestoneStore(tmp_path)
        plan = store.load()
        plan.epics[0].milestones[0].status = MilestoneStatus.COMPLETED
        # Persist without store.update() to keep the single-epic plan; the
        # published dashboard then reports intake-discovery complete => 10%.
        plan._recompute_summary()
        store.save(plan)

        received = {}

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                from urllib.parse import urlparse

                parsed = urlparse(self.path)
                if parsed.path == "/dashboard":
                    length = int(self.headers.get("Content-Length", 0))
                    body = self.rfile.read(length)
                    received["body"] = body
                    received["auth"] = self.headers.get("Authorization")
                    received["project"] = self.headers.get("X-Maestro-Project-Token")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(b'{"received": true}')
                else:
                    self.send_response(404)
                    self.end_headers()

            def log_message(self, format, *args):
                pass

        server = HTTPServer(("127.0.0.1", 18082), Handler)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            publisher = DashboardPublisher(
                url="http://127.0.0.1:18082/dashboard",
                api_key="secret",
                project_token="proj-123",
            )
            response = publisher.publish(plan)
            assert response == {"received": True}
            assert received["auth"] == "Bearer secret"
            assert received["project"] == "proj-123"
            data = json.loads(received["body"])
            assert data["dashboard"]["overall_completion"] == 10
        finally:
            server.shutdown()
            server.server_close()

    def test_missing_url_raises(self, tmp_path):
        store = MilestoneStore(tmp_path)
        plan = store.load()
        publisher = DashboardPublisher()
        with pytest.raises(PublishError):
            publisher.publish(plan)

    def test_failed_publish_raises(self, tmp_path):
        store = MilestoneStore(tmp_path)
        plan = store.load()
        publisher = DashboardPublisher(url="http://127.0.0.1:18083/noop")
        with pytest.raises(PublishError):
            publisher.publish(plan, timeout=1.0)


class TestSupabaseDashboardPublisher:
    def _plan(self, tmp_path):
        store = MilestoneStore(tmp_path)
        plan = store.load()
        plan.project_path = str(tmp_path)
        return plan

    def _patch_post(self, monkeypatch, calls, response=None):

        from open_maestro.milestones import supabase_publisher

        class _Resp:
            status_code = 200
            text = ""

            def raise_for_status(self):
                return None

        def fake_post(url, json=None, headers=None, timeout=None):
            calls["url"] = url
            calls["json"] = json
            calls["headers"] = headers
            if response is not None:
                raise response
            return _Resp()

        monkeypatch.setattr(supabase_publisher.httpx, "post", fake_post)

    def test_first_publish_generates_and_persists_token(self, tmp_path, monkeypatch):
        calls = {}
        monkeypatch.setenv("MAESTRO_SUPABASE_URL", "https://xyz.supabase.co")
        monkeypatch.setenv("MAESTRO_SUPABASE_ANON_KEY", "anon-key")
        self._patch_post(monkeypatch, calls)

        publisher = SupabaseDashboardPublisher()
        response = publisher.publish(self._plan(tmp_path), extra_metadata={"source": "maestro-cli"})

        token = response["project_token"]
        assert len(token) >= 32
        assert response["public_url"] == f"https://merven.ai/dashboard/{token}"
        assert (
            calls["url"]
            == "https://xyz.supabase.co/rest/v1/maestro_dashboards?on_conflict=project_token"
        )
        assert "resolution=merge-duplicates" in calls["headers"]["Prefer"]
        assert calls["headers"]["apikey"] == "anon-key"
        assert calls["json"]["project_token"] == token
        assert "overall_completion" in calls["json"]["dashboard_json"]

        saved = yaml.safe_load((tmp_path / ".open-maestro" / "config.yaml").read_text())
        assert saved["dashboard"]["project_token"] == token

    def test_second_publish_reuses_persisted_token(self, tmp_path, monkeypatch):
        existing = "existingtoken-0123456789abcdef"
        config_dir = tmp_path / ".open-maestro"
        config_dir.mkdir(parents=True)
        (config_dir / "config.yaml").write_text(f"dashboard:\n  project_token: {existing}\n")
        calls = {}
        monkeypatch.setenv("MAESTRO_SUPABASE_URL", "https://xyz.supabase.co")
        monkeypatch.setenv("MAESTRO_SUPABASE_ANON_KEY", "service-key")
        self._patch_post(monkeypatch, calls)

        publisher = SupabaseDashboardPublisher()
        response = publisher.publish(self._plan(tmp_path))

        assert response["project_token"] == existing
        assert calls["json"]["project_token"] == existing
        # No new token was generated or written.
        assert load_project_token(tmp_path) == existing

    def test_token_helpers_round_trip(self, tmp_path):
        save_project_token(tmp_path, "tok-123")
        assert load_project_token(tmp_path) == "tok-123"

    def test_missing_credentials_raise(self, tmp_path, monkeypatch):
        monkeypatch.delenv("MAESTRO_SUPABASE_URL", raising=False)
        monkeypatch.delenv("MAESTRO_SUPABASE_ANON_KEY", raising=False)
        publisher = SupabaseDashboardPublisher()
        with pytest.raises(PublishError) as excinfo:
            publisher.publish(self._plan(tmp_path))
        assert "MAESTRO_SUPABASE_URL" in str(excinfo.value)

    def test_http_error_raises(self, tmp_path, monkeypatch):
        import httpx

        err = httpx.HTTPStatusError(
            "boom",
            request=httpx.Request("POST", "http://x"),
            response=httpx.Response(500, text="server error"),
        )
        calls = {}
        monkeypatch.setenv("MAESTRO_SUPABASE_URL", "https://xyz.supabase.co")
        monkeypatch.setenv("MAESTRO_SUPABASE_ANON_KEY", "service-key")
        self._patch_post(monkeypatch, calls, response=err)

        publisher = SupabaseDashboardPublisher()
        with pytest.raises(PublishError) as excinfo:
            publisher.publish(self._plan(tmp_path), project_token="tok-x")
        assert "500" in str(excinfo.value)

    def test_public_base_env_override(self, tmp_path, monkeypatch):
        calls = {}
        monkeypatch.setenv("MAESTRO_SUPABASE_URL", "https://xyz.supabase.co")
        monkeypatch.setenv("MAESTRO_SUPABASE_ANON_KEY", "service-key")
        monkeypatch.setenv("MAESTRO_DASHBOARD_PUBLIC_BASE", "https://cdn.example.com/d")
        self._patch_post(monkeypatch, calls)

        publisher = SupabaseDashboardPublisher()
        response = publisher.publish(self._plan(tmp_path))
        assert response["public_url"].startswith("https://cdn.example.com/d/")


class TestParseEpics:
    """Tests for the epic breakdown parser in auto_populate."""

    def test_e_headings(self, tmp_path):
        doc = tmp_path / "epics.md"
        doc.write_text(
            "# Feature Epics\n\n### E1 — Audit Capture\n\n### E2 — Detection Engine\n",
            encoding="utf-8",
        )
        assert _parse_epics(doc) == [
            ("e", "1", "Audit Capture"),
            ("e", "2", "Detection Engine"),
        ]

    def test_ce_headings(self, tmp_path):
        doc = tmp_path / "epics.md"
        doc.write_text(
            "# Feature Epics\n\n## CE-1 — Data Foundation\n\n## CE-2 — Detection & Alerting\n",
            encoding="utf-8",
        )
        assert _parse_epics(doc) == [
            ("ce", "1", "Data Foundation"),
            ("ce", "2", "Detection & Alerting"),
        ]

    def test_ce_heading_without_dash_after_prefix(self, tmp_path):
        doc = tmp_path / "epics.md"
        doc.write_text("### CE1 — Data Foundation\n", encoding="utf-8")
        assert _parse_epics(doc) == [("ce", "1", "Data Foundation")]

    def test_ce_table_rows(self, tmp_path):
        doc = tmp_path / "epics.md"
        doc.write_text(
            "| Epic | Name |\n"
            "|---|---|\n"
            "| CE-1 | Data Foundation |\n"
            "| CE-2 | Review Experience |\n",
            encoding="utf-8",
        )
        assert _parse_epics(doc) == [
            ("ce", "1", "Data Foundation"),
            ("ce", "2", "Review Experience"),
        ]

    def test_mixed_prefixes_deduplicate_independently(self, tmp_path):
        doc = tmp_path / "epics.md"
        doc.write_text(
            "### E1 — Legacy One\n\n### CE-1 — Consolidated One\n",
            encoding="utf-8",
        )
        assert _parse_epics(doc) == [
            ("e", "1", "Legacy One"),
            ("ce", "1", "Consolidated One"),
        ]

    def test_lowercase_prefix_accepted(self, tmp_path):
        doc = tmp_path / "epics.md"
        doc.write_text("### ce-1 — Data Foundation\n", encoding="utf-8")
        assert _parse_epics(doc) == [("ce", "1", "Data Foundation")]

    def test_work_epic_id_uses_prefix(self):
        epic = _build_work_epic(2, "ce", "1", "Data Foundation")
        assert epic.id == "ce1-data-foundation"
        epic = _build_work_epic(2, "e", "3", "Detection Engine")
        assert epic.id == "e3-detection-engine"

    def test_work_epic_scaffolds_project_wide_phases_as_skipped(self):
        epic = _build_work_epic(2, "ce", "1", "Data Foundation")
        by_id = {m.id: m for m in epic.milestones}
        assert by_id["intake-discovery"].status == MilestoneStatus.SKIPPED
        assert by_id["execution-planning"].status == MilestoneStatus.SKIPPED
        assert "/track ce1-data-foundation/execution-planning in_progress" in (
            by_id["execution-planning"].notes
        )
        for milestone_id, milestone in by_id.items():
            if milestone_id not in ("intake-discovery", "execution-planning"):
                assert milestone.status == MilestoneStatus.NOT_STARTED, milestone_id

    def test_work_epic_completion_ignores_skipped_phases(self):
        # Skipped phases must not dilute the epic's completion percentage.
        epic = _build_work_epic(2, "ce", "1", "Data Foundation")
        assert epic.completion() == 0
        by_id = {m.id: m for m in epic.milestones}
        by_id["design-blueprint"].status = MilestoneStatus.COMPLETED
        assert epic.completion() == 15 * 100 // 80  # design (w15) of 80 active weight

    def test_work_epic_skipped_phase_reactivates(self):
        # The /track reactivation path: flipping a skipped phase to
        # in_progress works and the epic rolls it into completion again.
        epic = _build_work_epic(2, "ce", "1", "Data Foundation")
        planning = next(m for m in epic.milestones if m.id == "execution-planning")
        planning.status = MilestoneStatus.IN_PROGRESS
        assert epic.completion() == 10 * 50 // 90  # planning (w10) at 50 of 90 active weight


class TestIntakeEpicSideEffects:
    """MAE-205: epic generation reads only an explicit Epics/Workstreams section,
    and only callers that opt in (the REPL) run it on a status change."""

    SCOPE_ONLY = (
        "# Synthesis\n\n## Scope IN / OUT\n\n**Constraints**\n\nRuns on prem.\n\n"
        "**Not mentioned \u2260 excluded**\n\n### IN (Phase 1)\n\n- **CSV export** of reports\n"
    )
    WITH_EPICS = (
        "# Synthesis\n\n## Scope\n\n### Constraints\n\n- Runs on prem\n\n"
        "## Proposed epics\n\n### Export engine\n\n- **Audit log** \u2014 who exported what\n"
        "- Admin settings: column picker\n\n## Risks\n\n- **Constraints** again\n"
    )

    def test_scope_and_constraints_never_become_epics(self) -> None:
        from open_maestro.milestones.auto_populate import _extract_section_epics

        assert _extract_section_epics(self.SCOPE_ONLY) == []

    def test_epics_section_headings_and_bullets(self) -> None:
        from open_maestro.milestones.auto_populate import _extract_section_epics

        # The bullets under "### Export engine" are that epic's details.
        assert _extract_section_epics(self.WITH_EPICS) == ["Export engine"]

    @pytest.mark.parametrize(
        "heading", ["## 4. Proposed Epics", "## Epic breakdown", "## Phase 1 epics"]
    )
    def test_common_epic_section_headings(self, heading: str) -> None:
        from open_maestro.milestones.auto_populate import _extract_section_epics

        text = f"{heading}\n\n### E1 - Data import\n\n- Scope: CSV files\n\n### E2 - Reporting\n"
        assert _extract_section_epics(text) == ["Data import", "Reporting"]

    def test_bullets_count_only_before_the_first_sub_heading(self) -> None:
        from open_maestro.milestones.auto_populate import _extract_section_epics

        text = "## Epics\n\n- Data import\n- Reporting\n\n### Notes\n\n- Acceptance: x\n"
        assert _extract_section_epics(text) == ["Data import", "Reporting", "Notes"]

    @pytest.mark.parametrize("heading", ["## Constraints on epics", "## Out of scope epics"])
    def test_scope_or_constraint_epic_headings_do_not_count(self, heading: str) -> None:
        from open_maestro.milestones.auto_populate import _extract_section_epics

        assert _extract_section_epics(f"{heading}\n\n- Not an epic\n") == []

    def test_workstreams_heading_counts_as_epics(self) -> None:
        from open_maestro.milestones.auto_populate import _extract_section_epics

        text = "## Workstreams\n\n- Data import\n- Reporting\n"
        assert _extract_section_epics(text) == ["Data import", "Reporting"]

    @pytest.mark.parametrize("sub", ["### Constraints", "#### Risks", "### Key risks"])
    def test_denylisted_sub_heading_inside_epics_is_not_an_epic(self, sub: str) -> None:
        from open_maestro.milestones.auto_populate import _extract_section_epics

        text = f"## Epics\n\n### Data import\n\n{sub}\n\n- Runs on prem\n\n### Reporting\n"
        assert _extract_section_epics(text) == ["Data import", "Reporting"]

    def test_only_sub_headings_one_level_down_are_epics(self) -> None:
        from open_maestro.milestones.auto_populate import _extract_section_epics

        text = "## Epics\n\n### Data import\n\n#### Acceptance\n\n### Reporting\n"
        assert _extract_section_epics(text) == ["Data import", "Reporting"]

    @pytest.mark.parametrize(
        "heading", ["## Epics in scope", "## Epics (in scope)", "## In-scope epics"]
    )
    def test_in_scope_epic_headings_count(self, heading: str) -> None:
        from open_maestro.milestones.auto_populate import _extract_section_epics

        text = f"{heading}\n\n- Data import\n- Reporting\n"
        assert _extract_section_epics(text) == ["Data import", "Reporting"]

    def _completed_intake(self, tmp_path: Path) -> MilestoneStore:
        store = MilestoneStore(tmp_path)
        plan = store.load()
        plan.epics[0].milestones[0].status = MilestoneStatus.COMPLETED
        plan._recompute_summary()
        store.save(plan)
        intake = tmp_path / "docs" / "intake"
        intake.mkdir(parents=True)
        (intake / "synthesis-2026-12-01.md").write_text(self.WITH_EPICS, encoding="utf-8")
        return store

    def test_update_without_auto_populate_has_no_side_effects(self, tmp_path: Path) -> None:
        store = self._completed_intake(tmp_path)
        plan = store.load()
        store.update(plan, auto_populate=False)
        assert len(store.load().epics) == 1
        assert not (tmp_path / "docs" / "intake" / "epics.md").exists()
        assert not (tmp_path / "dashboard.html").exists()

    def test_repl_update_still_populates_from_the_epics_section(self, tmp_path: Path) -> None:
        store = self._completed_intake(tmp_path)
        plan = store.load()
        store.update(plan)
        names = [e.name for e in store.load().epics[1:]]
        assert names == ["Export engine"]

    def test_summary_weights_match_overall(self, tmp_path: Path) -> None:
        plan = MilestoneStore(tmp_path).load()
        plan.epics[0].milestones[0].status = MilestoneStatus.COMPLETED
        plan.epics[0].milestones[1].status = MilestoneStatus.SKIPPED
        plan._recompute_summary()
        s = plan.summary
        assert (s.completed_weight, s.total_weight) == (10, 90)
        assert s.overall_completion == 100 * s.completed_weight // s.total_weight


def _write_synthesis(root: Path) -> None:
    """Intake's required output (MAE-206): docs/intake/synthesis-<date>.md."""
    (root / "docs" / "intake").mkdir(parents=True, exist_ok=True)
    (root / "docs" / "intake" / "synthesis-2026-12-01.md").write_text("synthesis")


class TestIntakeRequiresSynthesis:
    """MAE-206 (UAT qa-003 D-6): the brief is Intake's input; its output is the
    synthesis, so the artifact check needs both."""

    def test_brief_alone_does_not_satisfy_intake(self, tmp_path: Path) -> None:
        plan = MilestoneStore(tmp_path).load()
        (tmp_path / "requirements").mkdir()
        (tmp_path / "requirements" / "brief.md").write_text("brief")
        by_key = {(s.epic_id, s.milestone_id): s for s in MilestoneDetector(tmp_path).detect(plan)}
        assert by_key[("default", "intake-discovery")].suggested_status != MilestoneStatus.COMPLETED
        assert (
            "docs/intake/synthesis*.md" in by_key[("default", "intake-discovery")].missing_required
        )

    def test_synthesis_under_docs_intake_satisfies_it(self, tmp_path: Path) -> None:
        plan = MilestoneStore(tmp_path).load()
        (tmp_path / "requirements").mkdir()
        (tmp_path / "requirements" / "brief.md").write_text("brief")
        _write_synthesis(tmp_path)
        by_key = {(s.epic_id, s.milestone_id): s for s in MilestoneDetector(tmp_path).detect(plan)}
        assert by_key[("default", "intake-discovery")].suggested_status == MilestoneStatus.COMPLETED


# --- e2.1 S5 (MAE-275, MAE-242/AC2; DN-e2.1-2): exit criteria ticked by the operator ---

BLUEPRINT_CRITERIA = [
    "Data/API contracts frozen and signed off",
    "UX/template/spec artifacts approved",
    "Jira stories with BDD acceptance criteria created",
]


class TestExitCriteriaMet:
    """A criterion is verified only when the operator ticked it (DN-e2.1-2)."""

    def test_older_plan_reads_as_none_ticked(self, tmp_path: Path) -> None:
        # MAE-275/AC3: a plan written before e2.1 has no exit_criteria_met key.
        plan = MilestoneStore(tmp_path).load()
        raw = yaml.safe_load((tmp_path / ".open-maestro" / "milestones.yaml").read_text())
        for ms in raw["epics"][0]["milestones"]:
            ms.pop("exit_criteria_met", None)
            ms["status"] = "completed"
        (tmp_path / ".open-maestro" / "milestones.yaml").write_text(yaml.safe_dump(raw))
        plan = MilestoneStore(tmp_path).load()
        assert all(m.exit_criteria_met == [] for m in plan.epics[0].milestones)

    def test_unknown_entries_are_dropped_on_read_and_write(self) -> None:
        m = Milestone(
            id="m1",
            name="M",
            order=1,
            weight=1,
            exit_criteria=["a", "b"],
            exit_criteria_met=["b", "stale", "a", "b"],
        )
        assert m.exit_criteria_met == ["a", "b"]  # read: known, deduplicated, in criteria order
        m.exit_criteria_met.append("ghost")
        m.exit_criteria = ["b"]
        assert m.model_dump()["exit_criteria_met"] == ["b"]  # write: dropped again

    def test_set_exit_criterion_round_trip_and_drift_guard(self, tmp_path: Path) -> None:
        from open_maestro.milestones import mutations

        MilestoneStore(tmp_path).load()
        session = mutations.open_session(tmp_path)
        result = mutations.set_exit_criterion(
            session, "default", "design-blueprint", BLUEPRINT_CRITERIA[2], True
        )
        assert result["exit_criteria_met"] == [BLUEPRINT_CRITERIA[2]]
        assert "ticked" in result["memory"]
        mutations.commit(session)
        reloaded = MilestoneStore(tmp_path).load()
        assert reloaded.get_milestone("default", "design-blueprint").exit_criteria_met == [
            BLUEPRINT_CRITERIA[2]
        ]
        # Unticking stores the removal; a criterion that is not defined is refused.
        session = mutations.open_session(tmp_path)
        mutations.set_exit_criterion(
            session, "default", "design-blueprint", BLUEPRINT_CRITERIA[2], False
        )
        with pytest.raises(mutations.UnknownCriterionError):
            mutations.set_exit_criterion(session, "default", "design-blueprint", "nope", True)
        with pytest.raises(mutations.UnknownRefError):
            mutations.set_exit_criterion(session, "default", "nope", BLUEPRINT_CRITERIA[0], True)
        # Another writer saved in between: the existing drift guard refuses.
        other = MilestoneStore(tmp_path)
        other.update(other.load(), auto_populate=False)
        import os

        os.utime(other.file_path, (1, 1))
        with pytest.raises(mutations.DriftError):
            mutations.commit(session)

    def test_completion_records_n_of_m_unverified(self, tmp_path: Path) -> None:
        # MAE-275/AC1: 3 criteria, 1 ticked -> "completed with 2 of 3 ...".
        from open_maestro.milestones import mutations

        MilestoneStore(tmp_path).load()
        session = mutations.open_session(tmp_path)
        mutations.set_exit_criterion(
            session, "default", "design-blueprint", BLUEPRINT_CRITERIA[0], True
        )
        result = mutations.set_milestone_status(
            session, "default", "design-blueprint", "completed", when="2026-12-06"
        )
        mutations.commit(session)
        note = "[2026-12-06] completed with 2 of 3 exit criteria unverified"
        ms = MilestoneStore(tmp_path).load().get_milestone("default", "design-blueprint")
        assert ms.notes == note
        assert "completed with 2 of 3 exit criteria unverified" in result["memory"]

    def test_completion_with_every_criterion_ticked_adds_no_note(self, tmp_path: Path) -> None:
        from open_maestro.milestones import mutations

        MilestoneStore(tmp_path).load()
        session = mutations.open_session(tmp_path)
        for c in BLUEPRINT_CRITERIA:
            mutations.set_exit_criterion(session, "default", "design-blueprint", c, True)
        mutations.set_milestone_status(session, "default", "design-blueprint", "completed")
        assert session.plan.get_milestone("default", "design-blueprint").notes == ""

    def test_force_reason_is_recorded_on_the_plan(self, tmp_path: Path) -> None:
        # MAE-242/AC2: a force-complete records its reason on the plan.
        from open_maestro.milestones import mutations

        MilestoneStore(tmp_path).load()
        session = mutations.open_session(tmp_path)
        mutations.set_milestone_status(
            session,
            "default",
            "design-blueprint",
            "completed",
            when="2026-12-06",
            reason="Client signed off on paper",
        )
        assert session.plan.get_milestone("default", "design-blueprint").notes == (
            "[2026-12-06] completed with 3 of 3 exit criteria unverified "
            "[2026-12-06] force-completed: Client signed off on paper"
        )

    def test_repl_complete_records_the_same_note(self, tmp_path: Path) -> None:
        # MAE-275/AC4 (REPL): /complete records the note, and a --force reason.
        MilestoneStore(tmp_path).load()
        reply = handle_complete_command(
            tmp_path, ["default/design-blueprint", "--force", "OQ-4", "deferred"]
        )
        assert "completed with 3 of 3 exit criteria unverified" in reply
        notes = MilestoneStore(tmp_path).load().get_milestone("default", "design-blueprint").notes
        assert "completed with 3 of 3 exit criteria unverified" in notes
        assert notes.endswith("force-completed: OQ-4 deferred")
        # /track ... completed goes through the same helper.
        handle_track_command(tmp_path, ["default/build-planning", "completed"])
        notes = MilestoneStore(tmp_path).load().get_milestone("default", "build-planning").notes
        assert "exit criteria unverified" in notes

    async def test_mcp_set_milestone_status_records_the_same_note(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # MAE-275/AC4 (MCP): the MCP tool goes through mutations.set_milestone_status.
        pytest.importorskip("mcp")
        from open_maestro.mcp import server

        MilestoneStore(tmp_path).load()
        monkeypatch.setattr(server, "_project_root", lambda: tmp_path)

        async def _no_memory(*_args: object) -> None:
            return None

        monkeypatch.setattr(server, "_record_memory", _no_memory)
        await server.set_milestone_status("default", "design-blueprint", "completed")
        notes = MilestoneStore(tmp_path).load().get_milestone("default", "design-blueprint").notes
        assert notes.endswith("completed with 3 of 3 exit criteria unverified")


class TestS5ReviewFixes:
    """Code review of PR S5: reason on every surface, duplicates, bad globs."""

    def test_repl_force_without_a_reason_is_refused(self, tmp_path: Path) -> None:
        # MAE-242/AC2 holds in the REPL too.
        MilestoneStore(tmp_path).load()
        reply = handle_complete_command(tmp_path, ["default/design-blueprint", "--force"])
        assert "--force needs a reason" in reply
        ms = MilestoneStore(tmp_path).load().get_milestone("default", "design-blueprint")
        assert ms.status != MilestoneStatus.COMPLETED
        assert ms.notes == ""

    def test_duplicate_criteria_count_once(self) -> None:
        from open_maestro.milestones.mutations import unverified_note

        m = Milestone(id="m1", name="M", order=1, weight=1, exit_criteria=["a", "a", "b"])
        assert m.unverified_criteria() == ["a", "b"]
        assert unverified_note(m) == "completed with 2 of 2 exit criteria unverified"

    def test_producers_skip_globs_that_leave_the_project(self, tmp_path: Path) -> None:
        from open_maestro.milestones.playbook import artifact_producers

        plan = MilestoneStore(tmp_path).load()
        globs = ["../*", "/etc/*", "docs/blueprint*.md"]
        assert artifact_producers(tmp_path, plan, "default", "design-blueprint", globs) == {
            "../*": [],
            "/etc/*": [],
            "docs/blueprint*.md": ["design-001"],
        }
