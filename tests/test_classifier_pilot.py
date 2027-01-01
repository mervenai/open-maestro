"""C3 two-arm pilot harness + arm-2 systemone adapter (MAE-322).

Pins, per the ratified plan: the pilot harness runs end-to-end on a fixture
with stubbed providers on BOTH arms and the go/no-go is reproducible; the
arm-2 adapter pins the schema->systemone mapping with a recorded stub fixture
(X-C3); the X-C4 go/no-go bounds drive the verdicts.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from open_maestro.classifier import (
    SYSTEMONE_STUB_ITEMS,
    SYSTEMONE_STUB_REQUEST,
    SYSTEMONE_STUB_RESPONSE,
    ClassificationError,
    ClefClassifyProvider,
    IntakeItem,
    SystemOneClassifyProvider,
    systemone_question_batch,
)
from open_maestro.classifier_pilot import (
    ArmFeatureResult,
    FeatureSpec,
    GroundTruthRow,
    go_no_go,
    run_arm_over_feature,
    run_pilot,
    statement_similarity,
    suggested_route_high,
)


class _DictProvider:
    """Stub classify provider returning canned result dicts."""

    label = "stub-dict"

    def __init__(self, results: list[dict[str, Any]]) -> None:
        self._results = results
        self.last_usage = {"prompt_tokens": 100, "completion_tokens": 50}
        self.last_duration_s = 1.5

    def classify(self, schema: type[Any], items: list[str]) -> list[dict[str, Any]]:
        return self._results


class TestSystemOneMapping:
    def test_recorded_stub_request_shape(self) -> None:
        """The question batch for the recorded items IS the recorded fixture."""
        assert systemone_question_batch(SYSTEMONE_STUB_ITEMS) == SYSTEMONE_STUB_REQUEST

    def test_recorded_stub_round_trip(self) -> None:
        seen: dict[str, Any] = {}

        def transport(request: dict[str, Any]) -> dict[str, Any]:
            seen["request"] = request
            return SYSTEMONE_STUB_RESPONSE

        provider = SystemOneClassifyProvider(
            base_url="http://stub", api_key="x", transport=transport
        )
        results = provider.classify(IntakeItem, SYSTEMONE_STUB_ITEMS)
        assert seen["request"] == SYSTEMONE_STUB_REQUEST
        assert results[0]["target"] == "ledger"
        assert results[0]["kind"] == "transaction"
        assert results[0]["confidence"] == 0.93
        assert results[0]["statement"] == "The save must be atomic across the grid."
        assert results[1]["target"] == "oq"
        assert results[1]["severity"] == "medium"  # deterministic default, not a model output
        assert provider.last_duration_s >= 0.0

    def test_index_choice_answers_accepted(self) -> None:
        response = {
            "answers": [
                {"id": "item0:target", "value": 0},  # index into ["ledger", "rr", "oq"]
                {"id": "item0:kind", "value": 4},  # index into sorted(CATEGORIES) -> timezone
                {"id": "item0:confidence", "value": 0.9},
            ]
        }
        provider = SystemOneClassifyProvider(
            base_url="http://stub", api_key="x", transport=lambda request: response
        )
        results = provider.classify(IntakeItem, [SYSTEMONE_STUB_ITEMS[0]])
        assert results[0]["target"] == "ledger"
        assert results[0]["kind"] == "timezone"

    def test_bad_answer_refused(self) -> None:
        response = {
            "answers": [
                {"id": "item0:target", "value": "banana"},
                {"id": "item0:kind", "value": "transaction"},
                {"id": "item0:confidence", "value": 0.9},
            ]
        }
        provider = SystemOneClassifyProvider(
            base_url="http://stub", api_key="x", transport=lambda request: response
        )
        with pytest.raises(ClassificationError, match="target"):
            provider.classify(IntakeItem, [SYSTEMONE_STUB_ITEMS[0]])

    def test_transport_failure_wrapped(self) -> None:
        def transport(request: dict[str, Any]) -> dict[str, Any]:
            raise RuntimeError("connection refused")

        provider = SystemOneClassifyProvider(
            base_url="http://stub", api_key="x", transport=transport
        )
        with pytest.raises(ClassificationError, match="systemone request failed"):
            provider.classify(IntakeItem, [SYSTEMONE_STUB_ITEMS[0]])


class TestMatching:
    def test_containment_and_jaccard(self) -> None:
        assert (
            statement_similarity("the atomic save must hold", "atomic save must hold across grids")
            > 0.3
        )
        assert statement_similarity("atomic save", "atomic save guarantee") == 1.0
        assert statement_similarity("purple elephants dance", "atomic save guarantee") == 0.0


def _fixture_feature(tmp_path: Path) -> FeatureSpec:
    doc = tmp_path / "requirements" / "prd.md"
    doc.parent.mkdir(parents=True)
    doc.write_text(
        "# Import\n\nThe import save must be atomic across the grid.\n\n"
        "## Timezone\n\nShould reports group by tenant timezone?\n",
        encoding="utf-8",
    )
    return FeatureSpec(
        key="fixture",
        name="Fixture feature",
        root=tmp_path,
        artifacts=(Path("requirements/prd.md"),),
        ground_truth=(
            GroundTruthRow(
                "FX-V1",
                "ledger",
                "transaction",
                "Verify the import save is atomic across the grid with zero partial records",
                "requirements/prd.md",
            ),
            GroundTruthRow(
                "FX-OQ1",
                "oq",
                "",
                "Should reports group by tenant timezone",
                "requirements/prd.md#timezone",
            ),
        ),
        lineage="fixture",
    )


_ARM1_RESULTS = [
    {
        "target": "ledger",
        "kind": "transaction",
        "statement": (
            "Verify the import save is atomic across the grid with zero partial "
            "records on any failure."
        ),
        "severity": "high",
        "blocking": True,
        "anchor": "",
        "confidence": 0.95,
    },
    {
        "target": "oq",
        "kind": "timezone",
        "statement": "Should reports group by tenant timezone?",
        "severity": "low",
        "blocking": False,
        "anchor": "",
        "confidence": 0.55,
    },
]


class TestHarnessEndToEnd:
    def test_both_arms_end_to_end(self, tmp_path: Path) -> None:
        feature = _fixture_feature(tmp_path)
        out = tmp_path / "report.md"

        def arm2_transport(request: dict[str, Any]) -> dict[str, Any]:
            return {
                "answers": [
                    {"id": "item0:target", "value": "ledger"},
                    {"id": "item0:kind", "value": "transaction"},
                    {"id": "item0:confidence", "value": 0.97},
                    {"id": "item1:target", "value": "oq"},
                    {"id": "item1:kind", "value": "timezone"},
                    {"id": "item1:confidence", "value": 0.66},
                ]
            }

        arms: dict[str, Any] = {
            "arm 1 (stub)": _DictProvider(list(_ARM1_RESULTS)),
            "arm 2 (stub systemone)": SystemOneClassifyProvider(
                base_url="http://stub", api_key="x", transport=arm2_transport
            ),
        }
        report = run_pilot(
            arms,
            out_path=out,
            features=(feature,),
            arm2_status="deferred",
            arm2_reason="fixture: no member accessible",
        )
        assert out.is_file()
        text = out.read_text(encoding="utf-8")
        assert "Go/no-go: GO" in text
        assert "DEFERRED" in text
        assert "Wiring-gate decision" in text

        for arm in arms:
            results = report.results_for(arm)
            assert len(results) == 1
            result = results[0]
            assert result.error == ""
            assert result.band_total == 1  # only the 0.95/0.97 candidate is in band
            assert result.band_precision == pytest.approx(1.0)
            assert result.recall_per_kind.get("transaction") == (1, 1)
            assert "FX-V1" in result.found_gt

    def test_provider_error_recorded(self, tmp_path: Path) -> None:
        feature = _fixture_feature(tmp_path)

        class _FailingProvider:
            label = "failing"

            def classify(self, schema: type[Any], items: list[str]) -> list[dict[str, Any]]:
                raise ClassificationError("boom")

        result = run_arm_over_feature("arm x", _FailingProvider(), feature)
        assert result.error == "boom"
        verdict, reasons = go_no_go([result])
        assert verdict == "STOP"
        assert reasons == ["the arm produced no measurable result on any feature"]

    def test_arm2_stub_cost_is_unknown(self, tmp_path: Path) -> None:
        feature = _fixture_feature(tmp_path)

        def transport(request: dict[str, Any]) -> dict[str, Any]:
            return {
                "answers": [
                    {"id": "item0:target", "value": "ledger"},
                    {"id": "item0:kind", "value": "transaction"},
                    {"id": "item0:confidence", "value": 0.9},
                ]
            }

        provider = SystemOneClassifyProvider(
            base_url="http://stub", api_key="x", transport=transport
        )
        result = run_arm_over_feature("arm 2 (stub)", provider, feature)
        assert result.cost_usd is None  # no billed price for a stub arm


class TestGoNoGo:
    def _result(
        self, precision: float | None, cost: float = 0.01, duration: float = 30.0
    ) -> ArmFeatureResult:
        r = ArmFeatureResult(arm="a", feature="f")
        if precision is None:
            r.band_total = 0
            return r
        r.band_total = 10
        r.band_correct = round(precision * 10)
        r.cost_usd = cost
        r.duration_s = duration
        return r

    def test_go_adjust_stop(self) -> None:
        assert go_no_go([self._result(0.9)])[0] == "GO"
        assert go_no_go([self._result(0.8)])[0] == "ADJUST"
        assert go_no_go([self._result(0.5)])[0] == "STOP"
        assert go_no_go([self._result(0.9, cost=0.09)])[0] == "ADJUST"
        assert go_no_go([self._result(0.9, duration=900.0)])[0] == "ADJUST"
        assert go_no_go([self._result(None)])[0] == "STOP"

    def test_vacuous_band_does_not_gate_arm(self) -> None:
        # v0.3.1: a feature with zero >=0.9-band candidates is undecidable
        # (vacuous), recorded, and non-gating; the arm verdict rests on the
        # measurable features.
        verdict, reasons = go_no_go([self._result(None), self._result(0.9)])
        assert verdict == "GO"
        assert any("vacuous" in reason for reason in reasons)

    def test_all_vacuous_is_stop(self) -> None:
        verdict, reasons = go_no_go([self._result(None), self._result(None)])
        assert verdict == "STOP"
        assert any("undecidable" in reason for reason in reasons)

    def test_worst_feature_gates_the_arm(self) -> None:
        verdict, reasons = go_no_go([self._result(0.95), self._result(0.75)])
        assert verdict == "ADJUST"
        # round(0.75 * 10) == 8 correct, rendered as "0.80"
        assert any("0.80" in reason for reason in reasons)

    def test_suggested_route_high_from_data(self, tmp_path: Path) -> None:
        feature = _fixture_feature(tmp_path)
        provider = _DictProvider(
            [
                dict(_ARM1_RESULTS[0], confidence=0.92),
                dict(_ARM1_RESULTS[1], confidence=0.55),
            ]
        )
        result = run_arm_over_feature("arm 1 (stub)", provider, feature)
        # Both candidates are correct, so the data supports the lower band edge.
        assert suggested_route_high([result], features=(feature,)) == 0.55

    def test_suggested_route_high_none_when_top_candidate_wrong(self, tmp_path: Path) -> None:
        feature = _fixture_feature(tmp_path)
        wrong = dict(_ARM1_RESULTS[0], kind="ui")  # right row, wrong kind
        provider = _DictProvider([dict(wrong, confidence=0.99)])
        result = run_arm_over_feature("arm 1 (stub)", provider, feature)
        assert suggested_route_high([result], features=(feature,)) is None


class TestClefMapping:
    """Arm-2 clef-flash adapter pinned by the recorded live probes (X-C3)."""

    @staticmethod
    def _probes() -> dict[str, Any]:
        import json

        path = Path(__file__).parent / "fixtures" / "classifier-clef-flash-probes.json"
        return json.loads(path.read_text(encoding="utf-8"))

    def test_recorded_probes_round_trip(self) -> None:
        fx = self._probes()
        pairs = [
            (fx["request_risk_segment"], fx["response_risk_segment"]),
            (fx["request_control_segment"], fx["response_control_segment"]),
        ]
        seen: list[dict[str, Any]] = []

        def transport(request: dict[str, Any]) -> dict[str, Any]:
            seen.append(request)
            for req, resp in pairs:
                if request.get("state") == req["state"]:
                    return resp
            raise AssertionError("request state is not pinned by the fixture")

        provider = ClefClassifyProvider("", "", "", transport=transport)
        results = provider.classify(IntakeItem, [req["state"] for req, _ in pairs])
        # The outgoing requests reproduce the recorded requests exactly —
        # the schema→question mapping is pinned (X-C3).
        assert seen == [req for req, _ in pairs]
        risk, control = results
        assert risk["target"] == "rr"
        assert risk["kind"] == "none"  # non-ledger -> deterministic default
        assert risk["confidence"] == pytest.approx(0.2096)  # decoder confidence
        # The fixture's recorded state carries its own "Segment: " prefix, so
        # the excerpt (no "\n\n" to split on) starts with it; production items
        # are "Anchor: ...\n\n<body>" and excerpt the body.
        assert risk["statement"].startswith("Segment: The import save must be atomic")
        assert control["target"] == "none"
        assert control["confidence"] == pytest.approx(0.8271)
        assert provider.last_usage == {"prompt_tokens": 485 + 501, "completion_tokens": 0}
        assert provider.last_cost_usd == pytest.approx(round(0.038 * 986 / 1_000_000, 6))

    def test_bad_target_choice_refused(self) -> None:
        fx = self._probes()
        response = json.loads(json.dumps(fx["response_risk_segment"]))
        response["result"]["answers"]["target"]["choice"] = "banana"
        provider = ClefClassifyProvider("", "", "", transport=lambda request: response)
        with pytest.raises(ClassificationError, match="out of vocabulary"):
            provider.classify(IntakeItem, [fx["request_risk_segment"]["state"]])

    def test_inconsistent_ledger_kind_kept_verbatim(self) -> None:
        # A joint answer pairing ledger with "not-applicable" is tolerated —
        # kind is free text at draft time and validates at promotion (DN-C4).
        fx = self._probes()
        response = json.loads(json.dumps(fx["response_risk_segment"]))
        response["result"]["answers"]["target"]["choice"] = "ledger"
        response["result"]["answers"]["target"]["probabilities"] = {
            "ledger": 0.9,
            "rr": 0.05,
            "oq": 0.02,
            "none": 0.03,
        }
        response["result"]["answers"]["kind"]["choice"] = "not-applicable"
        provider = ClefClassifyProvider("", "", "", transport=lambda request: response)
        results = provider.classify(IntakeItem, [fx["request_risk_segment"]["state"]])
        assert results[0]["target"] == "ledger"
        assert results[0]["kind"] == "not-applicable"  # verbatim, promotion-time validated

    def test_transport_failure_wrapped(self) -> None:
        def transport(request: dict[str, Any]) -> dict[str, Any]:
            raise RuntimeError("connection refused")

        provider = ClefClassifyProvider("", "", "", transport=transport)
        with pytest.raises(ClassificationError, match="clef request failed"):
            provider.classify(IntakeItem, ["anything"])


class TestHarnessNoneFilter:
    def test_none_rows_filtered_before_scoring(self, tmp_path: Path) -> None:
        feature = _fixture_feature(tmp_path)
        provider = _DictProvider(
            [
                {
                    "target": "none",
                    "kind": "none",
                    "statement": "Revision notes only; nothing register-worthy.",
                    "severity": "medium",
                    "blocking": False,
                    "anchor": "",
                    "confidence": 0.99,  # high confidence, but never a candidate
                },
                dict(_ARM1_RESULTS[0]),
            ]
        )
        result = run_arm_over_feature("arm 1 (stub)", provider, feature)
        assert result.error == ""
        assert result.none_count == 1
        assert len(result.items) == 1
        # X-C4: the >=0.9 band is computed over candidates only.
        assert result.band_total == 1
        assert result.band_precision == pytest.approx(1.0)
        assert result.found_gt == {"FX-V1"}
