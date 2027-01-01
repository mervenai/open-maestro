"""Pre-blueprint classifier core (MAE-321, slice C1).

Covers the ratified plan's C1 test list: the provider protocol refuses results
without per-item confidence; the router bands defaults and boundaries; settings
default and reject invalid YAML; the sidecar round-trips including ``target``
and the promotion-time kind-vs-category validation; the CLI exit codes; no
state-dir writes beyond the settings command; and the openai-sdk
structured-output request shape.
"""

from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from open_maestro import classifier, cli
from open_maestro.classifier import (
    CandidateFile,
    ClassificationCandidate,
    ClassificationError,
    ClassifierSettings,
    ClassifierSettingsError,
    IntakeItem,
    OpenAIClassifyProvider,
    load_candidates,
    load_classifier_settings,
    promotion_category_error,
    route_confidence,
    run_classification,
    run_classify,
    save_candidates,
    save_classifier_settings,
    segment_markdown,
)
from open_maestro.runtime.openai_sdk import OpenAISDKRuntime


def _item_dict(confidence: float = 0.8, **overrides: Any) -> dict[str, Any]:
    fields: dict[str, Any] = {
        "target": "ledger",
        "kind": "contract",
        "statement": "API retries must be idempotent.",
        "severity": "high",
        "blocking": False,
        "anchor": "",
        "confidence": confidence,
    }
    fields.update(overrides)
    return fields


class _StubProvider:
    label = "stub"

    def __init__(self, results: list[dict[str, Any]] | Exception) -> None:
        self._results = results
        self.seen_schema: type[Any] | None = None
        self.seen_items: list[str] = []

    def classify(self, schema: type[Any], items: list[str]) -> list[dict[str, Any]]:
        self.seen_schema = schema
        self.seen_items = items
        if isinstance(self._results, Exception):
            raise self._results
        return self._results


class TestProtocol:
    def test_results_validate_against_schema(self) -> None:
        provider = _StubProvider([_item_dict(0.95), _item_dict(0.5, target="rr", kind="staffing")])
        results = run_classification(provider, IntakeItem, ["a", "b"])
        assert len(results) == 2
        assert all(isinstance(r, IntakeItem) for r in results)
        assert provider.seen_schema is IntakeItem

    def test_missing_confidence_is_refused(self) -> None:
        fields = _item_dict()
        del fields["confidence"]
        provider = _StubProvider([fields])
        with pytest.raises(ClassificationError, match="confidence"):
            run_classification(provider, IntakeItem, ["a"])

    def test_wrong_result_count_is_refused(self) -> None:
        provider = _StubProvider([_item_dict()])
        with pytest.raises(ClassificationError, match="1 result.*2 item"):
            run_classification(provider, IntakeItem, ["a", "b"])

    def test_out_of_range_confidence_is_refused(self) -> None:
        provider = _StubProvider([_item_dict(confidence=1.5)])
        with pytest.raises(ClassificationError, match="confidence"):
            run_classification(provider, IntakeItem, ["a"])

    def test_extra_field_is_refused(self) -> None:
        provider = _StubProvider([_item_dict(decided="yes")])
        with pytest.raises(ClassificationError, match="decided"):
            run_classification(provider, IntakeItem, ["a"])

    def test_empty_items_never_call_the_provider(self) -> None:
        provider = _StubProvider(RuntimeError("must not be called"))
        assert run_classification(provider, IntakeItem, []) == []


class TestRouter:
    def test_default_bands_and_boundaries(self) -> None:
        settings = ClassifierSettings()
        assert route_confidence(0.95, settings) == "pre_accepted"
        assert route_confidence(0.9, settings) == "pre_accepted"
        assert route_confidence(0.8999, settings) == "agent_adjudication"
        assert route_confidence(0.6, settings) == "agent_adjudication"
        assert route_confidence(0.5999, settings) == "human"
        assert route_confidence(0.0, settings) == "human"

    def test_operator_tuned_bands(self) -> None:
        settings = ClassifierSettings(route_high=0.8, route_low=0.3)
        assert route_confidence(0.8, settings) == "pre_accepted"
        assert route_confidence(0.79, settings) == "agent_adjudication"
        assert route_confidence(0.3, settings) == "agent_adjudication"
        assert route_confidence(0.29, settings) == "human"

    def test_inverted_or_out_of_range_bands_rejected(self) -> None:
        with pytest.raises(ValueError):
            ClassifierSettings(route_high=0.6, route_low=0.9)
        with pytest.raises(ValueError):
            ClassifierSettings(route_high=1.5)
        with pytest.raises(ValueError):
            ClassifierSettings(route_low=-0.1)


