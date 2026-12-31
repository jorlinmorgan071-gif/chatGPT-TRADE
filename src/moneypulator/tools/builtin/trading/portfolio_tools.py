"""Portfolio quant analysis tool (Zhimski, Mission 04 + 05 §4).

``portfolio.analyze`` runs the deterministic portfolio calculations
(exposure, concentration, currency exposure, aggregate/correlation-adjusted
risk, margin utilisation, daily loss, drawdown, risk summary) over
CALLER-SUPPLIED positions. It measures and explains; it never gates orders
(Eurelia's RiskGuardian) and never fabricates contract metadata.
Correlations arrive as LABELLED inputs (source/window/method per pair);
unlabelled correlations are rejected - the directive forbids fabricated
or unlabelled correlation values.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from ....errors import InvalidInputError
from ....security.permissions import Permission
from ....trading.portfolio import (
    CorrelationInput,
    PortfolioPosition,
    aggregate_risk,
    aggregate_risk_labelled,
    currency_exposure,
    daily_loss_status,
    drawdown_status,
    margin_utilization,
    portfolio_exposure,
    risk_summary,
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
    correlation_inputs: list[dict[str, Any]] | None = Field(
        default=None, max_length=200,
        description="LABELLED pairwise correlations: symbol_a, symbol_b, rho, "
                    "source, window, method (e.g. 'pearson-returns', "
                    "'90d of 1h returns'). Correlations without "
                    "source/window/method are rejected.",
    )
    rates: dict[str, Decimal | float] | None = Field(
        default=None, max_length=32,
        description="optional per-currency conversion rates to the account "
                    "currency for the currency-exposure view (caller-"
                    "supplied, labelled as inputs)",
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
        "per-currency concentration, instrument-aware CURRENCY exposure "
        "(base/quote legs decomposed per position, native units per "
        "currency, optional caller-supplied rates for the account view), "
        "aggregate stop risk (correlation-adjusted under LABELLED "
        "caller-supplied assumptions with source/window/method), margin "
        "utilisation vs equity, daily-loss status, drawdown and the "
        "deterministic risk-summary schema (risk-summary/1.0) for the "
        "risk guardian / server-side risk enforcement. Analysis only - "
        "order gating is the RiskGuardian's job, not this tool's. Inputs: "
        "positions with FULL instrument specs (incomplete specs are "
        "rejected with reasons), equity, optional labelled correlations, "
        "rates, daily P&L list with its limit, equity curve. Errors: 422 "
        "invalid positions/correlations, unlabelled correlations, daily "
        "P&L without limit."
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

        correlations: list[CorrelationInput] | None = None
        if payload.correlation_inputs is not None:
            correlations = []
            for index, raw in enumerate(payload.correlation_inputs):
                try:
                    correlations.append(CorrelationInput.model_validate(raw))
                except Exception as exc:
                    raise InvalidInputError(
                        f"correlation input {index} invalid (labelled "
                        f"source/window/method are REQUIRED): {exc}",
                    ) from exc

        result: dict[str, Any] = {
            "exposure": portfolio_exposure(positions),
            "currency_exposure": currency_exposure(
                positions, rates=payload.rates
            ),
            "risk": (
                aggregate_risk_labelled(positions, correlations)
                if correlations is not None
                else aggregate_risk(positions)
            ),
            "margin": margin_utilization(positions, payload.equity),
            "position_count": len(positions),
            "risk_summary": risk_summary(
                positions,
                equity=payload.equity,
                daily_pnls=payload.daily_pnls or None,
                daily_loss_limit=payload.daily_loss_limit,
                equity_curve=payload.equity_curve,
                correlation_inputs=correlations,
                rates=payload.rates,
            ),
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
