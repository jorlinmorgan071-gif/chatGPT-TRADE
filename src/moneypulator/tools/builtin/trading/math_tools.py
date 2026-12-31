"""Deterministic trading-mathematics tools: pip/tick arithmetic, trade
evaluation, statistics, Monte Carlo, Kelly and position sizing.

Permissions: ``tools:invoke`` (pure computation); ``risk.sizing`` stays
percentage-based - Kelly output is informational only and never a sizing
input by default.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from ....errors import InvalidInputError
from ....security.permissions import Permission
from ....trading import stats as statistics
from ....trading import trade_math
from ....trading.instruments import InstrumentSpec
from ....trading.montecarlo import bootstrap_equity, kelly_fraction
from ....trading.risk.sizing import position_size
from ....trading.units import D
from ...types import Tool, ToolContext, ToolStatus
from .common import evaluated_at, require_non_empty, to_float


class InstrumentedInput(BaseModel):
    instrument: InstrumentSpec


class PipsInput(InstrumentedInput):
    price_from: Decimal = Field(gt=0)
    price_to: Decimal = Field(gt=0)
    volume: Decimal | None = Field(default=None, gt=0)


class PipsTool(Tool[PipsInput]):
    name = "math.pips"
    description = (
        "Pip/tick distances and per-pip/per-tick value for an instrument. "
        "Requires full contract metadata (tick size, pip size, contract size, "
        "quote->account conversion) - nothing is assumed."
    )
    input_model = PipsInput
    required_permissions = frozenset({Permission.TOOLS_INVOKE})

    def status(self) -> ToolStatus:
        return ToolStatus.OPERATIONAL

    def invoke(self, payload: PipsInput, ctx: ToolContext) -> dict[str, Any]:
        spec = payload.instrument
        return {
            "symbol": spec.symbol,
            "distance_price": str(payload.price_to - payload.price_from),
            "pips": to_float(spec.pips_between(payload.price_from, payload.price_to)),
            "ticks": to_float(spec.ticks_between(payload.price_from, payload.price_to)),
            "value_per_pip": (
                to_float(spec.value_per_pip(payload.volume))
                if payload.volume is not None else None
            ),
            "value_per_tick": (
                to_float(spec.value_per_tick(payload.volume))
                if payload.volume is not None else None
            ),
            "account_currency": spec.account_currency,
            "evaluated_at": evaluated_at(),
        }


class TradeInput(InstrumentedInput):
    direction: Literal["long", "short"]
    entry: Decimal = Field(gt=0)
    exit_price: Decimal = Field(gt=0)
    volume: Decimal = Field(gt=0)
    stop: Decimal | None = Field(default=None, gt=0)
    target: Decimal | None = Field(default=None, gt=0)
    spread: Decimal = Field(default=Decimal("0"), ge=0)
    commission_per_unit: Decimal = Field(default=Decimal("0"), ge=0)
    swap_per_unit_per_bar: Decimal = Field(default=Decimal("0"))
    nights: int = Field(default=1, ge=0)
    leverage: Decimal | None = Field(default=None, gt=0)


class TradeMathTool(Tool[TradeInput]):
    name = "math.trade"
    description = (
        "Complete single-trade arithmetic: pip/tick distance, risk/reward, "
        "notional, margin, pip value, spread/commission/swap costs, gross and "
        "net P&L in account currency. Deterministic Decimal computation."
    )
    input_model = TradeInput
    required_permissions = frozenset({Permission.TOOLS_INVOKE})

    def status(self) -> ToolStatus:
        return ToolStatus.OPERATIONAL

    def invoke(self, payload: TradeInput, ctx: ToolContext) -> dict[str, Any]:
        spec = payload.instrument
        gross = trade_math.pnl(spec, payload.direction, payload.volume,
                               payload.entry, payload.exit_price)
        costs = {
            "spread": to_float(trade_math.spread_cost(spec, payload.volume, payload.spread)),
            "commission": to_float(trade_math.commission_cost(
                payload.volume, payload.commission_per_unit)),
            "swap": to_float(trade_math.swap_cost(
                payload.volume, payload.nights, payload.swap_per_unit_per_bar)),
        }
        total_costs = sum(D(costs[k]) for k in costs)
        result: dict[str, Any] = {
            "symbol": spec.symbol,
            "direction": payload.direction,
            "pips": to_float(spec.pips_between(payload.entry, payload.exit_price)),
            "pip_value": to_float(spec.value_per_pip(payload.volume)),
            "notional": to_float(trade_math.notional_exposure(
                spec, payload.volume, payload.entry)),
            "gross_pnl": to_float(gross),
            "costs": costs,
            "net_pnl": to_float(gross - total_costs),
            "account_currency": spec.account_currency,
        }
        if payload.leverage is not None:
            result["margin"] = to_float(trade_math.margin_required(
                spec, payload.volume, payload.entry, payload.leverage))
            result["leverage"] = to_float(payload.leverage)
        if payload.stop is not None and payload.target is not None:
            rr = trade_math.risk_reward(payload.entry, payload.stop, payload.target,
                                        payload.direction)
            risk_distance = rr["risk_distance"]
            reward_distance = rr["reward_distance"]
            ratio = rr["ratio"]
            if risk_distance is not None and reward_distance is not None:
                result["risk_reward"] = {
                    "risk_distance": to_float(risk_distance),
                    "reward_distance": to_float(reward_distance),
                    "ratio": None if ratio is None else to_float(ratio),
                }
        result["evaluated_at"] = evaluated_at()
        return result


class StatsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pnl: list[float] = Field(min_length=1, max_length=10_000)
    initial_equity: float | None = Field(default=None, gt=0)
    other_series: list[float] | None = Field(default=None, min_length=2, max_length=10_000)
    periods_per_year: int | None = Field(default=None, ge=1, le=100_000)


class StatsTool(Tool[StatsInput]):
    name = "math.stats"
    description = (
        "Performance statistics over a trade P&L series: win rate, averages, "
        "payoff, expectancy, profit factor, equity curve and max drawdown "
        "(with initial equity), Sharpe/Sortino per trade, variance/correlation "
        "and trend regression. Minimum-sample rules enforced; undefined "
        "measures return null with a reason, never fabricated numbers."
    )
    input_model = StatsInput
    required_permissions = frozenset({Permission.TOOLS_INVOKE})

    def status(self) -> ToolStatus:
        return ToolStatus.OPERATIONAL

    def invoke(self, payload: StatsInput, ctx: ToolContext) -> dict[str, Any]:
        pnls = payload.pnl
        require_non_empty(pnls, "pnl series")
        result: dict[str, Any] = {
            "observations": len(pnls),
            "win_rate": statistics.win_rate(pnls),
            "avg_win": statistics.avg_win(pnls),
            "avg_loss": statistics.avg_loss(pnls),
            "payoff_ratio": statistics.payoff_ratio(pnls),
            "expectancy": statistics.expectancy(pnls),
            "profit_factor": statistics.profit_factor(pnls),
            "profit_factor_note": (
                None if statistics.profit_factor(pnls) is not None
                else "no losing trades - profit factor undefined (infinite)"
            ),
        }
        if len(pnls) >= 2:
            result["variance"] = statistics.variance(pnls)
            result["std_dev"] = statistics.std_dev(pnls)
            regression = statistics.linear_regression(pnls)
            result["regression"] = {
                "slope": regression.slope,
                "intercept": regression.intercept,
                "r_squared": regression.r_squared,
            }
            result["sharpe_per_trade"] = statistics.sharpe_ratio(pnls)
            result["sortino_per_trade"] = statistics.sortino_ratio(pnls)
            result["sharpe_note"] = "per-trade Sharpe (not annualised)"
        else:
            result["descriptive_note"] = "descriptive statistics require >= 2 observations"
        if payload.initial_equity is not None:
            curve = statistics.equity_curve(payload.initial_equity, pnls)
            drawdown = statistics.max_drawdown(curve)
            result["equity_curve"] = curve
            result["max_drawdown"] = {
                "absolute": drawdown.absolute,
                "percentage": drawdown.percentage,
            }
        if payload.other_series is not None:
            if len(payload.other_series) != len(pnls):
                raise InvalidInputError(
                    "other_series must match the pnl series length",
                    details={"expected": len(pnls), "got": len(payload.other_series)},
                )
            result["covariance"] = statistics.covariance(pnls, payload.other_series)
            result["correlation"] = statistics.correlation(pnls, payload.other_series)
        result["evaluated_at"] = evaluated_at()
        return result


class MonteCarloInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    initial_equity: Decimal = Field(gt=0)
    pnl: list[Decimal] = Field(min_length=5, max_length=10_000)
    iterations: int = Field(default=2000, ge=100, le=20_000)
    seed: int = Field(default=7, ge=0, le=2**32 - 1)


class MonteCarloTool(Tool[MonteCarloInput]):
    name = "math.montecarlo"
    description = (
        "Reproducible bootstrap Monte Carlo over a trade P&L series (same seed "
        "=> identical output). Returns terminal-equity and max-drawdown "
        "percentiles with explicit assumptions; a projection, not a measurement."
    )
    input_model = MonteCarloInput
    required_permissions = frozenset({Permission.TOOLS_INVOKE})

    def status(self) -> ToolStatus:
        return ToolStatus.OPERATIONAL

    def invoke(self, payload: MonteCarloInput, ctx: ToolContext) -> dict[str, Any]:
        return bootstrap_equity(
            payload.initial_equity, payload.pnl,
            iterations=payload.iterations, seed=payload.seed,
        )


class KellyInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    win_rate: float = Field(gt=0, lt=1)
    payoff_ratio: float = Field(gt=0)
    cap: float = Field(default=0.25, gt=0, le=1)


class KellyTool(Tool[KellyInput]):
    name = "math.kelly"
    description = (
        "Kelly criterion f* = W - (1-W)/R, capped and fractioned, explicitly "
        "labelled assumption-sensitive. Informational projection only - never "
        "a default sizing instruction (risk.sizing is percentage-based)."
    )
    input_model = KellyInput
    required_permissions = frozenset({Permission.TOOLS_INVOKE})

    def status(self) -> ToolStatus:
        return ToolStatus.OPERATIONAL

    def invoke(self, payload: KellyInput, ctx: ToolContext) -> dict[str, Any]:
        return kelly_fraction(payload.win_rate, payload.payoff_ratio, cap=payload.cap)


class RiskSizingInput(InstrumentedInput):
    equity: Decimal = Field(gt=0)
    risk_pct: Decimal = Field(gt=0, le=1)
    stop_distance: Decimal = Field(gt=0)
    reference_price: Decimal = Field(gt=0)
    leverage: Decimal | None = Field(default=None, gt=0)


class RiskSizingTool(Tool[RiskSizingInput]):
    name = "risk.sizing"
    description = (
        "Deterministic position size from a risk budget. Inputs: full "
        "instrument spec (lot_step/min/max, pip/tick size, quote->account "
        "rate - nothing assumed), equity (account currency), risk_pct "
        "(fraction of equity, 0<r<=1), stop_distance in PRICE units "
        "(same units as the instrument's quotes), optional reference "
        "price and leverage. Units: volume in the instrument's lot units; "
        "risk in account currency. Supported assets: any spec that "
        "validates (forex/metals/indices/equities/crypto). Assumptions: "
        "stop fills exactly at the stop price; the result snaps DOWN to "
        "the lot grid (never rounds up risk). Errors: 422 when the "
        "budget is infeasible below min_volume (minimum viable budget "
        "in details), volume above max_volume is capped and reported, "
        "malformed/missing instrument metadata is rejected with reasons."
    )
    input_model = RiskSizingInput
    required_permissions = frozenset({Permission.TOOLS_INVOKE})

    def status(self) -> ToolStatus:
        return ToolStatus.OPERATIONAL

    def invoke(self, payload: RiskSizingInput, ctx: ToolContext) -> dict[str, Any]:
        result = position_size(
            payload.instrument, payload.equity, payload.risk_pct, payload.stop_distance,
            reference_price=payload.reference_price, leverage=payload.leverage,
        )
        return {
            "symbol": payload.instrument.symbol,
            "volume": str(result.volume),
            "raw_volume": to_float(result.raw_volume),
            "requested_risk": to_float(result.requested_risk),
            "actual_risk": to_float(result.actual_risk),
            "value_per_pip": to_float(result.value_per_pip),
            "account_currency": payload.instrument.account_currency,
            "notes": result.notes,
        }
