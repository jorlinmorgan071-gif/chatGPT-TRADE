"""Document evidence (Mission 04 section 5): typed claims with locators,
verification against authoritative metadata, sizing gate honesty."""

from __future__ import annotations

from decimal import Decimal

import pytest
from pydantic import ValidationError

from moneypulator.trading.document_evidence import (
    SIZING_CRITICAL_TERMS,
    ContractTermClaim,
    DocLocator,
    DocumentEvidence,
    FormulaClaim,
    StrategyRuleClaim,
    verify_contract_terms,
)
from moneypulator.trading.instruments import InstrumentSpec

from .conftest import eurusd_spec


def spec() -> InstrumentSpec:
    return InstrumentSpec.model_validate(eurusd_spec())


def locator(**overrides) -> DocLocator:
    fields = {"document_id": "doc-1", "document_kind": "pdf", "page": 3}
    fields.update(overrides)
    return DocLocator(**fields)


def claim(term: str, value: str | None, *, text: str = "quoted",
          loc: DocLocator | None = None) -> ContractTermClaim:
    return ContractTermClaim(
        term=term, value=value, text=text, locator=loc or locator(),
    )


def full_matching_claims() -> list[ContractTermClaim]:
    return [
        claim("contract_size", "100000"),
        claim("tick_size", "0.00001"),
        claim("pip_size", "0.0001"),
        claim("lot_step", "0.01"),
        claim("min_volume", "0.01"),
        claim("leverage", "30"),
    ]


class TestLocator:
    def test_page_locator_valid(self):
        assert locator().page == 3

    def test_sheet_row_locator_valid(self):
        loc = DocLocator(
            document_id="d", document_kind="xlsx", sheet="Terms", row=17
        )
        assert loc.sheet == "Terms" and loc.row == 17

    def test_claim_without_location_rejected(self):
        with pytest.raises(ValidationError, match="without location"):
            DocLocator(document_id="d", document_kind="pdf")

    def test_locator_is_auditable_reference(self):
        loc = locator(page=3)
        dumped = loc.model_dump(mode="json")
        assert dumped["document_id"] == "doc-1"
        assert dumped["page"] == 3


class TestVerificationHappyPath:
    def test_all_critical_terms_matching_opens_gate(self):
        evidence = DocumentEvidence(
            document_id="doc-1",
            contract_terms=full_matching_claims(),
        )
        verification = verify_contract_terms(
            evidence, spec(), account_leverage=Decimal("30")
        )
        assert verification.sizing_gate == "permitted"
        assert verification.blocking_reasons == []
        assert sorted(verification.matched) == sorted(SIZING_CRITICAL_TERMS)
        assert verification.method.endswith("claims are untrusted evidence")
        assert "authoritative" in verification.method

    def test_guarantees_encoded(self):
        verification = verify_contract_terms(
            DocumentEvidence(document_id="d", contract_terms=[]), spec()
        )
        assert len(verification.guarantees) == 4
        assert "never contribute values" in verification.guarantees[1]

    def test_value_per_pip_hand_computed_match(self):
        # 0.0001 pip * 100000 contract * 1.0 volume * rate 1 = 10 USD.
        evidence = DocumentEvidence(
            document_id="doc-1",
            contract_terms=[
                claim("value_per_pip", "10"),
                *full_matching_claims(),
            ],
        )
        verification = verify_contract_terms(
            evidence, spec(), account_leverage=Decimal("30")
        )
        assert "value_per_pip" in verification.matched
        assert verification.sizing_gate == "permitted"

    def test_value_per_pip_mismatch_detected(self):
        evidence = DocumentEvidence(
            document_id="doc-1",
            contract_terms=[claim("value_per_pip", "9")],
        )
        verification = verify_contract_terms(evidence, spec())
        assert "value_per_pip" in verification.mismatched


