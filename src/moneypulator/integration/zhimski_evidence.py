"""Zhimski evidence adapter — the explicit ``calculations`` translation.

Zhimski's research/quant tools (``research.chart``, ``research.strategy``,
``documents.research`` …) emit their native vocabulary per
``docs/research-workstation-contract.md`` §7:

    observed_facts · calculations · interpretations · hypotheses ·
    missing_inputs

The platform's strict wire schema
(``moneypulator.api.schemas.SpecialistEvidence``) uses
``deterministic_calculations`` for computed results and REJECTS unknown
keys — so his raw evidence can never silently cross the boundary. This
adapter is the one deliberate, clearly named translation point for the
unified candidate:

    calculations  ──►  deterministic_calculations
    observed_facts, interpretations, hypotheses, missing_inputs
                      (same names, copied verbatim)

Everything else about his payload is rejected with an actionable
error listing the accepted keys — no silent drops, no speculative
aliases, no producer changes (his tools keep emitting ``calculations``
forever; this adapter is a consumer-side integration step only).

Quality labelling: his tools only emit evidence after REAL tool
execution, so evidence carrying any ``observed_facts`` or
``calculations`` is ``tool_backed`` by construction; an empty payload
adapts as ``unstructured``. The adapter never invents a ``partial``
label (that is the runtime's derivation for ITS specialists, not
ours to guess here).

``tool_references`` and the risk-guardian ``veto`` fields are NOT part
of his vocabulary and are rejected if present — vetoes belong to the
platform's risk guardian alone.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from pydantic import ValidationError

from ..api.schemas import EVIDENCE_QUALITY_LABELS, SpecialistEvidence

#: Zhimski's documented native evidence vocabulary (his contract since
#: Mission 02; pinned by his ``TestEvidenceVocabulary`` in BOTH
#: directions). Nothing else is accepted by this adapter.
ZHIMSKI_EVIDENCE_KEYS: frozenset[str] = frozenset(
    {
        "observed_facts",
        "calculations",
        "interpretations",
        "hypotheses",
        "missing_inputs",
    }
)


class ZhimskiEvidenceAdapterError(ValueError):
    """Actionable rejection: the payload violates the adapter contract.

    Every message starts with the spec's machine-readable marker
    ``evidence_adapter_rejected`` (spec ``evidence-adapter/1.0`` §2)
    followed by the precise violation list — nothing is coerced.
    """

    def __init__(self, violations: list[str] | str) -> None:
        if isinstance(violations, str):
            violations = [violations]
        super().__init__(
            "evidence_adapter_rejected: " + "; ".join(violations)
        )
        self.violations = list(violations)


def adapt_zhimski_evidence(raw: Mapping[str, Any]) -> SpecialistEvidence:
    """Translate ONE Zhimski-tool evidence payload into the strict schema.

    Implements Zhimski's adapter spec ``evidence-adapter/1.0``
    (``docs/evidence-adapter-spec.md`` on his branch, contract owner):
    field-exact mapping with ``calculations ->
    deterministic_calculations`` as the ONLY rename; fail-closed
    validation (unknown keys, non-list fields, non-string items,
    explicit nulls, empty/whitespace-only items) with the violation
    list; empty lists VALID; lossless verbatim copy (duplicates
    preserved — the source's wording is evidence); no invention of
    platform-owned fields (``tool_references`` come from the caller's
    trace rows; ``quality`` is runtime-derived; ``veto`` belongs to
    the risk guardian).
    """
    if not isinstance(raw, Mapping):
        raise ZhimskiEvidenceAdapterError(
            f"payload must be a JSON object (mapping), got "
            f"{type(raw).__name__}"
        )
    violations: list[str] = []
    unknown = sorted(set(raw) - ZHIMSKI_EVIDENCE_KEYS)
    if unknown:
        violations.append(
            f"unknown keys {unknown} (accepted vocabulary: "
            f"{sorted(ZHIMSKI_EVIDENCE_KEYS)}; the platform's "
            "veto/tool_references fields are not part of Zhimski's "
            "tools - if you need them, this is not a Zhimski payload)"
        )
    # Fail-closed field validation per spec §2/§3: type (list of
    # strings; explicit null is NOT a default), no empty-string items
    # (whitespace-only rejected after trim - an empty observation is
    # meaningless).
    checked: dict[str, list[str]] = {}
    for field in sorted(ZHIMSKI_EVIDENCE_KEYS):
        value = raw.get(field, [])
        if value is None:
            violations.append(
                f"field {field!r} is null (Zhimski's lists are never "
                "null; absent means empty)"
            )
            continue
        if not isinstance(value, list):
            violations.append(
                f"field {field!r} must be a list of strings, got "
                f"{type(value).__name__}"
            )
            continue
        bad_types = [
            i for i, item in enumerate(value) if not isinstance(item, str)
        ]
        if bad_types:
            violations.append(
                f"field {field!r} item(s) {bad_types} are not strings"
            )
            continue
        empty_items = [
            i for i, item in enumerate(value) if not item.strip()
        ]
        if empty_items:
            violations.append(
                f"field {field!r} item(s) {empty_items} are empty or "
                "whitespace-only (an empty observation is meaningless)"
            )
            continue
        checked[field] = list(value)  # verbatim, duplicates preserved
    if violations:
        raise ZhimskiEvidenceAdapterError(violations)
    adapted: dict[str, Any] = {
        "observed_facts": checked.get("observed_facts", []),
        "deterministic_calculations": checked.get("calculations", []),
        "interpretations": checked.get("interpretations", []),
        "hypotheses": checked.get("hypotheses", []),
        "missing_inputs": checked.get("missing_inputs", []),
    }
    adapted["quality"] = (
        "tool_backed"
        if adapted["observed_facts"] or adapted["deterministic_calculations"]
        else "unstructured"
    )
    try:
        return SpecialistEvidence.model_validate(adapted)
    except ValidationError as exc:
        raise ZhimskiEvidenceAdapterError(
            f"Zhimski evidence payload has malformed fields: "
            f"{exc.errors(include_url=False)} (every field must be a list "
            "of strings)"
        ) from exc


__all__ = [
    "ZHIMSKI_EVIDENCE_KEYS",
    "ZhimskiEvidenceAdapterError",
    "adapt_zhimski_evidence",
    "EVIDENCE_QUALITY_LABELS",
]
