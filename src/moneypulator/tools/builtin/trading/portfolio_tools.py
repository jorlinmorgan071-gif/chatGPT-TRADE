"""Portfolio quant analysis tool (Zhimski, Mission 04).

``portfolio.analyze`` runs the deterministic portfolio calculations
(exposure, concentration, aggregate/correlation-adjusted risk, margin
utilisation, daily loss, drawdown) over CALLER-SUPPLIED positions.
It measures and explains; it never gates orders (Eurelia's RiskGuardian)
and never fabricates contract metadata.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from ....errors import InvalidInputError
from ....security.permissions import Permission
from ....trading.portfolio import (
    PortfolioPosition,
    aggregate_risk,
    daily_loss_status,
    drawdown_status,
    margin_utilization,
    portfolio_exposure,
)
from ...types import Tool, ToolContext, ToolStatus
from .common import evaluated_at


class PortfolioAnalyzeInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    positions: list[dict[str, Any]] = Field(
        min_length=1, max_length=50,
        description="one entry per position: instrument (full InstrumentSpec "
                    "dict), direction, volume, entry_price, optional "
                    "current_price/stop_price/leverage",
    )
    equity: Decimal = Field(gt=0)
    correlations: dict[str, dict[str, float]] | None = Field(
        default=None,
        description="optional caller-supplied correlation assumptions "
                    "per instrument pair (reported as assumptions, never "
                    "measurements)",
    )
    daily_pnls: list[Decimal] = Field(default_factory=list, max_length=1000)
    daily_loss_limit: Decimal | None = Field(default=None, gt=0)
    equity_curve: list[float] | None = Field(
        default=None, min_length=2, max_length=10_000,
    )


class PortfolioAnalyzeTool(Tool[PortfolioAnalyzeInput]):
    name = "portfolio.analyze"
    description = (
        "Deterministic portfolio quant: notional exposure, per-instrument and "
        "per-currency concentration, aggregate stop risk (optionally "
        "correlation-adjusted under CALLER-SUPPLIED assumptions), margin "
        "utilisation vs equity, daily-loss status and drawdown. Analysis "
        "only - order gating is the RiskGuardian's job, not this tool's."
    )
    input_model = PortfolioAnalyzeInput
    required_permissions = frozenset({Permission.TOOLS_INVOKE})

    def status(self) -> ToolStatus:
        return ToolStatus.OPERATIONAL

    def invoke(self, payload: PortfolioAnalyzeInput, ctx: ToolContext) -> dict[str, Any]:
        positions: list[PortfolioPosition] = []
        for index, raw in enumerate(payload.positions):
            try:
                positions.append(PortfolioPosition.model_validate(raw))
            except Exception as exc:
                raise InvalidInputError(
                    f"position {index} invalid: {exc}",
                ) from exc

        result: dict[str, Any] = {
            "exposure": portfolio_exposure(positions),
            "risk": aggregate_risk(positions, payload.correlations),
            "margin": margin_utilization(positions, payload.equity),
            "position_count": len(positions),
            "evaluated_at": evaluated_at(),
        }
        if payload.daily_loss_limit is not None:
            result["daily_loss"] = daily_loss_status(
                payload.daily_pnls or [], limit=payload.daily_loss_limit
            )
        elif payload.daily_pnls:
            raise InvalidInputError(
                "daily_pnls supplied without daily_loss_limit; the limit is "
                "required to judge breach"
            )
        if payload.equity_curve is not None:
            result["drawdown"] = drawdown_status(payload.equity_curve)
        return result