class TestSettings:
    def test_absent_defaults(self, tmp_path: Path) -> None:
        settings = load_classifier_settings(tmp_path)
        assert settings.route_high == 0.9
        assert settings.route_low == 0.6
        assert not (tmp_path / ".open-maestro").exists()

    def test_save_and_reload(self, tmp_path: Path) -> None:
        save_classifier_settings(tmp_path, ClassifierSettings(route_high=0.85, route_low=0.4))
        settings = load_classifier_settings(tmp_path)
        assert settings.route_high == 0.85
        assert settings.route_low == 0.4
        assert list((tmp_path / ".open-maestro").glob("*.tmp*")) == []

    def test_invalid_yaml_and_values(self, tmp_path: Path) -> None:
        path = tmp_path / ".open-maestro" / "classifier.yaml"
        path.parent.mkdir(parents=True)
        path.write_text("route_high: 0.3\nroute_low: 0.5\n", encoding="utf-8")
        with pytest.raises(ClassifierSettingsError):
            load_classifier_settings(tmp_path)
        path.write_text("route_high: banana\n", encoding="utf-8")
        with pytest.raises(ClassifierSettingsError):
            load_classifier_settings(tmp_path)
        path.write_text("- a list\n", encoding="utf-8")
        with pytest.raises(ClassifierSettingsError, match="YAML mapping"):
            load_classifier_settings(tmp_path)
        path.write_text("unknown_key: 1\n", encoding="utf-8")
        with pytest.raises(ClassifierSettingsError):
            load_classifier_settings(tmp_path)


class TestSidecar:
    def test_round_trip_with_target_and_origin(self, tmp_path: Path) -> None:
        path = tmp_path / "docs" / "intake" / "classifier-candidates.yaml"
        file = CandidateFile(
            candidates=[
                ClassificationCandidate(
                    id="CL-1", target="rr", kind="staffing", statement="S", confidence=0.7
                ),
                ClassificationCandidate(
                    id="CL-2", target="ledger", kind="contract", statement="S", confidence=0.9
                ),
            ]
        )
        save_candidates(path, file)
        loaded = load_candidates(path)
        assert loaded == file
        assert loaded.candidates[0].target == "rr"
        assert all(c.origin == "classifier" for c in loaded.candidates)
        assert all(c.promoted_to == "" for c in loaded.candidates)

    def test_invalid_sidecar_rejected(self, tmp_path: Path) -> None:
        path = tmp_path / "classifier-candidates.yaml"
        path.write_text("candidates:\n  - id: V-1\n", encoding="utf-8")
        with pytest.raises(ClassificationError, match="CL-"):
            load_candidates(path)

    def test_promotion_time_kind_validation(self) -> None:
        ok = ClassificationCandidate(
            id="CL-1", target="ledger", kind="transaction", statement="S", confidence=0.9
        )
        bad = ClassificationCandidate(
            id="CL-2", target="ledger", kind="staffing", statement="S", confidence=0.9
        )
        rr = ClassificationCandidate(
            id="CL-3", target="rr", kind="staffing", statement="S", confidence=0.9
        )
        assert promotion_category_error(ok) is None
        assert promotion_category_error(bad) is not None
        assert "staffing" in promotion_category_error(bad)
        # Non-ledger targets keep free-text kinds: their registers validate.
        assert promotion_category_error(rr) is None


class TestSegmentation:
    def test_segments_per_heading_with_anchor(self) -> None:
        text = (
            "# PRD\n\nPreamble text.\n\n"
            "## Atomic saves\n\nThe save must be atomic.\n\n"
            "## Empty heading\n\n"
            "## Timezone grouping\n\nReports group by tenant timezone.\n"
        )
        segments = segment_markdown(Path("requirements/prd.md"), text)
        assert [s.heading for s in segments] == ["PRD", "Atomic saves", "Timezone grouping"]
        assert segments[1].anchor == "requirements/prd.md#atomic-saves"
        assert segments[0].anchor == "requirements/prd.md#prd"
        assert "atomic" in segments[1].body


