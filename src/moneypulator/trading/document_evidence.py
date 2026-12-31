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
- formulae - verified by the REAL deterministic engine in
  ``trading/formula.py`` (safe whitelisted parser + Decimal evaluation
  with authoritative bindings). A formula that does not parse or bind
  stays explicitly unverified; nothing is ever claimed from an LLM
  summary.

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

from .formula import verify_formula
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
    source_sha256: str | None = Field(
        default=None, min_length=64, max_length=64,
        description="hash of the source file the claim was extracted from "
                    "(when known)",
    )
    untrusted: bool = Field(
        default=False,
        description="passage contains prompt-injection-suspect content: "
                    "reported, never obeyed",
    )


class StrategyRuleClaim(BaseModel):
    """A strategy rule quoted from a document (untested until backtested)."""

    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=2000)
    parameters: dict[str, Decimal] = Field(default_factory=dict)
    locator: DocLocator
    extracted_by: str = Field(default="manual", min_length=1, max_length=64)
    source_sha256: str | None = Field(
        default=None, min_length=64, max_length=64)
    untrusted: bool = False


class FormulaClaim(BaseModel):
    """A formula quoted from a document.

    Since Mission 05 the deterministic verification engine
    (``trading/formula.py``) parses and evaluates such claims; a formula
    that does not parse/bind stays explicitly unverified - never faked.
    """

    model_config = ConfigDict(extra="forbid")

    formula: str = Field(min_length=1, max_length=500)
    variables: list[str] = Field(default_factory=list, max_length=32)
    locator: DocLocator
    extracted_by: str = Field(default="manual", min_length=1, max_length=64)
    source_sha256: str | None = Field(
        default=None, min_length=64, max_length=64)
    untrusted: bool = False


class DocumentEvidence(BaseModel):
    """Typed bundle of everything extracted from ONE user document."""

    model_config = ConfigDict(extra="forbid")

    document_id: str = Field(min_length=1, max_length=128)
    document_kind: DocumentKind = "unknown"
    title: str | None = Field(default=None, max_length=200)
    source_sha256: str | None = Field(
        default=None, min_length=64, max_length=64,
        description="hash of the source file (when known - see the additive "
                    "proposal in docs/chart-research-workflow.md)",
    )
    extraction_method: str = Field(
        default="manual", min_length=1, max_length=128,
        description="how the claims were extracted (adapter id or manual)",
    )
    injected_passages: list[str] = Field(
        default_factory=list, max_length=100,
        description="passages containing prompt-injection-suspect content - "
                    "reported for awareness, never obeyed",
    )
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
    formula_verifications: list[dict[str, object]] = Field(
        default_factory=list,
        description="deterministic formula verdicts from "
                    "trading/formula.py (parse + bind + evaluate); never "
                    "from an LLM summary",
    )
    untrusted_claims: list[str] = Field(
        default_factory=list,
        description="claims whose passages contain prompt-injection-suspect "
                    "content - reported, never obeyed",
    )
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

    # Formula verification: a REAL deterministic engine (trading/formula.py):
    # parse into the whitelisted grammar, bind identifiers to authoritative
    # spec values (plus caller bindings), evaluate in Decimal. An
    # unparseable or unbindable formula stays explicitly unverified - never
    # claimed from an LLM summary.
    bindings = _formula_bindings(spec, account_leverage)
    authorities: dict[str, Decimal] = {
        "value_per_pip (1 lot)": spec.value_per_pip(Decimal(1)),
        "value_per_tick (1 lot)": spec.value_per_tick(Decimal(1)),
        "contract_size": spec.contract_size,
        "tick_size": spec.tick_size,
        "pip_size": spec.pip_size,
        "lot_step": spec.lot_step,
        "min_volume": spec.min_volume,
        "max_volume": spec.max_volume,
    }
    formula_verifications: list[dict[str, object]] = []
    formulae: list[dict[str, object]] = []
    for formula_claim in evidence.formulae:
        result = verify_formula(
            formula_claim.formula, bindings, authorities=authorities
        )
        record: dict[str, object] = {
            "formula": formula_claim.formula,
            "verdict": result.verdict,
            "computed": str(result.computed) if result.computed is not None
                        else None,
            "variables": result.variables,
            "unbound": result.unbound,
            "matched_authority": result.matched_authority,
            "note": result.note,
            "locator": formula_claim.locator.model_dump(mode="json"),
        }
        formula_verifications.append(record)
        formulae.append({
            "formula": formula_claim.formula,
            "variables": formula_claim.variables,
            "locator": formula_claim.locator.model_dump(mode="json"),
            "extracted_by": formula_claim.extracted_by,
            "status": f"verdict: {result.verdict}"
                      + (f" (matches authoritative '{result.matched_authority}')"
                         if result.matched_authority else ""),
            "untrusted": formula_claim.untrusted,
        })

    untrusted_claims: list[str] = [
        f"{claim.__class__.__name__} at "
        f"{claim.locator.model_dump(mode='json')}"
        for claims_group in (
            evidence.contract_terms, evidence.strategy_rules,
            evidence.formulae,
        )
        for claim in claims_group if claim.untrusted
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
        formula_verifications=formula_verifications,
        untrusted_claims=untrusted_claims,
        method=(
            "deterministic comparison of document claims against the "
            "authoritative InstrumentSpec"
            + (
                " and caller-supplied account leverage"
                if account_leverage is not None else ""
            )
            + "; formula verification is a deterministic parse+bind+evaluate "
              "engine (never an LLM summary); claims are untrusted evidence"
        ),
        guarantees=list(_GUARANTEES),
    )


def _formula_bindings(
    spec: InstrumentSpec, account_leverage: Decimal | None,
) -> dict[str, Decimal]:
    """Authoritative variable bindings for formula evaluation."""
    return {
        "contract_size": spec.contract_size,
        "tick_size": spec.tick_size,
        "pip_size": spec.pip_size,
        "lot_step": spec.lot_step,
        "min_volume": spec.min_volume,
        "max_volume": spec.max_volume,
        "volume": Decimal(1),
        "lot": Decimal(1),
        "leverage": account_leverage if account_leverage is not None
                    else Decimal(1),
        "rate": spec.conversion_to_account(),
        "value_per_pip": spec.value_per_pip(Decimal(1)),
        "value_per_tick": spec.value_per_tick(Decimal(1)),
    }
