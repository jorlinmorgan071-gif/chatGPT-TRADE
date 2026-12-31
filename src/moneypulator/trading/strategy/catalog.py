"""Versioned registry of baseline strategy definitions.

A definition states identity, regime fit, data requirements, parameter
specs (defaults + validated bounds), cost assumptions and evaluation
criteria. The registry is a closed, versioned catalogue — callers select
by ``kind``; strategy choice must respect regime and data quality, which
the engine enforces and explains.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from ...errors import InvalidInputError


@dataclass(frozen=True)
class ParameterSpec:
    name: str
    default: float | int
    minimum: float | int
    maximum: float | int
    integer: bool
    description: str


@dataclass(frozen=True)
class StrategyDefinition:
    kind: str
    name: str
    version: str
    description: str
    regime_fit: dict[str, str]
    data_requirements: dict[str, Any]
    parameters: dict[str, ParameterSpec]
    costs_assumption: str
    evaluation_criteria: str
    tags: list[str] = field(default_factory=list)

    def merged_parameters(self, overrides: Mapping[str, object] | None) -> dict[str, float | int]:
        """Defaults merged with caller overrides; bounds validated."""
        merged: dict[str, float | int] = {}
        for name, spec in self.parameters.items():
            merged[name] = spec.default
        for key, value in (overrides or {}).items():
            if key not in self.parameters:
                raise InvalidInputError(
                    f"unknown parameter {key!r} for strategy {self.kind!r}",
                    details={"valid_parameters": sorted(self.parameters)},
                )
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise InvalidInputError(
                    f"parameter {key!r} must be numeric, got {value!r}"
                )
            spec = self.parameters[key]
            if not spec.minimum <= value <= spec.maximum:
                raise InvalidInputError(
                    f"parameter {key!r} out of bounds [{spec.minimum}, {spec.maximum}]: {value}"
                )
            merged[key] = int(value) if spec.integer else float(value)
        return merged

    def descriptor(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "name": self.name,
            "version": self.version,
            "description": self.description,
            "regime_fit": self.regime_fit,
            "data_requirements": self.data_requirements,
            "parameters": {
                name: {
                    "default": spec.default,
                    "minimum": spec.minimum,
                    "maximum": spec.maximum,
                    "type": "int" if spec.integer else "float",
                    "description": spec.description,
                }
                for name, spec in self.parameters.items()
            },
            "costs_assumption": self.costs_assumption,
            "evaluation_criteria": self.evaluation_criteria,
            "tags": self.tags,
        }


TREND_FOLLOWING = StrategyDefinition(
    kind="trend_following",
    name="Trend following (EMA cross + structure)",
    version="1.0.0",
    description=(
        "Long when fast EMA > slow EMA, market structure confirms an uptrend and "
        "momentum is rising; short mirrored. Stop at stop_atr * ATR beyond entry; "
        "no fixed target (trend participation, exit on invalidation)."
    ),
    regime_fit={
        "up": "designed regime",
        "down": "designed regime",
        "ranging": "unfit - whipsaw risk",
        "insufficient": "insufficient structure evidence",
    },
    data_requirements={
        "min_closed_candles": 65,
        "requires_volume": False,
        "indicators": ["EMA(fast)", "EMA(slow)", "ATR", "structure trend", "momentum"],
    },
    parameters={
        "fast": ParameterSpec("fast", 20, 2, 200, True, "fast EMA period"),
        "slow": ParameterSpec("slow", 50, 3, 400, True, "slow EMA period"),
        "atr_period": ParameterSpec("atr_period", 14, 2, 100, True, "ATR period"),
        "stop_atr": ParameterSpec("stop_atr", 2.0, 0.1, 10.0, False,
                                  "stop distance in ATR multiples"),
    },
    costs_assumption=(
        "evaluation is cost-free; execution costs are modelled in backtest.run"
    ),
    evaluation_criteria=(
        "signal validity requires EMA alignment AND structure agreement; "
        "divergence between them is WAIT with conflicting evidence"
    ),
    tags=["baseline", "trend"],
)

MEAN_REVERSION = StrategyDefinition(
    kind="mean_reversion",
    name="Range mean reversion (Bollinger + RSI)",
    version="1.0.0",
    description=(
        "In a RANGING regime: BUY when the close pierces the lower Bollinger band "
        "and RSI is oversold; SELL mirrored at the upper band. Target: the middle "
        "band (the mean); stop: stop_buffer_atr * ATR beyond entry."
    ),
    regime_fit={
        "ranging": "designed regime",
        "up": "unfit - fighting the trend",
        "down": "unfit - fighting the trend",
        "insufficient": "insufficient structure evidence",
    },
    data_requirements={
        "min_closed_candles": 65,
        "requires_volume": False,
        "indicators": ["Bollinger", "RSI", "ATR", "structure trend"],
    },
    parameters={
        "rsi_period": ParameterSpec("rsi_period", 14, 2, 100, True, "RSI period"),
        "rsi_lower": ParameterSpec("rsi_lower", 30.0, 1.0, 45.0, False, "oversold level"),
        "rsi_upper": ParameterSpec("rsi_upper", 70.0, 55.0, 99.0, False, "overbought level"),
        "bb_period": ParameterSpec("bb_period", 20, 5, 200, True, "Bollinger period"),
        "bb_dev": ParameterSpec("bb_dev", 2.0, 0.5, 5.0, False, "Bollinger deviations"),
        "atr_period": ParameterSpec("atr_period", 14, 2, 100, True, "ATR period"),
        "stop_buffer_atr": ParameterSpec("stop_buffer_atr", 1.0, 0.1, 10.0, False,
                                         "stop distance beyond entry in ATR multiples"),
    },
    costs_assumption="evaluation is cost-free; execution costs are modelled in backtest.run",
    evaluation_criteria=(
        "regime must be ranging (structure); band pierce AND oscillator extreme "
        "must agree - one alone is WAIT with conflicting evidence"
    ),
    tags=["baseline", "range"],
)

MOMENTUM_BREAKOUT = StrategyDefinition(
    kind="momentum_breakout",
    name="Momentum breakout (resistance + volume expansion)",
    version="1.0.0",
    description=(
        "BUY when the close breaks ABOVE a resistance zone with relative volume "
        ">= vol_ratio_min; SELL mirrored below support. Requires valid volume - "
        "without it the evidence is incomplete and the result is WAIT. "
        "Stop beyond the broken zone; target = target_r * risk."
    ),
    regime_fit={
        "ranging": "designed regime (consolidation breakout)",
        "up": "possible (continuation breakout)",
        "down": "possible (breakdown)",
        "insufficient": "insufficient structure evidence",
    },
    data_requirements={
        "min_closed_candles": 65,
        "requires_volume": True,
        "indicators": ["S/R zones", "ATR", "relative volume"],
    },
    parameters={
        "atr_period": ParameterSpec("atr_period", 14, 2, 100, True, "ATR period"),
        "vol_ratio_min": ParameterSpec("vol_ratio_min", 1.5, 1.0, 10.0, False,
                                       "minimum relative volume for a breakout"),
        "stop_buffer_atr": ParameterSpec("stop_buffer_atr", 0.25, 0.0, 10.0, False,
                                        "stop buffer beyond the zone in ATR multiples"),
        "target_r": ParameterSpec("target_r", 2.0, 0.5, 10.0, False,
                                  "target as multiple of risk distance"),
    },
    costs_assumption="evaluation is cost-free; execution costs are modelled in backtest.run",
    evaluation_criteria=(
        "breakout by close AND volume expansion; missing volume data blocks the "
        "signal (WAIT with missing inputs), never a volume-less guess"
    ),
    tags=["baseline", "breakout", "momentum"],
)

BREAKOUT_RETEST = StrategyDefinition(
    kind="breakout_retest",
    name="Breakout and retest",
    version="1.0.0",
    description=(
        "Waits for a confirmed breakout of a support/resistance zone followed by "
        "a successful retest (price returns to the zone and holds the breakout "
        "side) within retest_lookback bars. BUY on a held upside retest, SELL on "
        "a held downside retest; anything else is WAIT - including 'breakout "
        "occurred, retest pending' (a hypothesis, not a signal)."
    ),
    regime_fit={
        "ranging": "designed regime",
        "up": "possible",
        "down": "possible",
        "insufficient": "insufficient structure evidence",
    },
    data_requirements={
        "min_closed_candles": 65,
        "requires_volume": False,
        "indicators": ["S/R zones", "breakout/retest events", "ATR"],
    },
    parameters={
        "atr_period": ParameterSpec("atr_period", 14, 2, 100, True, "ATR period"),
        "retest_lookback": ParameterSpec("retest_lookback", 10, 1, 100, True,
                                         "bars after breakout within which a retest counts"),
        "stop_buffer_atr": ParameterSpec("stop_buffer_atr", 0.25, 0.0, 10.0, False,
                                        "stop buffer beyond the zone in ATR multiples"),
        "target_r": ParameterSpec("target_r", 2.0, 0.5, 10.0, False,
                                  "target as multiple of risk distance"),
    },
    costs_assumption="evaluation is cost-free; execution costs are modelled in backtest.run",
    evaluation_criteria=(
        "breakout AND completed retest AND not failed AND within lookback; "
        "a pending retest is a hypothesis, not a signal"
    ),
    tags=["baseline", "breakout", "retest"],
)

VOLATILITY_SQUEEZE = StrategyDefinition(
    kind="volatility_squeeze",
    name="Volatility squeeze breakout (BB bandwidth contraction -> expansion)",
    version="1.0.0",
    description=(
        "Detects a Bollinger-bandwidth squeeze (bandwidth percentile below the "
        "squeeze threshold within the lookback window) followed by bandwidth "
        "expansion and a close beyond the band: BUY on expansion above the "
        "upper band, SELL below the lower band. Fades when no squeeze "
        "preceded the break - expansion without contraction is not the setup. "
        "Stop beyond the squeeze extreme; target = target_r * risk."
    ),
    regime_fit={
        "ranging": "designed regime (squeezes form inside consolidation)",
        "up": "possible (continuation squeeze)",
        "down": "possible (breakdown squeeze)",
        "insufficient": "insufficient structure evidence",
    },
    data_requirements={
        "min_closed_candles": 65,
        "requires_volume": False,
        "indicators": ["Bollinger", "bandwidth percentile", "ATR", "structure trend"],
    },
    parameters={
        "bb_period": ParameterSpec("bb_period", 20, 5, 200, True,
                                    "Bollinger period"),
        "bb_dev": ParameterSpec("bb_dev", 2.0, 0.5, 5.0, False,
                                "Bollinger deviations"),
        "bandwidth_lookback": ParameterSpec("bandwidth_lookback", 100, 20, 400, True,
                                            "bars of bandwidth history for the percentile"),
        "squeeze_pct": ParameterSpec("squeeze_pct", 0.2, 0.01, 0.5, False,
                                      "bandwidth percentile below which a squeeze is in effect"),
        "expansion_ratio": ParameterSpec("expansion_ratio", 1.3, 1.0, 5.0, False,
                                         "bandwidth must multiply by this to count as expansion"),
        "atr_period": ParameterSpec("atr_period", 14, 2, 100, True, "ATR period"),
        "stop_atr": ParameterSpec("stop_atr", 1.0, 0.1, 10.0, False,
                                   "stop beyond the squeeze extreme in ATR multiples"),
        "target_r": ParameterSpec("target_r", 2.0, 0.5, 10.0, False,
                                  "target as multiple of risk distance"),
    },
    costs_assumption="evaluation is cost-free; execution costs are modelled in backtest.run",
    evaluation_criteria=(
        "recent squeeze AND expansion AND close beyond the band must agree; a "
        "band break without a preceding squeeze is WAIT with conflicting "
        "evidence"
    ),
    tags=["baseline", "volatility", "squeeze", "breakout"],
)

EMA_PULLBACK = StrategyDefinition(
    kind="ema_pullback",
    name="Trend continuation on EMA pullback (buy-the-dip in a trend)",
    version="1.0.0",
    description=(
        "In an established trend (structure trend + EMA alignment + momentum): "
        "BUY when price pulled back to the pullback EMA within the lookback "
        "(a bar's low reached the EMA) and has resumed above it; SELL mirrored "
        "below in downtrends. Stop beyond the pullback extreme plus a buffer; "
        "target = target_r * risk. The pullback must actually touch the EMA - "
        "a shallow dip that does not reach it is not the setup."
    ),
    regime_fit={
        "up": "designed regime",
        "down": "designed regime",
        "ranging": "unfit - pullback entries need a trend to continue",
        "insufficient": "insufficient structure evidence",
    },
    data_requirements={
        "min_closed_candles": 65,
        "requires_volume": False,
        "indicators": ["EMA(trend filter)", "EMA(pullback)", "ATR", "structure trend",
                       "momentum"],
    },
    parameters={
        "trend_ema_fast": ParameterSpec("trend_ema_fast", 20, 2, 200, True,
                                         "trend-filter fast EMA"),
        "trend_ema_slow": ParameterSpec("trend_ema_slow", 50, 3, 400, True,
                                         "trend-filter slow EMA"),
        "pullback_ema": ParameterSpec("pullback_ema", 20, 5, 200, True,
                                       "EMA the pullback must touch"),
        "pullback_lookback": ParameterSpec("pullback_lookback", 5, 2, 30, True,
                                            "bars within which the touch must have happened"),
        "atr_period": ParameterSpec("atr_period", 14, 2, 100, True, "ATR period"),
        "stop_buffer_atr": ParameterSpec("stop_buffer_atr", 0.25, 0.0, 10.0, False,
                                         "stop buffer beyond the pullback extreme in ATR"),
        "target_r": ParameterSpec("target_r", 2.0, 0.5, 10.0, False,
                                   "target as multiple of risk distance"),
    },
    costs_assumption="evaluation is cost-free; execution costs are modelled in backtest.run",
    evaluation_criteria=(
        "trend alignment AND a real EMA touch AND resumption must agree; a "
        "trend without a pullback touch is WAIT (no entry), not a signal"
    ),
    tags=["baseline", "trend", "pullback", "continuation"],
)

CATALOG: dict[str, StrategyDefinition] = {
    definition.kind: definition
    for definition in (
        TREND_FOLLOWING,
        MEAN_REVERSION,
        MOMENTUM_BREAKOUT,
        BREAKOUT_RETEST,
        VOLATILITY_SQUEEZE,
        EMA_PULLBACK,
    )
}


def get_definition(kind: str) -> StrategyDefinition:
    definition = CATALOG.get(kind)
    if definition is None:
        raise InvalidInputError(
            f"unknown strategy kind {kind!r}",
            details={"available": sorted(CATALOG)},
        )
    return definition


def list_definitions() -> list[dict[str, Any]]:
    return [definition.descriptor() for definition in CATALOG.values()]
