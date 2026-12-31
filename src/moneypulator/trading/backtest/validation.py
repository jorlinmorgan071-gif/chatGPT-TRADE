"""Backtest validation: splits, walk-forward folds and parameter sensitivity.

v1 semantics (documented honestly):
- in/out-of-sample split runs the SAME fixed strategy on both segments and
  reports the divergence - it does NOT optimise on the in-sample segment
  (no optimiser exists yet);
- walk-forward measures the temporal stability of a fixed parameter set
  across consecutive out-of-sample folds, each restarting flat;
- sensitivity sweeps run the SAME engine over a bounded list of parameter
  overrides so users can see metric spread - the results are descriptive,
  not optimised picks.
"""

from __future__ import annotations

from typing import Any

from ...errors import InvalidInputError
from ..ta.ohlcv import Candle, CandleSeries
from ..units import D
from .engine import BacktestConfig, run_backtest


def split_in_out_of_sample(series: CandleSeries, *, in_sample_fraction: float = 0.7
                           ) -> tuple[list[Candle], list[Candle]]:
    """Chronological split of the CLOSED candles (never shuffled)."""
    if not 0.1 <= in_sample_fraction <= 0.9:
        raise InvalidInputError(
            f"in_sample_fraction must be within [0.1, 0.9], got {in_sample_fraction}"
        )
    closed = series.candles if series.last_complete else series.candles[:-1]
    if len(closed) < 4:
        raise InvalidInputError("split requires at least 4 closed candles")
    cut = int(len(closed) * in_sample_fraction)
    return closed[:cut], closed[cut:]


def _sub_series(series: CandleSeries, candles: list[Candle]) -> CandleSeries:
    return CandleSeries(
        candles=candles,
        count=len(candles),
        first_opened_at=candles[0].opened_at,
        last_opened_at=candles[-1].opened_at,
        ascending=True,
        last_complete=True,
        volume_valid=series.volume_valid,
        volume_missing=series.volume_missing,
        all_volume_zero=series.all_volume_zero,
        regular_spacing=series.regular_spacing,
        median_spacing_seconds=series.median_spacing_seconds,
        issues=[issue for issue in series.issues if issue.code != "incomplete_last"],
    )


def run_split_validation(series: CandleSeries, config: BacktestConfig,
                          *, in_sample_fraction: float = 0.7) -> dict[str, Any]:
    """Fixed strategy on both segments; the divergence is the overfit signal."""
    in_sample, out_of_sample = split_in_out_of_sample(
        series, in_sample_fraction=in_sample_fraction
    )
    in_result = run_backtest(_sub_series(series, in_sample), config)
    oos_result = run_backtest(_sub_series(series, out_of_sample), config)

    def expectancy_of(result: dict[str, Any]) -> float | None:
        metrics = result["metrics"]
        if "expectancy" not in metrics:
            return None
        return float(metrics["expectancy"])

    in_exp, oos_exp = expectancy_of(in_result), expectancy_of(oos_result)
    return {
        "method": "in-sample / out-of-sample, fixed parameters (no optimiser in v1)",
        "in_sample_fraction": in_sample_fraction,
        "segments": {
            "in_sample": {"closed_candles": len(in_sample),
                          "first": in_sample[0].opened_at.isoformat(),
                          "last": in_sample[-1].opened_at.isoformat()},
            "out_of_sample": {"closed_candles": len(out_of_sample),
                               "first": out_of_sample[0].opened_at.isoformat(),
                               "last": out_of_sample[-1].opened_at.isoformat()},
        },
        "in_sample": _slim(in_result),
        "out_of_sample": _slim(oos_result),
        "overfit_warning": (
            "in-sample and out-of-sample expectancy diverge substantially; the "
            "in-sample numbers are not trustworthy"
            if in_exp is not None and oos_exp is not None and in_exp > 0
            and oos_exp < in_exp / 2
            else None
        ),
        "limitations": [
            "parameters are not optimised; the split measures robustness of a "
            "fixed configuration across time, not optimisation bias",
        ],
    }


