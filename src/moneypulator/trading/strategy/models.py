"""Decision and evidence models for strategy evaluation.

The decision itself is deterministic (same candles + parameters -> same
action/levels); wall-clock metadata (evaluation timestamp, data freshness)
is added by the TOOL layer, not here, so determinism is verifiable in tests.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Action = Literal["BUY", "SELL", "WAIT"]
EvidenceStrength = Literal["strong", "moderate", "weak"]

NO_PROBABILITY_NOTE = (
    "no calibrated probability is available: no calibration dataset, methodology "
    "or out-of-sample validation exists for this strategy; evidence strength is "
    "qualitative only"
)


class Evidence(BaseModel):
    """Structured evidence, separated by epistemic class."""

    model_config = ConfigDict(extra="forbid")

    observed_facts: list[str] = Field(default_factory=list)
    calculations: list[str] = Field(default_factory=list)
    interpretations: list[str] = Field(default_factory=list)
    hypotheses: list[str] = Field(default_factory=list)
    missing_inputs: list[str] = Field(default_factory=list)
    conflicting_evidence: list[str] = Field(default_factory=list)
    evidence_strength: EvidenceStrength = "weak"
    evidence_strength_reason: str = ""
    probability: None = Field(
        default=None,
        description="Never populated in this milestone: no calibrated probability "
        "is available (see NO_PROBABILITY_NOTE in tool output).",
    )
    probability_note: str = NO_PROBABILITY_NOTE


class StrategyWindow(BaseModel):
    """Observation window the decision was computed over."""

    model_config = ConfigDict(extra="forbid")

    closed_candles: int
    first_opened_at: str
    last_opened_at: str
    incomplete_last_excluded: bool


class Decision(BaseModel):
    """Complete evaluation result for one strategy on one candle window."""

    model_config = ConfigDict(extra="forbid")

    action: Action
    strategy_kind: str
    strategy_version: str
    regime_assessment: str
    entry: float | None = None
    stop: float | None = None
    target: float | None = None
    parameters: dict[str, float | int] = Field(default_factory=dict)
    window: StrategyWindow
    evidence: Evidence
    limitations: list[str] = Field(default_factory=list)
    invalidation: str = ""
    notes: list[str] = Field(default_factory=list)
    deterministic: bool = True