class TestRunClassify:
    def _write_prd(self, project: Path) -> Path:
        doc = project / "requirements" / "prd.md"
        doc.parent.mkdir(parents=True)
        doc.write_text(
            "# PRD\n\nThe import must be atomic.\n\n"
            "## Timezone\n\nReports must group by tenant timezone.\n",
            encoding="utf-8",
        )
        return doc

    def test_run_writes_log_and_sidecar(self, tmp_path: Path) -> None:
        doc = self._write_prd(tmp_path)
        provider = _StubProvider(
            [
                _item_dict(0.95, kind="transaction", statement="Import must be atomic."),
                _item_dict(0.5, kind="timezone", statement="Group by tenant timezone."),
            ]
        )
        summary = run_classify(tmp_path, [doc], provider, today=date(2026, 12, 28))
        assert summary.candidates == 2
        assert summary.pre_accepted == 1
        assert summary.human == 1
        assert summary.run_log == tmp_path / "docs/intake/classifier-2026-12-28.md"
        log_text = summary.run_log.read_text(encoding="utf-8")
        assert "route_high=0.9" in log_text
        assert "| CL-1 |" in log_text and "| CL-2 |" in log_text
        assert "agent adjudication" in log_text

        sidecar = load_candidates(tmp_path / "docs/intake/classifier-candidates.yaml")
        assert [c.id for c in sidecar.candidates] == ["CL-1", "CL-2"]
        # The anchor is segment provenance, not a model judgment.
        assert sidecar.candidates[0].anchor == "requirements/prd.md#prd"
        assert sidecar.candidates[1].anchor == "requirements/prd.md#timezone"

    def test_ids_continue_across_runs(self, tmp_path: Path) -> None:
        doc = self._write_prd(tmp_path)
        provider = _StubProvider([_item_dict(0.7), _item_dict(0.7)])
        run_classify(tmp_path, [doc], provider, today=date(2026, 12, 28))
        provider2 = _StubProvider([_item_dict(0.65), _item_dict(0.65)])
        run_classify(tmp_path, [doc], provider2, today=date(2026, 12, 28))
        sidecar = load_candidates(tmp_path / "docs/intake/classifier-candidates.yaml")
        assert [c.id for c in sidecar.candidates] == ["CL-1", "CL-2", "CL-3", "CL-4"]

    def test_no_state_dir_writes(self, tmp_path: Path) -> None:
        doc = self._write_prd(tmp_path)
        provider = _StubProvider([_item_dict(0.8), _item_dict(0.8)])
        run_classify(tmp_path, [doc], provider)
        assert not (tmp_path / ".open-maestro").exists()
        assert (tmp_path / "docs/intake/classifier-candidates.yaml").is_file()

    def test_missing_artifact_and_empty_document(self, tmp_path: Path) -> None:
        provider = _StubProvider([])
        with pytest.raises(ClassificationError, match="not found"):
            run_classify(tmp_path, [tmp_path / "nope.md"], provider)
        empty = tmp_path / "empty.md"
        empty.write_text("", encoding="utf-8")
        with pytest.raises(ClassificationError, match="no classifiable segments"):
            run_classify(tmp_path, [empty], provider)