def run_walk_forward(series: CandleSeries, config: BacktestConfig, *, folds: int = 3
                     ) -> dict[str, Any]:
    """Consecutive out-of-sample segments, each restarting flat.

    Each fold k runs the engine over the FULL candle history but only allows
    entries from the fold's start index, so strategies keep their warmup
    context while fold P&L stays out-of-sample. Trade carry across fold
    boundaries is deliberately absent (each fold restarts flat).
    """
    closed = series.candles if series.last_complete else series.candles[:-1]
    n = len(closed)
    if not 2 <= folds <= 10:
        raise InvalidInputError(f"folds must be within [2, 10], got {folds}")
    minimum = 65
    if n < minimum + folds:
        raise InvalidInputError(
            f"walk-forward needs at least {minimum + folds} closed candles, got {n}"
        )

    fold_size = (n - minimum) // folds
    if fold_size < 1:
        raise InvalidInputError("fold size collapses below one candle")

    results: list[dict[str, Any]] = []
    for k in range(folds):
        start = minimum + k * fold_size
        end = n if k == folds - 1 else minimum + (k + 1) * fold_size
        fold_config = BacktestConfig(
            instrument=config.instrument,
            strategy_kind=config.strategy_kind,
            strategy_overrides=config.strategy_overrides,
            initial_equity=config.initial_equity,
            risk_pct=config.risk_pct,
            costs=config.costs,
            entry_from_index=start,
            data_source=config.data_source,
            fast_path=config.fast_path,
        )
        full_run = run_backtest(series, fold_config)
        fold_trades = [
            t for t in full_run["trades"]
            if start <= int(t["entry_index"]) < end
        ]
        fold_pnls = [float(t["net_pnl"]) for t in fold_trades]
        fold_benchmark = float(
            D(closed[end - 1].close) / D(closed[start].close)
        ) - 1
        results.append({
            "fold": k + 1,
            "entry_from_index": start,
            "entry_to_index": end - 1,
            "benchmark_buy_hold_pct": fold_benchmark,
            "window": {
                "first": closed[start].opened_at.isoformat(),
                "last": closed[end - 1].opened_at.isoformat(),
            },
            "trade_count": len(fold_trades),
            "net_pnl_sum": sum(fold_pnls),
            "expectancy": (
                sum(fold_pnls) / len(fold_pnls) if fold_pnls else None
            ),
            "trades": fold_trades,
        })

    expectancies = [r["expectancy"] for r in results if r["expectancy"] is not None]
    profitable = sum(1 for r in results if r["net_pnl_sum"] > 0)
    return {
        "method": (
            "walk-forward out-of-sample folds with a fixed parameter set; folds "
            "restart flat; no optimiser exists in v1"
        ),
        "folds": folds,
        "fold_size_bars": fold_size,
        "results": results,
        "aggregate": {
            "folds_run": len(results),
            "profitable_folds": profitable,
            "expectancy_mean": (
                sum(expectancies) / len(expectancies) if expectancies else None
            ),
            "expectancy_consistency": (
                "consistent" if expectancies and all(e > 0 for e in expectancies)
                else "mixed" if expectancies else None
            ),
        },
        "limitations": [
            "fixed parameters: stability measurement, not optimisation",
            "positions do not carry across fold boundaries (each fold starts flat)",
        ],
    }


