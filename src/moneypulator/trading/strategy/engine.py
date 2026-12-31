"""Strategy evaluation engine: deterministic dispatch over the catalog.

Each evaluation:
1. validates parameters against the versioned definition,
2. checks the stated data requirements (below them: WAIT with missing
   inputs - honest, not an error),
3. computes structure/indicators over CLOSED candles only,
4. emits a Decision with separated evidence classes.

Entry prices reference the last closed candle's close (market-on-close
assumption). Backtests fill at the NEXT bar's open (see backtest.engine) -
the two assumptions are stated so they cannot be conflated.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from ...errors import InvalidInputError
from ..ta.indicators import bollinger, ema, rsi, volume_measures
from ..ta.ohlcv import Candle, CandleSeries
from ..ta.structure import StructurePrecompute, market_structure
from .catalog import CATALOG, StrategyDefinition, get_definition
from .models import Action, Decision, Evidence, EvidenceStrength, StrategyWindow

_MIN_STRUCTURE_CANDLES = 20


@dataclass(frozen=True)
class _Context:
    series: CandleSeries
    closed: list[Candle]
    closes: list[float]
    structure: dict[str, object]
    definition: StrategyDefinition
    params: dict[str, float | int]


def _window(series: CandleSeries, closed_count: int) -> StrategyWindow:
    candles = series.candles if series.last_complete else series.candles[:-1]
    return StrategyWindow(
        closed_candles=closed_count,
        first_opened_at=candles[0].opened_at.isoformat(),
        last_opened_at=candles[-1].opened_at.isoformat(),
        incomplete_last_excluded=not series.last_complete,
    )


def _volume_limitation(series: CandleSeries) -> str | None:
    if series.volume_valid:
        return None
    if series.volume_missing:
        return f"volume missing on {series.volume_missing} candles - volume corroboration absent"
    return "volume reported as zero throughout - volume corroboration absent"


def evaluate_strategy(kind: str, series: CandleSeries,
                      overrides: Mapping[str, object] | None = None,
                      *,
                      _structure_precomputed: StructurePrecompute | None = None) -> Decision:
    """Evaluate one catalog strategy over a validated candle series.

    ``_structure_precomputed`` (fast path): full-series structure inputs for
    the same closed candles; results are bit-identical to the plain path
    (prefix invariance - see StructurePrecompute).
    """
    definition = get_definition(kind)
    params = definition.merged_parameters(overrides)

    closed = series.candles if series.last_complete else series.candles[:-1]
    minimum = int(definition.data_requirements.get("min_closed_candles", 65))
    required = max(minimum, _MIN_STRUCTURE_CANDLES)
    if len(closed) < required:
        return Decision(
            action="WAIT",
            strategy_kind=definition.kind,
            strategy_version=definition.version,
            regime_assessment="insufficient",
            parameters=dict(params),
            window=_window(series, len(closed)),
            evidence=Evidence(
                missing_inputs=[
                    f"insufficient closed candles: {len(closed)} < required {required}"
                ],
                evidence_strength="weak",
                evidence_strength_reason="data requirements not met",
            ),
            limitations=["insufficient data for evaluation - no computation performed"],
            invalidation="not applicable (no position)",
            notes=["data requirements are stated in the strategy definition"],
        )

    structure = market_structure(series, _precomputed=_structure_precomputed)
    ctx = _Context(
        series=series,
        closed=closed,
        closes=[c.close for c in closed],
        structure=structure,
        definition=definition,
        params=params,
    )
    evaluator = _EVALUATORS[kind]
    return evaluator(ctx)


_EVALUATORS: dict[str, Callable[[_Context], Decision]] = {}


def _register(
    kind: str,
) -> Callable[[Callable[[_Context], Decision]], Callable[[_Context], Decision]]:
    def deco(fn: Callable[[_Context], Decision]) -> Callable[[_Context], Decision]:
        _EVALUATORS[kind] = fn
        return fn
    return deco


def _atr_value(ctx: _Context, period_key: str = "atr_period") -> float:
    atr = ctx.structure["volatility_regime"]
    assert isinstance(atr, dict)
    value = float(atr["atr"])
    if value <= 0:
        raise InvalidInputError("ATR is non-positive over the window")
    return value


# --------------------------------------------------------------------------- #
# Baseline strategies
# --------------------------------------------------------------------------- #


@_register("trend_following")
def _trend_following(ctx: _Context) -> Decision:
    params = ctx.params
    fast, slow = int(params["fast"]), int(params["slow"])
    stop_atr = float(params["stop_atr"])
    closes = ctx.closes

    ema_fast = ema(closes, fast)
    ema_slow = ema(closes, slow)
    fast_last, slow_last = ema_fast[-1], ema_slow[-1]
    if fast_last is None or slow_last is None:
        raise InvalidInputError("EMA window longer than the candle series")
    close = closes[-1]
    atr = _atr_value(ctx)
    trend = ctx.structure["trend"]
    assert isinstance(trend, dict)
    trend_state = str(trend["state"])
    momentum = ctx.structure["momentum"]
    assert isinstance(momentum, dict)
    momentum_direction = str(momentum["direction"])

    bull, bear = fast_last > slow_last, fast_last < slow_last
    facts = [
        f"last close {close}",
        f"EMA({fast}) {fast_last:.6g} vs EMA({slow}) {slow_last:.6g}",
        f"structure trend {trend_state}, momentum {momentum_direction}",
        f"ATR({int(params['atr_period'])}) {atr:.6g}",
    ]
    calculations = [
        f"entry = last close {close}",
        f"stop = entry - {stop_atr:g} * ATR on the long side (mirrored short)",
    ]

    action: Action = "WAIT"
    strength: EvidenceStrength = "weak"
    reason = "no aligned evidence"
    interpretations: list[str] = []
    conflicts: list[str] = []
    notes: list[str] = ["trend participation has no fixed target - exit on invalidation"]

    if bull and trend_state == "up" and momentum_direction == "rising":
        action, strength, reason = "BUY", "strong", "EMA, structure and momentum aligned"
    elif bear and trend_state == "down" and momentum_direction == "falling":
        action, strength, reason = "SELL", "strong", "EMA, structure and momentum aligned"
    else:
        if trend_state == "insufficient":
            interpretations.append("structure evidence insufficient to confirm a trend")
        bull_conflicts = bull and trend_state in ("down", "ranging")
        bear_conflicts = bear and trend_state in ("up", "ranging")
        if bull_conflicts or bear_conflicts:
            conflicts.append(
                f"EMA alignment ({'bull' if bull else 'bear'}) conflicts with "
                f"structure trend {trend_state}"
            )
        if (bull and momentum_direction == "falling") or (bear and momentum_direction == "rising"):
            conflicts.append(f"momentum {momentum_direction} contradicts EMA alignment")
        if trend_state in ("up", "down") and momentum_direction == "flat":
            interpretations.append("momentum flat - no drift confirmation")

    if action == "BUY":
        entry, stop = close, close - stop_atr * atr
    elif action == "SELL":
        entry, stop = close, close + stop_atr * atr
    else:
        entry, stop = None, None
    vol_note = _volume_limitation(ctx.series)
    if vol_note:
        notes.append(vol_note)

    return Decision(
        action=action,
        strategy_kind=ctx.definition.kind,
        strategy_version=ctx.definition.version,
        regime_assessment=trend_state,
        entry=entry,
        stop=stop,
        target=None,
        parameters=dict(ctx.params),
        window=_window(ctx.series, len(ctx.closed)),
        evidence=Evidence(
            observed_facts=facts,
            calculations=calculations,
            interpretations=interpretations,
            conflicting_evidence=conflicts,
            evidence_strength=strength,
            evidence_strength_reason=reason,
        ),
        limitations=[
            "market-on-close entry assumption (backtests fill at next-bar open)",
            "swing confirmation lag applies to the structure trend reading",
        ],
        invalidation="opposite EMA cross, or a close beyond the last swing against the position",
        notes=notes,
    )


@_register("mean_reversion")
def _mean_reversion(ctx: _Context) -> Decision:
    params = ctx.params
    closes = ctx.closes
    close = closes[-1]
    atr = _atr_value(ctx)
    trend = ctx.structure["trend"]
    assert isinstance(trend, dict)
    trend_state = str(trend["state"])

    bands = bollinger(closes, period=int(params["bb_period"]), std_devs=float(params["bb_dev"]))
    rsi_values = rsi(closes, int(params["rsi_period"]))
    lower, middle, upper = bands.lower[-1], bands.middle[-1], bands.upper[-1]
    rsi_last = rsi_values[-1]
    if lower is None or middle is None or upper is None or rsi_last is None:
        raise InvalidInputError("indicator warmup incomplete over the window")

    facts = [
        f"last close {close}",
        f"Bollinger [{lower:.6g}, {middle:.6g}, {upper:.6g}] "
        f"(period {int(params['bb_period'])}, dev {float(params['bb_dev']):g})",
        f"RSI({int(params['rsi_period'])}) {rsi_last:.6g}",
        f"structure trend {trend_state}",
        f"ATR {atr:.6g}",
    ]

    interpretations: list[str] = []
    conflicts: list[str] = []
    action: Action = "WAIT"
    strength: EvidenceStrength = "weak"
    reason = "no aligned evidence"
    if trend_state != "ranging":
        conflicts.append(
            f"mean reversion requires a ranging regime; structure reports {trend_state}"
        )
    else:
        oversold = close < lower and rsi_last < float(params["rsi_lower"])
        overbought = close > upper and rsi_last > float(params["rsi_upper"])
        if oversold:
            action, strength, reason = (
                "BUY", "strong", "band pierce and oversold oscillator agree"
            )
        elif overbought:
            action, strength, reason = (
                "SELL", "strong", "band pierce and overbought oscillator agree"
            )
        elif close < lower:
            conflicts.append(
                f"close below the lower band but RSI {rsi_last:.4g} "
                f">= {float(params['rsi_lower']):g}"
                " (oscillator does not confirm)"
            )
        elif close > upper:
            conflicts.append(
                f"close above the upper band but RSI {rsi_last:.4g} "
                f"<= {float(params['rsi_upper']):g}"
                " (oscillator does not confirm)"
            )
        else:
            interpretations.append("close inside the bands - no reversion edge")

    buffer = float(params["stop_buffer_atr"])
    if action == "BUY":
        entry, stop = close, close - buffer * atr
    elif action == "SELL":
        entry, stop = close, close + buffer * atr
    else:
        entry, stop = None, None
    vol_note = _volume_limitation(ctx.series)
    notes: list[str] = ["target is the middle band (the reverting mean)"]
    if vol_note:
        notes.append(vol_note)

    return Decision(
        action=action,
        strategy_kind=ctx.definition.kind,
        strategy_version=ctx.definition.version,
        regime_assessment=trend_state,
        entry=entry,
        stop=stop,
        target=middle if action != "WAIT" else None,  # WAIT has no entry
        parameters=dict(ctx.params),
        window=_window(ctx.series, len(ctx.closed)),
        evidence=Evidence(
            observed_facts=facts,
            calculations=[
                f"stop = entry {'-' if action != 'SELL' else '+'} {buffer:g} * ATR",
                f"target = middle band {middle:.6g}",
            ],
            interpretations=interpretations,
            conflicting_evidence=conflicts,
            evidence_strength=strength,
            evidence_strength_reason=reason,
        ),
        limitations=[
            "market-on-close entry assumption (backtests fill at next-bar open)",
            "mean reversion exits rely on the band middle, not an optimized target",
        ],
        invalidation="regime turns trending (structure), or the stop is reached",
        notes=notes,
    )


def _broken_zone(ctx: _Context, direction: str) -> dict[str, Any] | None:
    """Most recent origin zone broken by the last close in the given direction."""
    zones = ctx.structure["support_resistance_zones"]
    assert isinstance(zones, list)
    close = ctx.closes[-1]
    wanted = "resistance" if direction == "up" else "support"
    candidates = [
        z for z in zones
        if z["kind"] == wanted and (
            close > float(z["upper"]) if direction == "up" else close < float(z["lower"])
        )
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda z: int(z["origin_index"]))


def _rr_calc(params: dict[str, float | int]) -> list[str]:
    stop_key = "stop_buffer_atr" if "stop_buffer_atr" in params else "stop_atr"
    return [
        f"stop beyond the reference extreme by {float(params[stop_key]):g} * ATR",
        f"target = {float(params['target_r']):g} * risk distance",
    ]


def _rr_levels(entry: float, stop: float, target_r: float, direction: str) -> float:
    risk = abs(entry - stop)
    return entry + target_r * risk if direction == "up" else entry - target_r * risk


@_register("momentum_breakout")
def _momentum_breakout(ctx: _Context) -> Decision:
    params = ctx.params
    close = ctx.closes[-1]
    atr = _atr_value(ctx)
    trend = ctx.structure["trend"]
    assert isinstance(trend, dict)
    trend_state = str(trend["state"])
    regime = ctx.structure["volatility_regime"]
    assert isinstance(regime, dict)

    volumes = volume_measures(ctx.closed, 20)
    relative_raw = volumes["relative_volume"]
    relative_volume: float | None = (
        relative_raw if isinstance(relative_raw, float) else None
    )

    facts: list[str] = [
        f"last close {close}",
        f"structure trend {trend_state}",
        f"ATR {atr:.6g}",
        f"volatility regime {regime['regime']}",
    ]
    interpretations: list[str] = []
    conflicts: list[str] = []
    missing: list[str] = []
    notes: list[str] = []
    action: Action = "WAIT"
    strength: EvidenceStrength = "weak"
    reason = "no breakout signal"
    entry: float | None = None
    stop: float | None = None
    target: float | None = None
    direction = "up"

    if relative_volume is None:
        missing.append(
            f"volume evidence unavailable ({volumes['reason']}) - breakout "
            "confirmation impossible without volume"
        )
    else:
        facts.append(f"relative volume {relative_volume:.4g} vs required "
                     f"{float(params['vol_ratio_min']):g}")
        zone = _broken_zone(ctx, "up")
        zone_down = _broken_zone(ctx, "down")
        if zone is not None and zone_down is None:
            direction = "up"
        elif zone_down is not None and zone is None:
            direction = "down"
            zone = zone_down
        elif zone is not None and zone_down is not None:
            up_is_newer = int(zone["origin_index"]) >= int(zone_down["origin_index"])
            direction = "up" if up_is_newer else "down"
            zone = zone if direction == "up" else zone_down
        else:
            zone = None

        if zone is None:
            interpretations.append("no zone is broken by the last close")
        elif relative_volume < float(params["vol_ratio_min"]):
            conflicts.append(
                f"breakout without required volume expansion "
                f"(relative {relative_volume:.4g} < {float(params['vol_ratio_min']):g})"
            )
        else:
            action = "BUY" if direction == "up" else "SELL"
            strength, reason = "strong", "zone break confirmed by volume expansion"
            entry = close
            buffer = float(params["stop_buffer_atr"])
            zone_lower = float(zone["lower"])
            zone_upper = float(zone["upper"])
            if direction == "up":
                stop = zone_lower - buffer * atr
                target = _rr_levels(entry, stop, float(params["target_r"]), "up")
            else:
                stop = zone_upper + buffer * atr
                target = _rr_levels(entry, stop, float(params["target_r"]), "down")
            facts.append(f"broken zone [{zone_lower:.6g}, {zone_upper:.6g}] "
                         f"(origin index {zone['origin_index']})")
        if regime["regime"] == "high":
            interpretations.append("breakout during high volatility - slippage and "
                                    "whipsaw risk elevated")

    vol_note = _volume_limitation(ctx.series)
    if vol_note:
        notes.append(vol_note)

    return Decision(
        action=action,
        strategy_kind=ctx.definition.kind,
        strategy_version=ctx.definition.version,
        regime_assessment=trend_state,
        entry=entry,
        stop=stop,
        target=target,
        parameters=dict(ctx.params),
        window=_window(ctx.series, len(ctx.closed)),
        evidence=Evidence(
            observed_facts=facts,
            calculations=_rr_calc(params) if action != "WAIT" else [],
            interpretations=interpretations,
            conflicting_evidence=conflicts,
            missing_inputs=missing,
            evidence_strength=strength,
            evidence_strength_reason=reason,
        ),
        limitations=[
            "market-on-close entry assumption (backtests fill at next-bar open)",
            "zone choice is the most recently originated broken zone",
        ],
        invalidation="a close back inside the broken zone (or the stop) invalidates the breakout",
        notes=notes,
    )


@_register("breakout_retest")
def _breakout_retest(ctx: _Context) -> Decision:
    params = ctx.params
    close = ctx.closes[-1]
    atr = _atr_value(ctx)
    trend = ctx.structure["trend"]
    assert isinstance(trend, dict)
    trend_state = str(trend["state"])
    breakouts = ctx.structure["breakouts"]
    assert isinstance(breakouts, list)

    facts: list[str] = [
        f"last close {close}",
        f"structure trend {trend_state}",
        f"ATR {atr:.6g}",
        f"{len(breakouts)} breakout event(s) in the window",
    ]
    interpretations: list[str] = []
    hypotheses: list[str] = []
    action: Action = "WAIT"
    strength: EvidenceStrength = "weak"
    reason = "no retest-confirmed breakout"
    entry: float | None = None
    stop: float | None = None
    target: float | None = None

    if breakouts:
        latest = max(breakouts, key=lambda e: int(e["breakout_index"]))
        facts.append(
            f"latest breakout direction {latest['direction']} at index "
            f"{latest['breakout_index']} ({latest['bars_since_breakout']} bars ago), "
            f"retest {latest['retest_index'] or 'pending'}, "
            f"failed={bool(latest['failed'])}"
        )
        if latest["failed"]:
            interpretations.append(
                "most recent breakout failed (close returned through the zone)"
            )
        elif latest["retest_index"] is None:
            hypotheses.append(
                "breakout occurred and the retest is PENDING - hypothesis: price returns "
                "to the zone and holds; this is not a signal"
            )
        elif int(latest["bars_since_breakout"]) > int(params["retest_lookback"]):
            interpretations.append(
                f"retest happened but is stale ({latest['bars_since_breakout']} bars "
                f"> lookback {int(params['retest_lookback'])})"
            )
        else:
            direction = str(latest["direction"])
            action = "BUY" if direction == "up" else "SELL"
            strength, reason = "strong", "breakout and held retest within lookback"
            entry = close
            buffer = float(params["stop_buffer_atr"])
            zone = latest["zone"]
            assert isinstance(zone, dict)
            if direction == "up":
                stop = float(zone["lower"]) - buffer * atr
                target = _rr_levels(entry, stop, float(params["target_r"]), "up")
            else:
                stop = float(zone["upper"]) + buffer * atr
                target = _rr_levels(entry, stop, float(params["target_r"]), "down")
    else:
        interpretations.append("no breakout events in the window")

    vol_note = _volume_limitation(ctx.series)
    notes: list[str] = []
    if vol_note:
        notes.append(vol_note)

    return Decision(
        action=action,
        strategy_kind=ctx.definition.kind,
        strategy_version=ctx.definition.version,
        regime_assessment=trend_state,
        entry=entry,
        stop=stop,
        target=target,
        parameters=dict(ctx.params),
        window=_window(ctx.series, len(ctx.closed)),
        evidence=Evidence(
            observed_facts=facts,
            calculations=_rr_calc(params) if action != "WAIT" else [],
            interpretations=interpretations,
            hypotheses=hypotheses,
            evidence_strength=strength,
            evidence_strength_reason=reason,
        ),
        limitations=[
            "market-on-close entry assumption (backtests fill at next-bar open)",
            "retest identification uses the documented zone-touch rule",
        ],
        invalidation="a close back through the zone boundary (or the stop) invalidates the entry",
        notes=notes,
    )


@_register("volatility_squeeze")
def _volatility_squeeze(ctx: _Context) -> Decision:
    """BB bandwidth squeeze -> expansion breakout (catalog version 1.0.0)."""
    params = ctx.params
    closes = ctx.closes
    close = closes[-1]
    atr = _atr_value(ctx)
    trend = ctx.structure["trend"]
    assert isinstance(trend, dict)
    trend_state = str(trend["state"])

    bands = bollinger(closes, period=int(params["bb_period"]),
                      std_devs=float(params["bb_dev"]))
    middle_all = bands.middle
    upper_all = bands.upper
    lower_all = bands.lower

    def bandwidth(i: int) -> float | None:
        mid, up, low = middle_all[i], upper_all[i], lower_all[i]
        if mid is None or up is None or low is None or mid <= 0:
            return None
        return (up - low) / mid

    lookback = int(params["bandwidth_lookback"])
    n = len(closes)
    start = max(int(params["bb_period"]) - 1, n - lookback)
    history: list[float] = []
    for i in range(start, n - 1):          # exclude the current bar
        bw = bandwidth(i)
        if bw is not None:
            history.append(bw)
    current_bw = bandwidth(n - 1)
    previous_bw = bandwidth(n - 2)

    facts: list[str] = [
        f"last close {close}",
        f"structure trend {trend_state}",
        f"ATR {atr:.6g}",
        f"bandwidth percentile window {len(history)} readings",
    ]
    interpretations: list[str] = []
    conflicts: list[str] = []
    missing: list[str] = []
    action: Action = "WAIT"
    strength: EvidenceStrength = "weak"
    reason = "no squeeze-expansion setup"
    entry: float | None = None
    stop: float | None = None
    target: float | None = None

    if current_bw is None or previous_bw is None or len(history) < 10:
        missing.append(
            "bandwidth history insufficient to classify a squeeze "
            f"({len(history)} readings, need >= 10 within the lookback)"
        )
    else:
        rank = sum(1 for b in history if b <= current_bw) / len(history)
        squeeze_threshold = float(params["squeeze_pct"])
        facts.append(f"bandwidth percentile {rank:.3f} vs squeeze threshold "
                     f"{squeeze_threshold:g}")
        squeeze_recent = False
        squeeze_bars: list[int] = []
        for i in range(n - 1, max(start, n - 1 - 20), -1):
            bw = bandwidth(i)
            if bw is not None:
                threshold_value = sorted(history)[
                    min(len(history) - 1, int(squeeze_threshold * len(history)))
                ]
                if bw <= threshold_value:
                    squeeze_recent = True
                    squeeze_bars.append(i)
        expansion_ratio = float(params["expansion_ratio"])
        expanding = current_bw > previous_bw * expansion_ratio
        facts.append(f"bandwidth expanding={expanding} "
                     f"(now {current_bw:.4g} vs previous {previous_bw:.4g})")
        upper_now, lower_now = upper_all[-1], lower_all[-1]
        assert upper_now is not None and lower_now is not None
        above_band = close > upper_now
        below_band = close < lower_now

        if not squeeze_recent:
            interpretations.append(
                "no squeeze within the recent window - a band break without "
                "prior contraction is not this setup"
            )
        elif not expanding:
            interpretations.append("squeeze present but bandwidth not expanding")
        elif above_band:
            action, strength, reason = "BUY", "strong", (
                "squeeze then expansion with a close above the upper band"
            )
        elif below_band:
            action, strength, reason = "SELL", "strong", (
                "squeeze then expansion with a close below the lower band"
            )
        else:
            interpretations.append("expansion without a close beyond either band")

    if action != "WAIT":
        entry = close
        buffer = float(params["stop_atr"])
        squeeze_low = min(c.low for c in ctx.closed[max(0, len(ctx.closed) - 20):])
        squeeze_high = max(c.high for c in ctx.closed[max(0, len(ctx.closed) - 20):])
        if action == "BUY":
            stop = squeeze_low - buffer * atr
        else:
            stop = squeeze_high + buffer * atr
        risk = abs(entry - stop)
        target = entry + float(params["target_r"]) * risk if action == "BUY" \
            else entry - float(params["target_r"]) * risk

    vol_note = _volume_limitation(ctx.series)
    notes: list[str] = []
    if vol_note:
        notes.append(vol_note)

    return Decision(
        action=action,
        strategy_kind=ctx.definition.kind,
        strategy_version=ctx.definition.version,
        regime_assessment=trend_state,
        entry=entry,
        stop=stop,
        target=target,
        parameters=dict(ctx.params),
        window=_window(ctx.series, len(ctx.closed)),
        evidence=Evidence(
            observed_facts=facts,
            calculations=_rr_calc(ctx.params) if action != "WAIT" else [],
            interpretations=interpretations,
            conflicting_evidence=conflicts,
            missing_inputs=missing,
            evidence_strength=strength,
            evidence_strength_reason=reason,
        ),
        limitations=[
            "market-on-close entry assumption (backtests fill at next-bar open)",
            "squeeze detection uses the bandwidth percentile within the supplied window",
        ],
        invalidation=(
            "a close back inside the bands after the expansion bar invalidates "
            "the breakout"
        ),
        notes=notes,
    )


@_register("ema_pullback")
def _ema_pullback(ctx: _Context) -> Decision:
    """Trend continuation on a pullback that touched the EMA (catalog 1.0.0)."""
    params = ctx.params
    closes = ctx.closes
    close = closes[-1]
    atr = _atr_value(ctx)
    trend = ctx.structure["trend"]
    assert isinstance(trend, dict)
    trend_state = str(trend["state"])
    momentum = ctx.structure["momentum"]
    assert isinstance(momentum, dict)
    momentum_direction = str(momentum["direction"])

    ema_fast = ema(closes, int(params["trend_ema_fast"]))[-1]
    ema_slow = ema(closes, int(params["trend_ema_slow"]))[-1]
    pullback_period = int(params["pullback_ema"])
    ema_pullback_series = ema(closes, pullback_period)
    ema_now = ema_pullback_series[-1]
    if ema_fast is None or ema_slow is None or ema_now is None:
        raise InvalidInputError("EMA window longer than the candle series")

    facts: list[str] = [
        f"last close {close}",
        f"structure trend {trend_state}, momentum {momentum_direction}",
        f"EMA({int(params['trend_ema_fast'])}) {ema_fast:.6g} vs "
        f"EMA({int(params['trend_ema_slow'])}) {ema_slow:.6g}",
        f"pullback EMA({pullback_period}) now {ema_now:.6g}",
        f"ATR {atr:.6g}",
    ]
    interpretations: list[str] = []
    conflicts: list[str] = []
    action: Action = "WAIT"
    strength: EvidenceStrength = "weak"
    reason = "no trend-pullback setup"
    entry: float | None = None
    stop: float | None = None
    target: float | None = None

    bull_trend = trend_state == "up" and ema_fast > ema_slow
    bear_trend = trend_state == "down" and ema_fast < ema_slow
    if not bull_trend and not bear_trend:
        if trend_state == "ranging":
            conflicts.append(
                "pullback entries require a trend; structure reports ranging"
            )
        elif trend_state == "insufficient":
            interpretations.append("structure evidence insufficient for a trend")
        else:
            conflicts.append(
                f"structure trend {trend_state} conflicts with EMA alignment"
            )

    lookback = int(params["pullback_lookback"])
    touched_index: int | None = None
    if bull_trend or bear_trend:
        for j in range(len(closes) - 1, max(pullback_period - 2, len(closes) - 1 - lookback), -1):
            ema_j = ema_pullback_series[j]
            candle_j = ctx.closed[j]
            if ema_j is None:
                continue
            if bull_trend and candle_j.low <= ema_j:
                touched_index = j
                break
            if bear_trend and candle_j.high >= ema_j:
                touched_index = j
                break
        if touched_index is None:
            interpretations.append(
                f"no pullback touched the EMA within {lookback} bars - the dip "
                "did not reach the mean (not this setup)"
            )
        else:
            facts.append(f"pullback touched the EMA at bar {touched_index}")
            resumed = close > ema_now if bull_trend else close < ema_now
            if not resumed:
                interpretations.append(
                    "pullback touched but price has not resumed beyond the EMA"
                )
            elif bull_trend and momentum_direction == "falling":
                conflicts.append("momentum falling while resuming a long pullback")
            elif bear_trend and momentum_direction == "rising":
                conflicts.append("momentum rising while resuming a short pullback")
            else:
                action = "BUY" if bull_trend else "SELL"
                strength = "strong"
                reason = (
                    "established trend with a real EMA touch and resumption"
                )

    if action != "WAIT":
        entry = close
        buffer = float(params["stop_buffer_atr"])
        window = ctx.closed[max(0, len(ctx.closed) - 1 - lookback):]
        if action == "BUY":
            extreme = min(c.low for c in window)
            stop = extreme - buffer * atr
            risk = entry - stop
            target = entry + float(params["target_r"]) * risk
        else:
            extreme = max(c.high for c in window)
            stop = extreme + buffer * atr
            risk = stop - entry
            target = entry - float(params["target_r"]) * risk

    vol_note = _volume_limitation(ctx.series)
    notes: list[str] = []
    if vol_note:
        notes.append(vol_note)

    return Decision(
        action=action,
        strategy_kind=ctx.definition.kind,
        strategy_version=ctx.definition.version,
        regime_assessment=trend_state,
        entry=entry,
        stop=stop,
        target=target,
        parameters=dict(ctx.params),
        window=_window(ctx.series, len(ctx.closed)),
        evidence=Evidence(
            observed_facts=facts,
            calculations=_rr_calc(ctx.params) if action != "WAIT" else [],
            interpretations=interpretations,
            conflicting_evidence=conflicts,
            evidence_strength=strength,
            evidence_strength_reason=reason,
        ),
        limitations=[
            "market-on-close entry assumption (backtests fill at next-bar open)",
            "the EMA touch uses the EMA value of the touching bar (not the current EMA)",
        ],
        invalidation=(
            "a close beyond the pullback extreme against the position, or "
            "trend invalidation"
        ),
        notes=notes,
    )


def available_strategies() -> list[dict[str, object]]:
    return [definition.descriptor() for definition in CATALOG.values()]
