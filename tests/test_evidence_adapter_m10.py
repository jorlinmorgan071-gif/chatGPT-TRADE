"""Mission 10 §2-3: evidence-adapter contract tests.

The adapter itself is specified (docs/evidence-adapter-spec.md) and
pinned here as a PURE REFERENCE IMPLEMENTATION
(`tests/_evidence_adapter_reference.py`) — the function the unified
candidate's adapter must satisfy. Nothing in `src/` is aliased or
renamed (directive). These tests prove: round-trip meaning preservation,
the exact field mapping, fail-closed validation, empty-list validity,
my domain vocabulary unchanged, and the strategy_name rule.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from moneypulator.trading.strategy.engine import Decision

from ._evidence_adapter_reference import (
    ADAPTER_VERSION,
    EvidenceAdapterError,
    adapt_zhimski_evidence,
)


def _zhimski_evidence(**overrides) -> dict:
    base = {
        "observed_facts": [
            "image png 900x500",
            "instrument candidates seen in text: EURUSD",
        ],
        "calculations": [
            "deterministic structure over persisted candles: trend state up",
            "market-data match: match (tolerance 1%)",
        ],
        "interpretations": ["candle values are ESTIMATES from the image"],
        "hypotheses": ["the image may contain an order-ticket panel"],
        "missing_inputs": ["timeframe not identifiable from the image"],
        "tool": "research.chart",
        "trace_id": "tr_abc123",
        "evaluated_at": "2027-01-01T00:00:00",
    }
    base.update(overrides)
    return base


class TestRoundTrip:
    def test_every_item_present_exactly_once(self):
        payload = _zhimski_evidence()
        result = adapt_zhimski_evidence(payload)
        assert result["observed_facts"] == payload["observed_facts"]
        assert result["deterministic_calculations"] == \
            payload["calculations"]
        for field in ("interpretations", "hypotheses", "missing_inputs"):
            assert result[field] == payload[field]
        # lossless: item counts identical
        assert len(result["observed_facts"]) == 2
        assert len(result["deterministic_calculations"]) == 2

    def test_no_invention_no_loss(self):
        payload = _zhimski_evidence()
        result = adapt_zhimski_evidence(payload)
        joined_input = " | ".join(
            payload["observed_facts"] + payload["calculations"]
            + payload["interpretations"] + payload["hypotheses"]
            + payload["missing_inputs"]
        )
        joined_output = " | ".join(
            result["observed_facts"] + result["deterministic_calculations"]
            + result["interpretations"] + result["hypotheses"]
            + result["missing_inputs"]
        )
        assert joined_input == joined_output   # verbatim, nothing added

    def test_duplicates_preserved_not_merged(self):
        payload = _zhimski_evidence(
            calculations=["risk = 200", "risk = 200"],
        )
        result = adapt_zhimski_evidence(payload)
        assert result["deterministic_calculations"] == \
            ["risk = 200", "risk = 200"]

    def test_source_identifiers_passed_through(self):
        payload = _zhimski_evidence()
        result = adapt_zhimski_evidence(payload)
        assert result["source_tool"] == "research.chart"
        assert result["source_trace_id"] == "tr_abc123"
        assert result["adapter_version"] == ADAPTER_VERSION

    def test_numeric_content_untouched(self):
        calc = "pip value = 10.000000000000 (Decimal, verbatim)"
        result = adapt_zhimski_evidence(_zhimski_evidence(
            calculations=[calc],
        ))
        assert result["deterministic_calculations"] == [calc]


class TestFieldMapping:
    def test_calculations_maps_to_deterministic_calculations(self):
        result = adapt_zhimski_evidence(_zhimski_evidence())
        assert "calculations" not in result
        assert "deterministic_calculations" in result

    def test_identity_fields_keep_names(self):
        result = adapt_zhimski_evidence(_zhimski_evidence())
        for field in ("observed_facts", "interpretations", "hypotheses",
                     "missing_inputs"):
            assert field in result

    def test_no_platform_fields_fabricated(self):
        """quality/veto/tool_references are Lin's runtime-owned: the
        adapter never fabricates them."""
        result = adapt_zhimski_evidence(_zhimski_evidence())
        for forbidden in ("quality", "veto", "veto_reason", "tool_references"):
            assert forbidden not in result


class TestFailClosed:
    def test_null_field_rejected(self):
        with pytest.raises(EvidenceAdapterError) as err:
            adapt_zhimski_evidence(_zhimski_evidence(observed_facts=None))
        assert "observed_facts" in str(err.value)
        assert "null" in str(err.value).lower()

    def test_non_string_item_rejected(self):
        with pytest.raises(EvidenceAdapterError, match="non-string"):
            adapt_zhimski_evidence(_zhimski_evidence(calculations=[42]))

    def test_unknown_field_rejected(self):
        payload = _zhimski_evidence(confidences=["0.87"])
        with pytest.raises(EvidenceAdapterError, match="unknown") as err:
            adapt_zhimski_evidence(payload)
        assert "confidences" in str(err.value)

    def test_empty_string_item_rejected(self):
        with pytest.raises(EvidenceAdapterError, match="empty"):
            adapt_zhimski_evidence(_zhimski_evidence(hypotheses=[""]))

    def test_whitespace_only_item_rejected(self):
        with pytest.raises(EvidenceAdapterError, match="empty"):
            adapt_zhimski_evidence(_zhimski_evidence(
                observed_facts=["   "],
            ))

    def test_missing_required_field_rejected(self):
        payload = _zhimski_evidence()
        del payload["calculations"]
        with pytest.raises(EvidenceAdapterError, match="missing"):
            adapt_zhimski_evidence(payload)


class TestEmptySemantics:
    def test_empty_lists_valid(self):
        result = adapt_zhimski_evidence(_zhimski_evidence(
            observed_facts=[], calculations=[], interpretations=[],
            hypotheses=[], missing_inputs=[],
        ))
        assert result["observed_facts"] == []
        assert result["deterministic_calculations"] == []

    def test_unavailable_metrics_never_become_zero(self):
        """The adapter must not convert unavailability into numbers:
        a Zhimski unavailable-sensitivity note passes verbatim as a
        calculation string; nothing is invented to fill empty lists."""
        payload = _zhimski_evidence(
            calculations=[
                "cost sensitivity unavailable: the strategy took no "
                "trades under the stress scenarios",
            ],
        )
        result = adapt_zhimski_evidence(payload)
        assert result["deterministic_calculations"] == [
            "cost sensitivity unavailable: the strategy took no trades "
            "under the stress scenarios",
        ]


class TestDomainVocabularyUnchanged:
    def test_zhimski_decision_keeps_calculations(self):
        """Directive: no rename/alias inside the quant domain."""

        evidence_type = Decision.model_fields["evidence"].annotation
        names = set(evidence_type.model_fields.keys())
        assert "calculations" in names
        assert "deterministic_calculations" not in names

    def test_adapter_version_pinned(self):
        assert ADAPTER_VERSION == "evidence-adapter/1.0"


class TestStrategyNameRule:
    def test_required_only_in_mission_creation(self):
        from moneypulator.tools.builtin.missions_alerts import (
            DemoMissionCreateInput,
        )
        from moneypulator.tools.builtin.trading.dataset_tools import (
            DatasetFileInput,
        )
        from moneypulator.tools.builtin.trading.research_tools import (
            ResearchChartInput,
            ResearchStrategiesInput,
            ResearchStrategyInput,
        )
        from moneypulator.tools.builtin.trading.strategy_tools import (
            EvaluateInput,
        )

        field = DemoMissionCreateInput.model_fields["strategy_name"]
        assert field.is_required()
        for model in (
            EvaluateInput, ResearchChartInput, ResearchStrategyInput,
            ResearchStrategiesInput, DatasetFileInput,
        ):
            assert "strategy_name" not in model.model_fields

    def test_mission_create_without_strategy_name_fails(self):
        from moneypulator.tools.builtin.missions_alerts import (
            DemoMissionCreateInput,
        )

        with pytest.raises(ValidationError):
            DemoMissionCreateInput.model_validate({
                "demo_account_id": "acc_1", "name": "n",
                # strategy_name omitted -> required error
            })


class TestDependencyInventory:
    """Mission 10 §4: the machine-readable dependency inventory for
    Lin's single resolver pass - pinned as an artifact (valid JSON,
    every direct dependency has a reason, the recorded SHA is real)."""

    def test_inventory_is_valid_and_reasoned(self):
        import json
        import subprocess
        from pathlib import Path

        path = Path(__file__).parent.parent / "docs" / "dependency-inventory.json"
        data = json.loads(path.read_text())
        assert data["inventory_version"] == "dependency-inventory/1.0"
        # every entry carries a reason
        for group in ("runtime_direct", "dev_direct"):
            for entry in data[group]:
                assert entry["reason"].strip(), entry["name"]
        # the recorded SHA is a real commit that is an ancestor of (or
        # equal to) HEAD - artifacts are written BEFORE a commit lands,
        # so the recorded SHA is typically the parent, never a foreign SHA
        sha = subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True,
        ).stdout.strip()
        recorded = data["verified_at_sha"]
        if recorded != "RESOLVED_AT_RUNTIME_FROM_GIT":
            known = subprocess.run(
                ["git", "rev-parse", "--verify", f"{recorded}^{{commit}}"],
                capture_output=True, text=True,
            )
            ancestor = subprocess.run(
                ["git", "merge-base", "--is-ancestor", recorded, "HEAD"],
                capture_output=True,
            )
            assert known.returncode == 0, f"unknown SHA recorded: {recorded}"
            assert ancestor.returncode == 0, (
                f"recorded SHA {recorded} is not an ancestor of HEAD {sha}"
            )
        # 54-pin clean-install guarantee recorded
        assert data["constraints_file_pins"] == 54
        # duplicate/conflict analysis present
        assert data["duplicates_and_conflicts"]
        assert data["resolver_instructions"]
