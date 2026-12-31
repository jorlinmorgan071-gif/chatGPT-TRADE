"""Forward-observation tools: record, evaluate, aggregate, export.

Permissions: ``forward.observe`` and ``forward.evaluate`` write user-scoped
records (tools:invoke + demo:trade, consistent with the strategy tier);
``forward.stats`` and ``forward.export`` are reads (tools:invoke).

Data honesty: observations used for evaluation come from the platform's
persisted market observations (Eurelia's normalized store) or from
caller-supplied candles for deterministic testing - every record carries its
data source, and WAIT abstentions are never counted as trades.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from ....common import utcnow
from ....errors import InvalidInputError
from ....market_data.contracts import Timeframe
from ....security.permissions import Permission
from ....trading.forward.evaluation import (
    default_observation_loader,
    evaluate_forward_decision,
    evaluate_pending,
    evaluation_view,
)
from ....trading.forward.recording import (
    decision_view,
    list_forward_decisions,
    record_forward_decision,
)
from ....trading.forward.stats import forward_stats
from ....trading.strategy.engine import evaluate_strategy
from ....trading.ta.ohlcv import Candle
from ...types import Tool, ToolContext, ToolStatus
from .common import evaluated_at, series_from

_SOURCE = "caller-supplied candles (no provider configured)"


class ForwardObserveInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: str
    candles: list[Candle] = Field(min_length=2, max_length=2000)
    params: dict[str, float | int] | None = None
    instrument: str = Field(min_length=1, max_length=32)
    timeframe: Timeframe
    horizon_bars: int = Field(default=20, ge=1, le=500)


class ForwardObserveTool(Tool[ForwardObserveInput]):
    name = "forward.observe"
    description = (
        "Evaluate a catalog strategy over caller-supplied candles and "
        "pre-register the decision as an IMMUTABLE forward record (entry, "
        "invalidation, target, horizon, evaluation rules, evidence) before "
        "future candles exist. The record is the honesty contract: later "
        "evaluation uses only observations after the decision time."
    )
    input_model = ForwardObserveInput
    required_permissions = frozenset({Permission.TOOLS_INVOKE, Permission.DEMO_TRADE})

    def status(self) -> ToolStatus:
        return ToolStatus.OPERATIONAL

    def invoke(self, payload: ForwardObserveInput, ctx: ToolContext) -> dict[str, Any]:
        if ctx.user_id is None:
            raise InvalidInputError("forward.observe requires an authenticated user")
        series = series_from(payload.candles)
        decision = evaluate_strategy(payload.kind, series, payload.params)
        row = record_forward_decision(
            ctx.db,
            user_id=ctx.user_id,
            decision=decision,
            series=series,
            instrument=payload.instrument,
            timeframe=str(payload.timeframe.value),
            timeframe_seconds=payload.timeframe.seconds,
            horizon_bars=payload.horizon_bars,
            data_source=_SOURCE,
        )
        return {
            "decision_id": row.id,
            "record": decision_view(row, evaluated=False),
            "decision": decision.model_dump(),
            "note": (
                "decision frozen before future candles are known; evaluate at "
                "the horizon with forward.evaluate"
            ),
            "recorded_at": evaluated_at(),
        }


class ForwardEvaluateInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision_id: str | None = Field(default=None, min_length=8, max_length=44)
    limit: int = Field(default=50, ge=1, le=500)


class ForwardEvaluateTool(Tool[ForwardEvaluateInput]):
    name = "forward.evaluate"
    description = (
        "Evaluate pre-registered forward decisions at their horizons against "
        "the platform's PERSISTED market observations (only observations "
        "strictly after each decision time, within its horizon). Idempotent: "
        "a repeated tick cannot double-evaluate a decision. Outcomes: "
        "target_hit / invalidated / neither / unevaluable; WAIT decisions "
        "are evaluated as abstentions, never as trades."
    )
    input_model = ForwardEvaluateInput
    required_permissions = frozenset({Permission.TOOLS_INVOKE, Permission.DEMO_TRADE})

    def status(self) -> ToolStatus:
        return ToolStatus.OPERATIONAL

    def invoke(self, payload: ForwardEvaluateInput, ctx: ToolContext) -> dict[str, Any]:
        if ctx.user_id is None:
            raise InvalidInputError("forward.evaluate requires an authenticated user")
        if payload.decision_id is not None:
            results = [
                evaluate_forward_decision(
                    ctx.db, user_id=ctx.user_id, decision_id=payload.decision_id,
                    loader=default_observation_loader,
                )
            ]
        else:
            results = evaluate_pending(
                ctx.db, user_id=ctx.user_id, limit=payload.limit,
                loader=default_observation_loader,
            )
        evaluated = sum(1 for r in results if not r.get("already_evaluated"))
        return {
            "results": results,
            "evaluated_now": evaluated,
            "already_evaluated": len(results) - evaluated,
            "data_source": "platform persisted market observations (Eurelia seam)",
            "evaluated_at": evaluated_at(),
        }


class ForwardStatsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    group_by: str = Field(default="strategy", pattern="^(strategy|instrument|timeframe|regime)$")
    instrument: str | None = Field(default=None, max_length=32)
    timeframe: str | None = Field(default=None, max_length=16)


class ForwardStatsTool(Tool[ForwardStatsInput]):
    name = "forward.stats"
    description = (
        "Forward-evaluation statistics by strategy/version, instrument, "
        "timeframe or regime: outcome counts, raw hit rate with a Wilson 95% "
        "interval, small-sample warnings, MFE/MAE summaries. Explicit "
        "disclaimer: hit rate is a raw sample proportion, not a calibrated "
        "probability; WAIT abstentions are tracked separately from trades."
    )
    input_model = ForwardStatsInput
    required_permissions = frozenset({Permission.TOOLS_INVOKE})

    def status(self) -> ToolStatus:
        return ToolStatus.OPERATIONAL

    def invoke(self, payload: ForwardStatsInput, ctx: ToolContext) -> dict[str, Any]:
        if ctx.user_id is None:
            raise InvalidInputError("forward.stats requires an authenticated user")
        return forward_stats(
            ctx.db,
            user_id=ctx.user_id,
            group_by=payload.group_by,
            instrument=payload.instrument,
            timeframe=payload.timeframe,
        )


class ForwardExportInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    instrument: str | None = Field(default=None, max_length=32)
    timeframe: str | None = Field(default=None, max_length=16)
    strategy_kind: str | None = Field(default=None, max_length=64)
    limit: int = Field(default=100, ge=1, le=500)


class ForwardExportTool(Tool[ForwardExportInput]):
    name = "forward.export"
    description = (
        "Auditable export of the caller's forward decisions with their "
        "evaluations: every immutable record (levels, horizon, rules, "
        "evidence, data source) and its outcome row (observations used, "
        "excursions, elapsed bars/time)."
    )
    input_model = ForwardExportInput
    required_permissions = frozenset({Permission.TOOLS_INVOKE})

    def status(self) -> ToolStatus:
        return ToolStatus.OPERATIONAL

    def invoke(self, payload: ForwardExportInput, ctx: ToolContext) -> dict[str, Any]:
        if ctx.user_id is None:
            raise InvalidInputError("forward.export requires an authenticated user")
        from sqlalchemy import select

        from ....db.models import ForwardEvaluationRow

        rows = list_forward_decisions(
            ctx.db,
            user_id=ctx.user_id,
            instrument=payload.instrument,
            timeframe=payload.timeframe,
            strategy_kind=payload.strategy_kind,
            limit=payload.limit,
        )
        evaluations = {
            row.decision_id: row
            for row in ctx.db.scalars(
                select(ForwardEvaluationRow).where(
                    ForwardEvaluationRow.user_id == ctx.user_id
                )
            )
        }
        records = []
        for row in rows:
            evaluation = evaluations.get(row.id)
            records.append({
                "decision": decision_view(row, evaluated=evaluation is not None),
                "evaluation": (
                    evaluation_view(evaluation) if evaluation is not None else None
                ),
            })
        return {
            "count": len(records),
            "records": records,
            "exported_at": utcnow().isoformat(timespec="seconds"),
        }


def register_forward_tools(registry: Any) -> None:
    for tool in (ForwardObserveTool(), ForwardEvaluateTool(),
                 ForwardStatsTool(), ForwardExportTool()):
        registry.register(tool)