class TestVerificationBlocks:
    def test_mismatch_blocks_sizing_with_reason(self):
        evidence = DocumentEvidence(
            document_id="doc-1",
            contract_terms=[
                claim("tick_size", "0.001", text="min increment 0.001"),
                *full_matching_claims()[1:],
            ],
        )
        verification = verify_contract_terms(evidence, spec())
        assert verification.sizing_gate == "blocked"
        assert "tick_size" in verification.mismatched
        assert any(
            "document says 0.001" in reason
            for reason in verification.blocking_reasons
        )

    def test_missing_critical_terms_block(self):
        evidence = DocumentEvidence(
            document_id="doc-1",
            contract_terms=[claim("contract_size", "100000")],
        )
        verification = verify_contract_terms(evidence, spec())
        assert verification.sizing_gate == "blocked"
        assert "tick_size" in verification.missing_terms
        assert "leverage" in verification.missing_terms

    def test_leverage_unverifiable_without_account_metadata(self):
        evidence = DocumentEvidence(
            document_id="doc-1",
            contract_terms=[
                claim("leverage", "500", text="1:500 advertised"),
                *[c for c in full_matching_claims() if c.term != "leverage"],
            ],
        )
        verification = verify_contract_terms(evidence, spec())
        assert "leverage" in verification.unverifiable
        assert verification.sizing_gate == "blocked"
        assert any(
            "no authoritative source" in reason
            for reason in verification.blocking_reasons
        )

    def test_leverage_verified_against_account_value(self):
        evidence = DocumentEvidence(
            document_id="doc-1",
            contract_terms=[
                claim("leverage", "30"),
                *[c for c in full_matching_claims() if c.term != "leverage"],
            ],
        )
        verification = verify_contract_terms(
            evidence, spec(), account_leverage=Decimal("30")
        )
        assert "leverage" in verification.matched
        assert verification.sizing_gate == "permitted"

    def test_ambiguous_claim_blocks(self):
        evidence = DocumentEvidence(
            document_id="doc-1",
            contract_terms=[
                ContractTermClaim(
                    term="tick_size", value=None, text="variable spread",
                    locator=locator(),
                ),
            ],
        )
        verification = verify_contract_terms(evidence, spec())
        assert "tick_size" in verification.ambiguous
        assert verification.sizing_gate == "blocked"

    def test_conflicting_claims_block(self):
        evidence = DocumentEvidence(
            document_id="doc-1",
            contract_terms=[
                claim("tick_size", "0.00001"),
                claim("tick_size", "0.0001", loc=locator(page=7)),
            ],
        )
        verification = verify_contract_terms(evidence, spec())
        assert "tick_size" in verification.conflicting
        assert verification.sizing_gate == "blocked"
        assert any("conflicting" in r for r in verification.blocking_reasons)

    def test_margin_requirement_unverifiable_but_not_critical(self):
        evidence = DocumentEvidence(
            document_id="doc-1",
            contract_terms=[
                claim("margin_requirement", "0.5", text="50% margin"),
                *full_matching_claims(),
            ],
        )
        verification = verify_contract_terms(
            evidence, spec(), account_leverage=Decimal("30")
        )
        assert "margin_requirement" in verification.unverifiable
        # Not sizing-critical: the gate stays open, but the term is REPORTED.
        assert verification.sizing_gate == "permitted"

    def test_off_spec_value_claim_uses_authority_not_document(self):
        # Document claims max_volume 200 (authority says 100): mismatch blocks.
        evidence = DocumentEvidence(
            document_id="doc-1",
            contract_terms=[
                claim("max_volume", "200"),
                *full_matching_claims(),
            ],
        )
        verification = verify_contract_terms(
            evidence, spec(), account_leverage=Decimal("30")
        )
        assert "max_volume" in verification.mismatched
        assert verification.sizing_gate == "blocked"


class TestClaimFamilies:
    def test_strategy_rules_inventoried_as_untested(self):
        evidence = DocumentEvidence(
            document_id="doc-1",
            contract_terms=full_matching_claims(),
            strategy_rules=[StrategyRuleClaim(
                text="buy when RSI(14) < 30 on H1",
                parameters={"rsi_period": Decimal("14")},
                locator=locator(page=5),
                extracted_by="lin-pdf-tool",
            )],
        )
        verification = verify_contract_terms(
            evidence, spec(), account_leverage=Decimal("30")
        )
        assert len(verification.strategy_rules) == 1
        assert verification.strategy_rules[0]["extracted_by"] == "lin-pdf-tool"
        assert "untested" in str(verification.strategy_rules[0]["status"])

    def test_formulae_verified_by_deterministic_engine(self):
        # Since Mission 05 the real parse+bind+evaluate engine exists; a
        # formula with unbound/unparseable parts stays honestly unverified.
        evidence = DocumentEvidence(
            document_id="doc-1",
            formulae=[
                FormulaClaim(
                    formula="stop = entry - 2 * ATR(14)",
                    variables=["entry", "ATR14"],
                    locator=locator(page=6),
                ),
                FormulaClaim(
                    formula="pip_size * contract_size * volume",
                    variables=["pip_size", "contract_size", "volume"],
                    locator=locator(page=7),
                ),
            ],
        )
        verification = verify_contract_terms(evidence, spec())
        statuses = {f["formula"]: str(f["status"]) for f in verification.formulae}
        # "stop = entry - 2 * ATR(14)" contains "=" and function-call
        # syntax: outside the whitelisted grammar -> honestly unparseable
        # (never faked; the note says so verbatim).
        assert "verdict: unparseable" in statuses["stop = entry - 2 * ATR(14)"]
        unparseable_note = next(
            v["note"] for v in verification.formula_verifications
            if v["verdict"] == "unparseable"
        )
        assert "never faked" in str(unparseable_note)
        # The pip-value formula binds to authoritative spec values and
        # reproduces the authoritative pip value deterministically.
        assert "matches_authoritative_value" in statuses[
            "pip_size * contract_size * volume"
        ]

    def test_document_evidence_locator_counts(self):
        evidence = DocumentEvidence(
            document_id="doc-1",
            contract_terms=full_matching_claims(),
            strategy_rules=[StrategyRuleClaim(
                text="rule", locator=locator(page=4)
            )],
            formulae=[FormulaClaim(formula="f", locator=locator(page=5))],
        )
        counts = evidence.locator_counts()
        assert counts["contract_terms"] == 6
        assert counts["strategy_rules"] == 1
        assert counts["formulae"] == 1
        assert counts["all_located"] == 8

    def test_verdicts_carry_locators_for_audit(self):
        evidence = DocumentEvidence(
            document_id="doc-1",
            contract_terms=[
                ContractTermClaim(
                    term="tick_size", value=Decimal("0.001"),
                    text="quoted from termsheet",
                    locator=locator(document_kind="pdf", page=9),
                ),
            ],
        )
        verification = verify_contract_terms(evidence, spec())
        verdict = verification.verdicts[0]
        assert verdict.verdict == "mismatch"
        assert verdict.locator.page == 9
        assert verdict.text == "quoted from termsheet"
        assert verdict.authoritative == "0.00001"
        assert verdict.claimed == "0.001"