def run_sensitivity(series: CandleSeries, config: BacktestConfig,
                    variants: list[dict[str, Any]]) -> dict[str, Any]:
    """Bounded parameter sweep: the same engine over up to 5 override sets."""
    if not variants:
        raise InvalidInputError("sensitivity requires at least one variant")
    if len(variants) > 5:
        raise InvalidInputError(
            f"at most 5 sensitivity variants supported, got {len(variants)}"
        )
    runs: list[dict[str, Any]] = []
    for index, overrides in enumerate(variants):
        run_config = BacktestConfig(
            instrument=config.instrument,
            strategy_kind=config.strategy_kind,
            strategy_overrides=overrides,
            initial_equity=config.initial_equity,
            risk_pct=config.risk_pct,
            costs=config.costs,
            entry_from_index=config.entry_from_index,
            data_source=config.data_source,
            fast_path=config.fast_path,
        )
        result = run_backtest(series, run_config)
        metrics = result["metrics"]
        runs.append({
            "variant": index + 1,
            "overrides": overrides,
            "trade_count": result["trade_count"],
            "final_equity": result["final_equity"],
            "expectancy": metrics.get("expectancy"),
            "profit_factor": metrics.get("profit_factor"),
            "max_drawdown_pct": metrics.get("max_drawdown_pct"),
            "net_pnl_total": sum(float(t["net_pnl"]) for t in result["trades"]),
        })
    return {
        "method": "bounded parameter sensitivity sweep (descriptive, not optimised)",
        "runs": runs,
        "limitations": [
            "results describe metric spread across the supplied variants; picking "
            "the best variant on this data is in-sample selection",
        ],
    }


def run_cost_stress(
    series: CandleSeries, config: BacktestConfig,
    scenarios: list[dict[str, Any]],
) -> dict[str, Any]:
    """Run the SAME fixed strategy under alternative cost configurations.

    Each scenario is a CostModel field dict (e.g. ``{"spread": "0.0004"}``)
    replacing the config's costs; <= 5 scenarios. This is DESCRIPTIVE cost
    stress - how sensitive the fixed strategy's results are to execution
    costs - never an optimisation over cost parameters, and never a claim
    that stressed costs are observed market costs.
    """
    if not scenarios:
        raise InvalidInputError("cost stress requires at least one scenario")
    if len(scenarios) > 5:
        raise InvalidInputError(
            f"at most 5 cost-stress scenarios supported, got {len(scenarios)}"
        )
    from .costs import CostModel

    base_costs = config.costs.model_dump(mode="json")
    runs: list[dict[str, Any]] = []
    for index, overrides in enumerate(scenarios):
        merged = {**base_costs, **{
            k: v for k, v in overrides.items()
            if k in CostModel.model_fields
        }}
        unknown = [k for k in overrides if k not in CostModel.model_fields]
        if unknown:
            raise InvalidInputError(
                f"unknown cost fields in scenario {index}: {unknown}",
                details={"valid_fields": sorted(CostModel.model_fields)},
            )
        stressed_config = BacktestConfig(
            instrument=config.instrument,
            strategy_kind=config.strategy_kind,
            strategy_overrides=config.strategy_overrides,
            initial_equity=config.initial_equity,
            risk_pct=config.risk_pct,
            costs=CostModel.model_validate(merged),
            entry_from_index=config.entry_from_index,
            data_source=config.data_source,
            fast_path=config.fast_path,
        )
        result = run_backtest(series, stressed_config)
        metrics = result["metrics"]
        runs.append({
            "scenario": index + 1,
            "costs": merged,
            "trade_count": result["trade_count"],
            "final_equity": result["final_equity"],
            "expectancy": metrics.get("expectancy"),
            "profit_factor": metrics.get("profit_factor"),
            "max_drawdown_pct": metrics.get("max_drawdown_pct"),
            "net_pnl_total": sum(float(trade["net_pnl"]) for trade in result["trades"]),
        })
    return {
        "method": "descriptive cost stress with a fixed strategy (not optimisation)",
        "base_costs": base_costs,
        "runs": runs,
        "limitations": [
            "scenario costs are hypothetical inputs, not observed market costs",
            "cost stress measures robustness of a fixed strategy, not best costs",
        ],
    }


def _slim(result: dict[str, Any]) -> dict[str, Any]:
    metrics = result["metrics"]
    return {
        "trade_count": result["trade_count"],
        "final_equity": result["final_equity"],
        "metrics": metrics,
        "trades": result["trades"],
    }
