"""Strategy and backtest tools: catalogue, evaluation, registration and
time-ordered backtesting with optional persistence.

``strategy.register`` and metric persistence inside ``backtest.run`` write to
the platform's existing ``strategies`` / ``performance_metrics`` tables with
user isolation from ``ctx.user_id`` (never from the payload). No new tables
or migrations were needed.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from ....common import new_id, utcnow
from ....db.models import PerformanceMetric, Strategy
from ....errors import ForbiddenError, NotFoundError
from ....security.permissions import Permission
from ....trading.backtest.costs import CostModel
from ....trading.backtest.engine import BacktestConfig, run_backtest
from ....trading.backtest.validation import (
    run_sensitivity,
    run_split_validation,
    run_walk_forward,
)
from ....trading.instruments import InstrumentSpec
from ....trading.strategy.catalog import get_definition, list_definitions
from ....trading.strategy.engine import evaluate_strategy
from ....trading.ta.ohlcv import Candle
from ...types import Tool, ToolContext, ToolStatus
from .common import closed_candles, evaluated_at, series_from


class NoInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class StrategyListTool(Tool[NoInput]):
    name = "strategy.list"
    description = (
        "Catalogue of versioned baseline strategies with regime fit, data "
        "requirements, validated parameter specs, cost assumptions and "
        "evaluation criteria."
    )
    input_model = NoInput
    required_permissions = frozenset({Permission.TOOLS_INVOKE})

    def status(self) -> ToolStatus:
        return ToolStatus.OPERATIONAL

    def invoke(self, payload: NoInput, ctx: ToolContext) -> dict[str, Any]:
        strategies = list_definitions()
        return {
            "count": len(strategies),
            "strategies": strategies,
            "note": "strategy choice must respect regime fit and data quality",
        }


class EvaluateInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: str
    candles: list[Candle] = Field(min_length=2, max_length=2000)
    params: dict[str, float | int] | None = None
    symbol: str | None = Field(default=None, max_length=32)
    timeframe: str = Field(default="unspecified", max_length=16)


class StrategyEvaluateTool(Tool[EvaluateInput]):
    name = "strategy.evaluate"
    description = (
        "Evaluate one catalog strategy over caller-supplied candles. "
        "Inputs: kind (see strategy.list for the six catalog kinds and "
        "versions), candles (validated OHLCV), full instrument spec, "
        "optional parameter overrides (bounds-checked), freshness "
        "requirements for persisted data. Units: prices in quote units; "
        "window covers all supplied closed candles (>=65 for most "
        "strategies). Supported assets: any validated spec; timeframe: "
        "any - one per call. Assumptions: decisions are causal (no "
        "look-ahead; mutation-tested); volume-dependent strategies WAIT "
        "honestly without volume evidence; NO calibrated probabilities - "
        "strength is qualitative evidence grading. Errors: 422 unknown "
        "kind (catalog listed), invalid candles/spec, out-of-bounds "
        "parameters, stale persisted data. Returns BUY/SELL/WAIT with "
        "separated evidence (facts, calculations, interpretations, "
        "hypotheses, conflicts, missing inputs)."
    )
    input_model = EvaluateInput
    required_permissions = frozenset({Permission.TOOLS_INVOKE})

    def status(self) -> ToolStatus:
        return ToolStatus.OPERATIONAL

    def invoke(self, payload: EvaluateInput, ctx: ToolContext) -> dict[str, Any]:
        definition = get_definition(payload.kind)  # unknown kind -> 422
        series = series_from(payload.candles)
        decision = evaluate_strategy(payload.kind, series, payload.params)
        return {
            "decision": decision.model_dump(),
            "symbol": payload.symbol,
            "timeframe": payload.timeframe,
            "catalog_version": definition.version,
            "evaluated_at": evaluated_at(),
            "source": "caller-supplied candles (no provider configured)",
            "freshness": self._freshness(payload),
            "deterministic": True,
        }

    @staticmethod
    def _freshness(payload: EvaluateInput) -> dict[str, object]:
        """Data age of the decision window's last closed candle (honesty)."""
        from ....common import utcnow
        from .common import closed_candles
        series = series_from(payload.candles)
        last = closed_candles(series)[-1]
        age_seconds = (utcnow() - last.opened_at).total_seconds()
        return {
            "last_closed_candle_opened_at": last.opened_at.isoformat(),
            "age_seconds": age_seconds,
            "source_type": "caller-supplied",
            "note": (
                "age of the last closed candle at evaluation time; callers "
                "must judge fitness for their timeframe"
            ),
        }


class RegisterInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=128)
    kind: str
    description: str = Field(default="", max_length=2000)
    parameters: dict[str, float | int] | None = None
    status: str = Field(default="draft", pattern="^(draft|active|archived)$")


class StrategyRegisterTool(Tool[RegisterInput]):
    name = "strategy.register"
    description = (
        "Persist a strategy definition (catalog kind + validated parameters) "
        "for the CALLING user in the platform strategies table. Requires the "
        "demo:trade permission tier."
    )
    input_model = RegisterInput
    required_permissions = frozenset({Permission.TOOLS_INVOKE, Permission.DEMO_TRADE})

    def status(self) -> ToolStatus:
        return ToolStatus.OPERATIONAL

    def invoke(self, payload: RegisterInput, ctx: ToolContext) -> dict[str, Any]:
        if ctx.user_id is None:
            raise ForbiddenError("strategy.register requires an authenticated user")
        definition = get_definition(payload.kind)  # unknown kind -> 422
        merged = definition.merged_parameters(payload.parameters)
        row = Strategy(
            id=new_id("str"),
            user_id=ctx.user_id,
            name=payload.name,
            description=payload.description,
            kind=payload.kind,
            parameters=merged,
            status=payload.status,
            evidence={
                "catalog_version": definition.version,
                "registered_via": "strategy.register",
                "parameters_validated": True,
            },
        )
        ctx.db.add(row)
        ctx.db.flush()
        return {
            "strategy_id": row.id,
            "name": row.name,
            "kind": row.kind,
            "status": row.status,
            "parameters": merged,
            "catalog_version": definition.version,
            "user_id": ctx.user_id,
        }


class BacktestInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: str
    candles: list[Candle] = Field(min_length=2, max_length=600)
    instrument: InstrumentSpec
    params: dict[str, float | int] | None = None
    initial_equity: Decimal = Field(default=Decimal("10000"), gt=0)
    risk_pct: Decimal = Field(default=Decimal("0.01"), gt=0, le=1)
    costs: CostModel = Field(default_factory=CostModel)
    walk_forward_folds: int | None = Field(default=None, ge=2, le=5)
    param_sweep: list[dict[str, float | int]] | None = Field(
        default=None, min_length=1, max_length=5)
    split_validation: bool = Field(default=False)
    strategy_id: str | None = Field(default=None, max_length=44)
    fast_path: bool = Field(
        default=True,
        description="precompute structure once (bit-identical to the reference "
                    "path, parity-tested); False runs the reference O(n^2) path")


