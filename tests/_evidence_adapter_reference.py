"""TEST-ONLY reference implementation of the evidence adapter
(docs/evidence-adapter-spec.md, version evidence-adapter/1.0).

This is the SPEC's executable form: the function the unified
candidate's production adapter must satisfy, used by
tests/test_evidence_adapter_m10.py to pin round-trip semantics, field
mapping and fail-closed validation. It lives in tests/ (clearly a
reference double for the future integration adapter) — nothing in
src/ is aliased or renamed.
"""

from __future__ import annotations

from typing import Any

ADAPTER_VERSION = "evidence-adapter/1.0"

#: Zhimski domain field -> Lin SpecialistEvidence field.
#: The ONLY rename: calculations -> deterministic_calculations.
_FIELD_MAP = {
    "observed_facts": "observed_facts",
    "calculations": "deterministic_calculations",
    "interpretations": "interpretations",
    "hypotheses": "hypotheses",
    "missing_inputs": "missing_inputs",
}

#: Platform-owned fields the adapter must NEVER fabricate.
_FORBIDDEN_OUTPUT_FIELDS = (
    "quality", "veto", "veto_reason", "tool_references",
)


class EvidenceAdapterError(ValueError):
    """Fail-closed rejection with the precise violations named."""

    def __init__(self, violations: list[str]) -> None:
        super().__init__(
            "evidence_adapter_rejected: " + "; ".join(violations)
        )
        self.violations = violations


def adapt_zhimski_evidence(payload: dict[str, Any]) -> dict[str, Any]:
    """Adapt one Zhimski tool's evidence object to Lin's specialist
    vocabulary per evidence-adapter/1.0.

    Verbatim copy of every item (no merging, no re-formatting, no
    invention); unknown input fields, null lists, non-string or empty
    items fail closed with the violation list.
    """
    if not isinstance(payload, dict):
        raise EvidenceAdapterError(["payload must be an object"])

    violations: list[str] = []

    known = set(_FIELD_MAP) | {"tool", "trace_id", "evaluated_at"}
    unknown = sorted(set(payload) - known)
    if unknown:
        violations.append(
            f"unknown field(s) in Zhimski evidence: {', '.join(unknown)} "
            "(fail closed - no silent dropping)"
        )

    adapted: dict[str, Any] = {}
    for source_field, target_field in _FIELD_MAP.items():
        if source_field not in payload:
            violations.append(
                f"missing required field: {source_field}"
            )
            continue
        items = payload[source_field]
        if items is None:
            violations.append(
                f"{source_field} is null: Zhimski evidence lists are "
                "never null (fail closed)"
            )
            continue
        if not isinstance(items, list):
            violations.append(
                f"{source_field} must be a list, got {type(items).__name__}"
            )
            continue
        cleaned: list[str] = []
        for item in items:
            if not isinstance(item, str):
                violations.append(
                    f"non-string item in {source_field}: {item!r}"
                )
                continue
            stripped = item.strip()
            if not stripped:
                violations.append(
                    f"empty (or whitespace-only) item in {source_field}"
                )
                continue
            cleaned.append(item)   # verbatim: original, not the stripped copy
        adapted[target_field] = cleaned

    if violations:
        raise EvidenceAdapterError(violations)

    # Source identifiers passed through unchanged (never synthesized).
    if "tool" in payload:
        adapted["source_tool"] = str(payload["tool"])
    if "trace_id" in payload:
        adapted["source_trace_id"] = str(payload["trace_id"])
    adapted["adapter_version"] = ADAPTER_VERSION

    # Guard: never fabricate platform-owned fields.
    for forbidden in _FORBIDDEN_OUTPUT_FIELDS:
        assert forbidden not in adapted
    return adapted