class TestCli:
    async def _run_cli(
        self,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
        project: Path,
        argv: list[str],
    ) -> tuple[int, str, str]:
        monkeypatch.chdir(project)
        monkeypatch.setattr(sys, "argv", ["maestro", *argv])
        code = await cli.main_async()
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    def _run_main(
        self,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
        project: Path,
        argv: list[str],
    ) -> tuple[int, str, str]:
        monkeypatch.chdir(project)
        monkeypatch.setattr(sys, "argv", ["maestro", *argv])
        code = cli.main()
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    async def test_classifier_config_print_and_write(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        code, out, _ = await self._run_cli(monkeypatch, capsys, tmp_path, ["--classifier-config"])
        assert code == 0 and "route_high: 0.9" in out and "absent" in out

        code, out, _ = await self._run_cli(
            monkeypatch, capsys, tmp_path, ["--classifier-config", "--route-high", "0.85"]
        )
        assert code == 0 and "route_high: 0.85" in out and "route_low: 0.6" in out
        assert load_classifier_settings(tmp_path).route_high == 0.85

        code, out, _ = await self._run_cli(
            monkeypatch,
            capsys,
            tmp_path,
            ["--classifier-config", "--route-high", "0.8", "--route-low", "0.3"],
        )
        assert code == 0
        settings = load_classifier_settings(tmp_path)
        assert (settings.route_high, settings.route_low) == (0.8, 0.3)

    async def test_classifier_config_invalid_bands(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        code, _, err = await self._run_cli(
            monkeypatch,
            capsys,
            tmp_path,
            ["--classifier-config", "--route-high", "0.3", "--route-low", "0.5"],
        )
        assert code == 2 and "Error:" in err
        assert not (tmp_path / ".open-maestro/classifier.yaml").exists()

    async def test_route_flags_require_classifier_config(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(sys, "argv", ["maestro", "--route-high", "0.8"])
        with pytest.raises(SystemExit) as excinfo:
            await cli.main_async()
        assert excinfo.value.code == 2

    def test_classify_subcommand_success(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        doc = tmp_path / "requirements"
        doc.mkdir()
        prd = doc / "prd.md"
        prd.write_text("# PRD\n\nThe import must be atomic.\n", encoding="utf-8")
        provider = _StubProvider([_item_dict(0.95)])
        monkeypatch.setattr(classifier, "build_classify_provider", lambda: provider)

        code, out, _ = self._run_main(monkeypatch, capsys, tmp_path, ["classify", str(prd)])
        assert code == 0 and "1 candidate(s)" in out
        assert (tmp_path / "docs/intake/classifier-candidates.yaml").is_file()
        assert not (tmp_path / ".open-maestro").exists()

    def test_classify_subcommand_exit_codes(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        code, _, err = self._run_main(monkeypatch, capsys, tmp_path, ["classify"])
        assert code == 2 and "usage" in err

        code, _, err = self._run_main(
            monkeypatch, capsys, tmp_path, ["classify", str(tmp_path / "missing.md")]
        )
        assert code == 2 and "not found" in err


class TestStructuredCompletion:
    async def test_request_shape(self) -> None:
        captured: dict[str, Any] = {}

        async def create(*, model: str, messages: list[dict[str, Any]], **kwargs: Any) -> Any:
            captured["model"] = model
            captured["messages"] = messages
            captured.update(kwargs)
            response = MagicMock()
            response.choices = [MagicMock(message=MagicMock(content=json.dumps({"ok": True})))]
            return response

        completions = MagicMock()
        completions.create = create
        client = MagicMock()
        client.chat.completions = completions

        runtime = OpenAISDKRuntime(model="gpt-4o-mini", system_prompt="sys")
        runtime._client = client

        result = await runtime.structured_completion(
            "classify this", {"type": "object"}, temperature=0.0
        )
        assert result == {"ok": True}
        assert captured["model"] == "gpt-4o-mini"
        assert captured["messages"][0] == {"role": "system", "content": "sys"}
        assert captured["messages"][1] == {"role": "user", "content": "classify this"}
        assert captured["temperature"] == 0.0
        assert captured["response_format"] == {
            "type": "json_schema",
            "json_schema": {
                "name": "maestro_response",
                "schema": {"type": "object"},
                "strict": True,
            },
        }
        # A classification call offers no tools.
        assert "tools" not in captured

    async def test_api_error_wrapped(self) -> None:
        async def create(**kwargs: Any) -> Any:
            raise RuntimeError("boom")

        completions = MagicMock()
        completions.create = create
        client = MagicMock()
        client.chat.completions = completions
        runtime = OpenAISDKRuntime(model="gpt-4o-mini")
        runtime._client = client

        with pytest.raises(RuntimeError, match="structured completion failed"):
            await runtime.structured_completion("x", {"type": "object"})

    def test_provider_wraps_runtime(self) -> None:
        provider = OpenAIClassifyProvider(MagicMock())
        assert provider.label == "openai-sdk (arm 1)"
        envelope = classifier._envelope_schema({"type": "object"}, 2)
        assert envelope["required"] == ["results"]
        assert envelope["properties"]["results"]["items"] == {"type": "object"}
        assert envelope["properties"]["results"]["minItems"] == 2
        assert envelope["properties"]["results"]["maxItems"] == 2

    def test_provider_refuses_unavailable_runtime(self) -> None:
        runtime = MagicMock()
        runtime.is_available.return_value = False
        provider = OpenAIClassifyProvider(runtime)
        with pytest.raises(ClassificationError, match="available"):
            provider.classify(IntakeItem, ["a"])


class TestArm1Batching:
    def _item(self, **overrides: Any) -> dict[str, Any]:
        fields: dict[str, Any] = {
            "target": "ledger",
            "kind": "transaction",
            "statement": "The save must be atomic.",
            "confidence": 0.8,
        }
        fields.update(overrides)
        return fields

    @staticmethod
    def _value_coro(value: Any) -> Any:
        async def _run(*args: Any, **kwargs: Any) -> Any:
            return value

        return _run()  # the coroutine object itself; side_effect lists return items as-is

    def test_short_batch_retried_then_refused(self) -> None:
        ok = (
            {"results": [self._item(), self._item(target="rr", kind="contract", statement="S2")]},
            {"prompt_tokens": 1, "completion_tokens": 1},
        )
        short = ({"results": [self._item()]}, {"prompt_tokens": 1, "completion_tokens": 1})

        runtime = MagicMock()
        runtime.is_available.return_value = True
        runtime.structured_completion_with_usage.side_effect = [
            self._value_coro(short),
            self._value_coro(ok),
        ]
        provider = OpenAIClassifyProvider(runtime)
        results = provider.classify(IntakeItem, ["a", "b"])
        assert len(results) == 2
        assert runtime.structured_completion_with_usage.call_count == 2

        runtime2 = MagicMock()
        runtime2.is_available.return_value = True
        runtime2.structured_completion_with_usage.side_effect = [
            self._value_coro(short),
            self._value_coro(short),
        ]
        provider2 = OpenAIClassifyProvider(runtime2)
        with pytest.raises(ClassificationError, match="1 result.*2 item"):
            provider2.classify(IntakeItem, ["a", "b"])

    def test_large_item_lists_split_into_batches(self) -> None:
        async def fake(prompt: str, schema: dict[str, Any], **kwargs: Any) -> Any:
            count = schema["properties"]["results"]["minItems"]
            return (
                {"results": [self._item() for _ in range(count)]},
                {"prompt_tokens": 1, "completion_tokens": 1},
            )

        runtime = MagicMock()
        runtime.is_available.return_value = True
        runtime.structured_completion_with_usage.side_effect = fake
        provider = OpenAIClassifyProvider(runtime)
        results = provider.classify(IntakeItem, [f"item {i}" for i in range(30)])
        assert len(results) == 30
        assert runtime.structured_completion_with_usage.call_count == 2  # 25 + 5
        assert provider.last_usage["prompt_tokens"] == 2


class TestAbstentionChannel:
    """The v0.3.1 classify-time abstention channel (MAE-323, DN-C4/X-C4)."""

    def test_intake_item_accepts_none_target(self) -> None:
        item = IntakeItem.model_validate(_item_dict(0.9, target="none", kind="none"))
        assert item.target == "none"

    def test_sidecar_schema_still_rejects_none(self) -> None:
        # DN-C4: the sidecar schema is unchanged — none rows are never candidates.
        fields = _item_dict(0.9, target="none", kind="none")
        fields["id"] = "CL-1"
        with pytest.raises(Exception, match="none"):
            ClassificationCandidate.model_validate(fields)

    def test_arm1_prompt_instructs_none_and_honest_confidence(self) -> None:
        prompt = classifier._CLASSIFY_SYSTEM_PROMPT
        assert "'none'" in prompt
        assert "most segments are none" in prompt
        assert "give low confidence to segments that make no register-worthy claim" in prompt

    def test_run_classify_filters_none_from_sidecar(self, tmp_path: Path) -> None:
        doc = tmp_path / "requirements"
        doc.mkdir()
        prd = doc / "prd.md"
        prd.write_text(
            "# PRD\n\nThe import must be atomic.\n\n## Tech stack\n\nASP.NET Core on .NET 8.\n",
            encoding="utf-8",
        )
        provider = _StubProvider(
            [
                _item_dict(0.95, target="ledger", kind="transaction"),
                _item_dict(0.98, target="none", kind="none", statement="Tech stack only."),
            ]
        )
        summary = run_classify(tmp_path, [prd], provider)
        assert summary.segments == 2
        assert summary.candidates == 1
        sidecar = load_candidates(tmp_path / "docs/intake/classifier-candidates.yaml")
        assert len(sidecar.candidates) == 1
        assert sidecar.candidates[0].target == "ledger"
        run_log = (tmp_path / "docs/intake/classifier-candidates.yaml").read_text(encoding="utf-8")
        assert "ledger" in run_log
        # the run log records the abstention count; the sidecar never sees none
        logs = list((tmp_path / "docs/intake").glob("classifier-*.md"))
        assert len(logs) == 1
        text = logs[0].read_text(encoding="utf-8")
        assert "segments abstained (target none): 1" in text
        assert "| none |" not in text