class BacktestRunTool(Tool[BacktestInput]):
    name = "backtest.run"
    description = (
        "Time-ordered, look-ahead-free backtest of a catalog strategy. "
        "Inputs: kind, candles (2-600), full instrument spec, params, "
        "initial_equity (account currency), risk_pct (fraction), cost "
        "model (spread/slippage in price units, commission/swap), "
        "optional walk-forward folds (2-5), parameter sweep, IS/OOS "
        "split, strategy row id. Units: P&L/equity in account currency; "
        "prices in quote units; volume in lot units. Supported assets: "
        "any validated spec; timeframe: any - one per call. Assumptions: "
        "market-on-close entries fill at next-bar open; stop-first "
        "pessimism when one bar touches stop and target; costs applied "
        "per side; fast path is bit-identical to the reference path "
        "(parity-tested). Errors: 422 invalid candles/spec/kind/params. "
        "Outputs: per-trade records, rejected orders, metrics (win rate, "
        "expectancy, profit factor, drawdown, drawdown duration, "
        "exposure, trade distribution), buy-and-hold benchmark."
    )
    input_model = BacktestInput
    required_permissions = frozenset({Permission.TOOLS_INVOKE, Permission.DEMO_TRADE})
    timeout_seconds = 120.0

    def status(self) -> ToolStatus:
        return ToolStatus.OPERATIONAL

    def invoke(self, payload: BacktestInput, ctx: ToolContext) -> dict[str, Any]:
        definition = get_definition(payload.kind)  # unknown kind -> 422
        series = series_from(payload.candles)
        config = BacktestConfig(
            instrument=payload.instrument,
            strategy_kind=payload.kind,
            strategy_overrides=payload.params,
            initial_equity=payload.initial_equity,
            risk_pct=payload.risk_pct,
            costs=payload.costs,
            data_source="caller-supplied candles (no provider configured)",
            fast_path=payload.fast_path,
        )
        result = run_backtest(series, config)
        result["catalog_version"] = definition.version

        if payload.walk_forward_folds is not None:
            result["walk_forward"] = run_walk_forward(
                series, config, folds=payload.walk_forward_folds
            )
        if payload.param_sweep is not None:
            result["sensitivity"] = run_sensitivity(series, config, payload.param_sweep)
        if payload.split_validation:
            result["split_validation"] = run_split_validation(series, config)

        if payload.strategy_id is not None:
            result["persisted"] = self._persist(payload, ctx, result)
        return result

    def _persist(self, payload: BacktestInput, ctx: ToolContext,
                 result: dict[str, Any]) -> dict[str, Any]:
        if ctx.user_id is None:
            raise ForbiddenError("backtest.run persistence requires an authenticated user")
        row = ctx.db.get(Strategy, payload.strategy_id)
        if row is None or row.user_id != ctx.user_id:
            raise NotFoundError("strategy not found")
        closed = closed_candles(series_from(payload.candles))
        metrics = result.get("metrics", {})
        written: list[str] = []
        for name, value, unit in (
            ("win_rate", metrics.get("win_rate"), "ratio"),
            ("expectancy", metrics.get("expectancy"), "account_currency"),
            ("profit_factor", metrics.get("profit_factor"), "ratio"),
            ("max_drawdown_pct", metrics.get("max_drawdown_pct"), "ratio"),
            ("sharpe_per_trade", metrics.get("sharpe_per_trade"), "ratio"),
        ):
            if value is None:
                continue
            ctx.db.add(PerformanceMetric(
                id=new_id("pmx"),
                user_id=ctx.user_id,
                metric_name=name,
                period_start=closed[0].opened_at,
                period_end=closed[-1].opened_at,
                value=value,
                unit=unit,
                source="zhimski:backtest.run",
                computed_at=utcnow(),
            ))
            written.append(name)
        evidence = dict(row.evidence or {})
        evidence["last_backtest"] = {
            "run_at": utcnow().isoformat(timespec="seconds"),
            "catalog_version": result.get("catalog_version"),
            "trade_count": result.get("trade_count"),
            "final_equity": result.get("final_equity"),
            "initial_equity": result.get("initial_equity"),
            "metrics": metrics,
            "costs": {
                "spread": str(payload.costs.spread),
                "slippage": str(payload.costs.slippage),
                "commission_per_unit": str(payload.costs.commission_per_unit),
                "swap_per_unit_per_bar": str(payload.costs.swap_per_unit_per_bar),
            },
            "data_source": result.get("data_source"),
        }
        row.evidence = evidence
        ctx.db.flush()
        return {
            "strategy_id": row.id,
            "metrics_written": written,
            "evidence_updated": True,
        }
