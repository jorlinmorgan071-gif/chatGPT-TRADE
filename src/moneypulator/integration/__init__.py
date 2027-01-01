"""Integration adapters for the UNIFIED CANDIDATE (Mission 10 · R8).

This package exists for ONE purpose: the explicitly documented,
clearly named translation of a PEER's native evidence vocabulary into
the platform's strict wire schema at the unified-candidate boundary.
It is deliberately NOT wired into any live path on this branch —
Zhimski's tools are not registered here, so there is no live input to
adapt. It is a real, fully tested translation library (not a stub):
the unified candidate's integration step imports it where
``research.chart``-style evidence flows into the platform's
``SpecialistOut`` surface.

The no-global-alias rule (blocker register B8, canonical rule in
``docs/contract-catalogue.md``): producers keep their native field
names; consumers read per-catalogue-row; the ONLY translation is this
clearly named adapter, under the lead's explicit integration decision.
"""

from .zhimski_evidence import (
    ZHIMSKI_EVIDENCE_KEYS,
    ZhimskiEvidenceAdapterError,
    adapt_zhimski_evidence,
)

__all__ = [
    "ZHIMSKI_EVIDENCE_KEYS",
    "ZhimskiEvidenceAdapterError",
    "adapt_zhimski_evidence",
]
