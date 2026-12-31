"""Typed document evidence: claims extracted from user documents are UNTRUSTED.

This is the typed consumption contract for document/PDF tool output (Lin's
shared layer, or any future extractor): every extracted item arrives as a
claim carrying an auditable locator (document id, page/sheet/row/line) and
the identity of the extractor. Three claim families are supported:

- contract terms (contract_size, tick_size, pip_size, lot_step, volumes,
  leverage, value_per_pip, ...) - these can be VERIFIED against an
  authoritative ``InstrumentSpec`` (plus caller-supplied account leverage);
- strategy rules - inventory only: verification requires backtest/forward
  evidence, which this module explicitly does not perform;
- formulae - inventory only: no symbolic math engine exists here and none
  is faked.

The hard rule encoded in the verification gate: sizing is computed ONLY
from authoritative metadata. Document claims never contribute values;
verification compares claims against authority and reports mismatches,
unverifiable terms and coverage gaps. A sizing decision is permitted only
when every sizing-critical term is claimed once, consistently, and matches
authority exactly.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .instruments import InstrumentSpec

DocumentKind = Literal["pdf", "xlsx", "csv", "docx", "image", "text", "unknown"]
TermName = Literal[
    "contract_size", "tick_size", "pip_size", "lot_step", "min_volume",
    "max_volume", "leverage", "value_per_pip", "margin_requirement", "other",
]

#: Terms that sizing depends on. All of them must be claimed, consistently,
#: and match authority before the sizing gate opens.
SIZING_CRITICAL_TERMS: tuple[TermName, ...] = (
    "contract_size", "tick_size", "pip_size", "lot_step", "min_volume",
    "leverage",
)

#: Terms that have NO authoritative source inside this platform (the broker
#: account is external); claims about them are always unverifiable here.
_NON_AUTHORITATIVE_TERMS: frozenset[TermName] = frozenset(
    {"margin_requirement", "other"}
)

_GUARANTEES = (
    "sizing is computed ONLY from authoritative instrument/account metadata",
    "document claims never contribute values to sizing",
    "verification compares; it never imports",
    "unverifiable or ambiguous terms are reported, never defaulted",
)


class DocLocator(BaseModel):
    """Where a claim sits inside a document (auditable reference)."""

    model_config = ConfigDict(extra="forbid")

    document_id: str = Field(min_length=1, max_length=128)
    document_kind: DocumentKind = "unknown"
    page: int | None = Field(default=None, ge=1)
    sheet: str | None = Field(default=None, min_length=1, max_length=64)
    row: int | None = Field(default=None, ge=1)
    line: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def _must_locate(self) -> DocLocator:
        if not any((self.page, self.sheet, self.row, self.line)):
            raise ValueError(
                "claim without location cannot be audited: set at least one "
                "of page/sheet/row/line"
            )
        return self


class ContractTermClaim(BaseModel):
    """One contract-related claim quoted from a document."""

    model_config = ConfigDict(extra="forbid")

    term: TermName
    value: Decimal | None = Field(default=None)
    text: str = Field(min_length=1, max_length=2000)
    locator: DocLocator
    extracted_by: str = Field(default="manual", min_length=1, max_length=64)


class StrategyRuleClaim(BaseModel):
    """A strategy rule quoted from a document (untested until backtested)."""

    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=2000)
    parameters: dict[str, Decimal] = Field(default_factory=dict)
    locator: DocLocator
    extracted_by: str = Field(default="manual", min_length=1, max_length=64)


class FormulaClaim(BaseModel):
    """A formula quoted from a document (no symbolic verification here)."""

    model_config = ConfigDict(extra="forbid")

    formula: str = Field(min_length=1, max_length=500)
    variables: list[str] = Field(default_factory=list, max_length=32)
    locator: DocLocator
    extracted_by: str = Field(default="manual", min_length=1, max_length=64)


class DocumentEvidence(BaseModel):
    """Typed bundle of everything extracted from ONE user document."""

    model_config = ConfigDict(extra="forbid")

    document_id: str = Field(min_length=1, max_length=128)
    document_kind: DocumentKind = "unknown"
    title: str | None = Field(default=None, max_length=200)
    contract_terms: list[ContractTermClaim] = Field(default_factory=list)
    strategy_rules: list[StrategyRuleClaim] = Field(default_factory=list)
    formulae: list[FormulaClaim] = Field(default_factory=list)

    def locator_counts(self) -> dict[str, int]:
        all_claims = list(self.contract_terms) + list(self.strategy_rules) \
            + list(self.formulae)
        return {
            "contract_terms": len(self.contract_terms),
            "strategy_rules": len(self.strategy_rules),
            "formulae": len(self.formulae),
            "all_located": sum(
                1 for claim in all_claims
                if claim.locator is not None
            ),
        }


class TermVerdict(BaseModel):
    model_config = ConfigDict(extra="forbid")

    term: TermName
    claimed: str | None
    authoritative: str | None
    verdict: Literal["match", "mismatch", "unverifiable", "ambiguous"]
    text: str
    locator: DocLocator


class Verification(BaseModel):
    """Result of comparing document claims against authority."""

    model_config = ConfigDict(extra="forbid")

    verdicts: list[TermVerdict]
    matched: list[str]
    mismatched: list[str]
    unverifiable: list[str]
    ambiguous: list[str]
    conflicting: list[str]
    missing_terms: list[str]
    sizing_gate: Literal["permitted", "blocked"]
    blocking_reasons: list[str]
    strategy_rules: list[dict[str, object]]
    formulae: list[dict[str, object]]
    method: str
    guarantees: list[str]


def _authoritative_value(
    term: TermName, spec: InstrumentSpec,
    account_leverage: Decimal | None,
) -> Decimal | None:
    if term == "contract_size":
        return spec.contract_size
    if term == "tick_size":
        return spec.tick_size
    if term == "pip_size":
        return spec.pip_size
    if term == "lot_step":
        return spec.lot_step
    if term == "min_volume":
        return spec.min_volume
    if term == "max_volume":
        return spec.max_volume
    if term == "value_per_pip":
        return spec.value_per_pip(Decimal(1))
    if term == "leverage":
        return account_leverage
    return None  # margin_requirement / other: no authoritative source here


def verify_contract_terms(
    evidence: DocumentEvidence,
    spec: InstrumentSpec,
    *,
    account_leverage: Decimal | None = None,
) -> Verification:
    """Compare every contract-term claim against authoritative metadata.

    The gate opens only when all ``SIZING_CRITICAL_TERMS`` are claimed
    exactly once, consistently, and equal the authoritative values. Any
    mismatch, ambiguity, conflict, missing term or unverifiable critical
    term blocks sizing.
    """
    verdicts: list[TermVerdict] = []
    matched: list[str] = []
    mismatched: list[str] = []
    unverifiable: list[str] = []
    ambiguous: list[str] = []
    blocking: list[str] = []

    claimed_values: dict[str, list[Decimal]] = {}
    for claim in evidence.contract_terms:
        authority = _authoritative_value(
            claim.term, spec, account_leverage
        )
        verdict: Literal["match", "mismatch", "unverifiable", "ambiguous"]
        if claim.value is None:
            verdict = "ambiguous"
            ambiguous.append(claim.term)
            blocking.append(
                f"term '{claim.term}' claimed without a numeric value"
            )
        elif authority is None:
            verdict = "unverifiable"
            unverifiable.append(claim.term)
            if claim.term in SIZING_CRITICAL_TERMS:
                blocking.append(
                    f"term '{claim.term}' has no authoritative source "
                    "to verify against"
                )
        elif claim.value == authority:
            verdict = "match"
            matched.append(claim.term)
        else:
            verdict = "mismatch"
            mismatched.append(claim.term)
            blocking.append(
                f"term '{claim.term}': document says {claim.value}, "
                f"authoritative value is {authority}"
            )
        verdicts.append(TermVerdict(
            term=claim.term,
            claimed=str(claim.value) if claim.value is not None else None,
            authoritative=(
                str(authority) if authority is not None else None
            ),
            verdict=verdict,
            text=claim.text,
            locator=claim.locator,
        ))
        if claim.value is not None:
            claimed_values.setdefault(claim.term, []).append(claim.value)

    conflicting: list[str] = []
    for term, values in claimed_values.items():
        if len(values) > 1 and len(set(values)) > 1:
            conflicting.append(term)
            blocking.append(
                f"conflicting claims for term '{term}': "
                f"{', '.join(str(v) for v in sorted(set(values)))}"
            )

    counts: dict[str, int] = {}
    for claim in evidence.contract_terms:
        counts[claim.term] = counts.get(claim.term, 0) + 1
    missing_terms: list[str] = [
        term for term in SIZING_CRITICAL_TERMS
        if counts.get(term, 0) == 0
    ]
    for term in missing_terms:
        blocking.append(
            f"sizing-critical term '{term}' is not claimed in the document "
            "evidence"
        )

    strategy_rules: list[dict[str, object]] = [
        {
            "text": rule.text,
            "parameters": {
                k: str(v) for k, v in rule.parameters.items()
            },
            "locator": rule.locator.model_dump(mode="json"),
            "extracted_by": rule.extracted_by,
            "status": "untested by this verification: strategy claims "
            "require backtest/forward evidence",
        }
        for rule in evidence.strategy_rules
    ]
    formulae: list[dict[str, object]] = [
        {
            "formula": claim.formula,
            "variables": claim.variables,
            "locator": claim.locator.model_dump(mode="json"),
            "extracted_by": claim.extracted_by,
            "status": "not symbolically verified here: no symbolic math "
            "engine exists in this module and none is faked",
        }
        for claim in evidence.formulae
    ]

    gate: Literal["permitted", "blocked"] = (
        "permitted" if not blocking else "blocked"
    )
    return Verification(
        verdicts=verdicts,
        matched=sorted(set(matched)),
        mismatched=sorted(set(mismatched)),
        unverifiable=sorted(set(unverifiable)),
        ambiguous=sorted(set(ambiguous)),
        conflicting=conflicting,
        missing_terms=missing_terms,
        sizing_gate=gate,
        blocking_reasons=blocking,
        strategy_rules=strategy_rules,
        formulae=formulae,
        method=(
            "deterministic comparison of document claims against the "
            "authoritative InstrumentSpec"
            + (
                " and caller-supplied account leverage"
                if account_leverage is not None else ""
            )
            + "; claims are untrusted evidence"
        ),
        guarantees=list(_GUARANTEES),
    )
