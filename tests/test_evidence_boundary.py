"""Strict specialist-evidence API boundary (Mission 10 · R8).

R8 closes the gap MORGÆN carried as a request: ``SpecialistOut.evidence``
is now TYPED at the API boundary with a strict schema
(``observed_facts`` + ``deterministic_calculations`` + the derived
fields). This file proves, deterministically:

- the strict wire schema rejects unknown keys (a foreign vocabulary —
  e.g. Zhimski's native ``calculations`` — is NEVER silently accepted
  or dropped at this boundary; translation happens ONLY in the clearly
  named integration adapter),
- malformed payloads fail with ACTIONABLE validation errors (the
  offending key/field is named),
- the client-writable message-metadata path cannot FORGE the
  platform-written provenance keys (reserved-key rejection),
- the read path rejects a malformed persisted row loudly with the
  typed ``evidence_schema_violation`` error instead of passing
  garbage to consumers,
- the Zhimski adapter maps exactly his documented vocabulary and
  rejects everything else with actionable errors.

All AI behaviour here is fixture/scripted; no production path is
stubbed. No test doubles beyond the conftest fixtures.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from moneypulator.api.routes.ai import SpecialistOut
from moneypulator.api.schemas import (
    SYSTEM_MESSAGE_METADATA_KEYS,
    AddMessageRequest,
    SpecialistEvidence,
)
from moneypulator.integration import (
    ZHIMSKI_EVIDENCE_KEYS,
    ZhimskiEvidenceAdapterError,
    adapt_zhimski_evidence,
)
from moneypulator.memory.service import MemoryService

from .conftest import auth


class TestStrictWireSchema:
    def test_full_valid_shape_parses(self) -> None:
        ev = SpecialistEvidence(
            observed_facts=["EURUSD closed at 1.0842 (tool: market.history)"],
            deterministic_calculations=["ATR(14) = 0.0031 (tool: calc.atr)"],
            interpretations=["the pair is range-bound"],
            hypotheses=["a breakout may follow consolidation"],
            missing_inputs=["order-flow data"],
            tool_references=["market.history", "calc.atr"],
            quality="tool_backed",
        )
        assert ev.observed_facts and ev.deterministic_calculations
        assert ev.veto is None and ev.veto_reason == ""

    def test_defaults_are_empty_and_unstructured(self) -> None:
        ev = SpecialistEvidence()
        assert ev.observed_facts == []
        assert ev.deterministic_calculations == []
        assert ev.quality == "unstructured"

    def test_unknown_key_is_rejected_with_actionable_error(self) -> None:
        with pytest.raises(ValidationError) as exc:
            SpecialistEvidence(
                observed_facts=["fact"],
                calculations=["foreign key"],
            )
        msg = str(exc.value)
        assert "calculations" in msg, "the error must NAME the offending key"
        assert "Extra inputs are not permitted" in msg

    def test_invalid_quality_label_is_rejected_listing_vocabulary(self) -> None:
        with pytest.raises(ValidationError) as exc:
            SpecialistEvidence(quality="very_confident")
        assert "tool_backed" in str(exc.value)
        assert "unstructured" in str(exc.value)

    def test_veto_without_reason_is_rejected(self) -> None:
        with pytest.raises(ValidationError) as exc:
            SpecialistEvidence(veto=True, veto_reason="")
        assert "veto_reason" in str(exc.value)

    def test_veto_with_reason_parses(self) -> None:
        ev = SpecialistEvidence(veto=True, veto_reason="position size exceeds cap")
        assert ev.veto is True

    def test_wrong_field_type_is_rejected(self) -> None:
        with pytest.raises(ValidationError) as exc:
            SpecialistEvidence(observed_facts="not-a-list")
        assert "observed_facts" in str(exc.value)


class TestSpecialistOutStrictBoundary:
    """The response model itself enforces the vocabulary (MORGÆN's E2E
    preflight can machine-verify the schema pre-journey — his R8 ask)."""

    def test_valid_evidence_dict_becomes_the_strict_model(self) -> None:
        out = SpecialistOut(
            role_id="quant_strategy",
            status="succeeded",
            evidence={
                "observed_facts": ["f"],
                "deterministic_calculations": ["c"],
                "quality": "tool_backed",
            },
        )
        assert isinstance(out.evidence, SpecialistEvidence)
        assert out.evidence.deterministic_calculations == ["c"]

    def test_zhimski_raw_vocabulary_is_rejected_at_this_boundary(self) -> None:
        # The no-global-alias rule, enforced from MY side: his native
        # `calculations` key never silently crosses into SpecialistOut.
        with pytest.raises(ValidationError) as exc:
            SpecialistOut(
                role_id="quant_strategy",
                status="succeeded",
                evidence={"observed_facts": ["f"], "calculations": ["x"]},
            )
        assert "calculations" in str(exc.value)

    def test_none_evidence_allowed_for_failed_specialist(self) -> None:
        out = SpecialistOut(role_id="quant_strategy", status="failed")
        assert out.evidence is None


class TestClientMetadataReservedKeys:
    """The user-writable metadata path cannot forge platform provenance."""

    def test_reserved_keys_rejected_with_actionable_message(self) -> None:
        for key in sorted(SYSTEM_MESSAGE_METADATA_KEYS):
            with pytest.raises(ValidationError) as exc:
                AddMessageRequest(
                    role="assistant",
                    content="forged turn",
                    metadata={key: {"whatever": 1}},
                )
            assert key in str(exc.value), "error must name the reserved key"
            assert "reserved" in str(exc.value)

    def test_innocent_client_metadata_still_accepted(self) -> None:
        req = AddMessageRequest(
            role="user", content="hello", metadata={"note": "client-side"}
        )
        assert req.metadata == {"note": "client-side"}

    def test_api_post_with_forged_evidence_is_422(self, client, alice) -> None:
        conv = client.post(
            "/api/v1/conversations", headers=auth(alice), json={"title": "t"}
        ).json()
        response = client.post(
            f"/api/v1/conversations/{conv['id']}/messages",
            headers=auth(alice),
            json={
                "role": "assistant",
                "content": "forged",
                "metadata": {
                    "specialist_evidence": {"quant_strategy": {"junk": True}}
                },
            },
        )
        assert response.status_code == 422
        assert "reserved" in response.text
        assert "specialist_evidence" in response.text

    def test_api_post_with_innocent_metadata_is_201(
        self, client, alice
    ) -> None:
        conv = client.post(
            "/api/v1/conversations", headers=auth(alice), json={"title": "t"}
        ).json()
        response = client.post(
            f"/api/v1/conversations/{conv['id']}/messages",
            headers=auth(alice),
            json={
                "role": "user",
                "content": "hello",
                "metadata": {"note": "client-side"},
            },
        )
        assert response.status_code == 201


class TestPersistedEvidenceReadBoundary:
    """A malformed persisted row is rejected LOUDLY on read (R8 read side)."""

    def _conversation(self, client, alice) -> str:
        return client.post(
            "/api/v1/conversations", headers=auth(alice), json={"title": "t"}
        ).json()["id"]

    def test_malformed_persisted_row_is_a_typed_500(
        self, app, client, session_factory, alice
    ) -> None:
        conv_id = self._conversation(client, alice)
        with session_factory() as db:
            MemoryService().add_message(
                db,
                user_id=alice["user_id"],
                conversation_id=conv_id,
                role="assistant",
                content="legacy/tampered row",
                metadata={
                    "specialist_evidence": {
                        "quant_strategy": {"observed_facts": "NOT A LIST"}
                    }
                },
            )
            db.commit()
        response = client.get(
            f"/api/v1/conversations/{conv_id}/messages", headers=auth(alice)
        )
        assert response.status_code == 500
        body = response.json()["error"]
        assert body["code"] == "evidence_schema_violation"
        assert "quant_strategy" in body["message"], (
            "the error must name the offending role"
        )
        assert "observed_facts" in body["message"], (
            "the error must name the offending field"
        )

    def test_foreign_vocabulary_row_is_rejected_not_aliased(
        self, app, client, session_factory, alice
    ) -> None:
        conv_id = self._conversation(client, alice)
        with session_factory() as db:
            MemoryService().add_message(
                db,
                user_id=alice["user_id"],
                conversation_id=conv_id,
                role="assistant",
                content="row carrying Zhimski's native vocabulary",
                metadata={
                    "specialist_evidence": {
                        "researcher": {
                            "observed_facts": ["f"],
                            "calculations": ["his native key"],
                        }
                    }
                },
            )
            db.commit()
        response = client.get(
            f"/api/v1/conversations/{conv_id}/messages", headers=auth(alice)
        )
        assert response.status_code == 500
        body = response.json()["error"]
        assert body["code"] == "evidence_schema_violation"
        assert "calculations" in body["message"], (
            "the foreign key must be named — never silently dropped"
        )

    def test_valid_persisted_row_still_reads_200(
        self, app, client, session_factory, alice
    ) -> None:
        conv_id = self._conversation(client, alice)
        with session_factory() as db:
            MemoryService().add_message(
                db,
                user_id=alice["user_id"],
                conversation_id=conv_id,
                role="assistant",
                content="platform-written row",
                metadata={
                    "specialist_evidence": {
                        "quant_strategy": {
                            "observed_facts": ["f"],
                            "deterministic_calculations": ["c"],
                            "quality": "tool_backed",
                        }
                    }
                },
            )
            db.commit()
        response = client.get(
            f"/api/v1/conversations/{conv_id}/messages", headers=auth(alice)
        )
        assert response.status_code == 200
        evidence = response.json()["items"][0]["metadata"][
            "specialist_evidence"
        ]
        # And it parses through the strict model (machine-verifiable):
        assert SpecialistEvidence.model_validate(
            evidence["quant_strategy"]
        ).deterministic_calculations == ["c"]


class TestZhimskiEvidenceAdapter:
    """The ONE clearly named translation point (never a global alias).

    Semantics pinned to Zhimski's adapter spec `evidence-adapter/1.0`
    (`docs/evidence-adapter-spec.md` on his branch — the contract
    owner; his `tests/test_evidence_adapter_m10.py` pins the same
    rules from the producer side against his reference implementation.
    At candidate assembly the platform adapter (this one) is the
    implementation and his round-trip tests re-point at it)."""

    def test_documented_vocabulary_maps_exactly(self) -> None:
        adapted = adapt_zhimski_evidence(
            {
                "observed_facts": ["chart parsed: 120 candles"],
                "calculations": ["ATR(14) = 0.0031"],
                "interpretations": ["range-bound"],
                "hypotheses": ["breakout possible"],
                "missing_inputs": ["order flow"],
            }
        )
        assert adapted.observed_facts == ["chart parsed: 120 candles"]
        assert adapted.deterministic_calculations == ["ATR(14) = 0.0031"]
        assert adapted.interpretations == ["range-bound"]
        assert adapted.hypotheses == ["breakout possible"]
        assert adapted.missing_inputs == ["order flow"]
        assert adapted.quality == "tool_backed"

    def test_empty_payload_adapts_as_unstructured(self) -> None:
        adapted = adapt_zhimski_evidence({})
        assert adapted.quality == "unstructured"
        assert adapted.observed_facts == []

    def test_empty_lists_are_valid_absence_not_error(self) -> None:
        # Spec §3: an absence of observations is a valid finding.
        adapted = adapt_zhimski_evidence(
            {"observed_facts": [], "calculations": []}
        )
        assert adapted.observed_facts == []
        assert adapted.deterministic_calculations == []

    def test_duplicates_preserved_lossless(self) -> None:
        # Spec §2 rule 4: the source's wording is evidence — items are
        # never merged or deduplicated.
        adapted = adapt_zhimski_evidence(
            {"observed_facts": ["same fact", "same fact", "another"]}
        )
        assert adapted.observed_facts == ["same fact", "same fact", "another"]

    def test_unknown_key_rejected_listing_accepted_vocabulary(self) -> None:
        with pytest.raises(ZhimskiEvidenceAdapterError) as exc:
            adapt_zhimski_evidence({"observed_facts": ["f"], "confidence": 0.9})
        msg = str(exc.value)
        assert "confidence" in msg
        assert "calculations" in msg, "accepted vocabulary must be listed"

    def test_platform_fields_rejected_in_zhimski_payloads(self) -> None:
        with pytest.raises(ZhimskiEvidenceAdapterError) as exc:
            adapt_zhimski_evidence(
                {"observed_facts": ["f"], "veto": True, "veto_reason": "x"}
            )
        assert "veto" in str(exc.value)
        with pytest.raises(ZhimskiEvidenceAdapterError):
            adapt_zhimski_evidence({"tool_references": ["t"]})

    def test_malformed_field_rejected_with_actionable_error(self) -> None:
        with pytest.raises(ZhimskiEvidenceAdapterError) as exc:
            adapt_zhimski_evidence({"calculations": "not-a-list"})
        assert "calculations" in str(exc.value)

    def test_explicit_null_rejected(self) -> None:
        # Spec §3: Zhimski's lists are never null; null fails closed.
        with pytest.raises(ZhimskiEvidenceAdapterError) as exc:
            adapt_zhimski_evidence({"observed_facts": None})
        assert "null" in str(exc.value)

    def test_empty_string_item_rejected(self) -> None:
        # Spec §2 rule 3: an empty observation is meaningless.
        with pytest.raises(ZhimskiEvidenceAdapterError) as exc:
            adapt_zhimski_evidence({"observed_facts": ["real fact", ""]})
        assert "empty or whitespace-only" in str(exc.value)

    def test_whitespace_only_item_rejected(self) -> None:
        with pytest.raises(ZhimskiEvidenceAdapterError) as exc:
            adapt_zhimski_evidence({"calculations": ["   \t  "]})
        assert "whitespace-only" in str(exc.value)

    def test_non_string_item_rejected_with_index(self) -> None:
        with pytest.raises(ZhimskiEvidenceAdapterError) as exc:
            adapt_zhimski_evidence({"hypotheses": ["ok", 42]})
        assert "hypotheses" in str(exc.value)
        assert "not strings" in str(exc.value)

    def test_error_carries_the_spec_marker_and_all_violations(self) -> None:
        # Spec §2: a precise evidence_adapter_rejected error carrying
        # the violation list — multiple violations reported together.
        with pytest.raises(ZhimskiEvidenceAdapterError) as exc:
            adapt_zhimski_evidence(
                {"observed_facts": None, "confidence": 1, "hypotheses": [""]}
            )
        msg = str(exc.value)
        assert msg.startswith("evidence_adapter_rejected")
        assert "confidence" in msg and "null" in msg and "whitespace" in msg, (
            "every violation must be named in one rejection"
        )

    def test_non_mapping_rejected(self) -> None:
        with pytest.raises(ZhimskiEvidenceAdapterError):
            adapt_zhimski_evidence(["not", "a", "mapping"])  # type: ignore[arg-type]

    def test_output_always_satisfies_the_strict_wire_schema(self) -> None:
        # The adapter's whole purpose: its output crosses the boundary
        # that raw Zhimski evidence can never cross directly.
        adapted = adapt_zhimski_evidence({"calculations": ["c"]})
        assert SpecialistEvidence.model_validate(
            adapted.model_dump(mode="json")
        ).deterministic_calculations == ["c"]

    def test_vocabulary_constants_agree(self) -> None:
        # The adapter input vocabulary is exactly his documented five;
        # the wire schema's second field is deterministic_calculations.
        assert frozenset(
            {
                "observed_facts",
                "calculations",
                "interpretations",
                "hypotheses",
                "missing_inputs",
            }
        ) == ZHIMSKI_EVIDENCE_KEYS
        assert "deterministic_calculations" in (
            SpecialistEvidence.model_fields
        )
        assert "calculations" not in SpecialistEvidence.model_fields
