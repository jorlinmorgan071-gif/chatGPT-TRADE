"""Market structure analysis: swings, trend, zones, breakout/retest,
momentum and volatility regime, multi-timeframe context.

Every rule is stated explicitly and deterministic. Outputs separate
observed facts (levels, counts) from interpretations (trend state,
"divergent") and state their limitations (e.g. swings confirm only
``strength`` candles later; edge candles can never confirm).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from ...errors import InvalidInputError
from ..stats import median
from .indicators import atr as atr_series
from .indicators import ema
from .ohlcv import Candle, CandleSeries

_TREND_STATES = ("up", "down", "ranging", "insufficient")

_MOMENTUM_EMA_PERIOD = 9  # momentum_state default; kept in sync for precompute


@dataclass(frozen=True)
class StructurePrecompute:
    """Full-series structure inputs for the exact fast path (backtests).

    Built ONCE over the full closed-candle list; every prefix evaluation then
    reuses slices/filters of these values. Exactness rests on prefix
    invariance: ATR/EMA series are causal (tested), and swing points confirm
    strictly within their window, so prefix swings == full swings filtered by
    ``index + strength <= prefix_end``.
    """

    atr_full: list[float | None]
    swings_full: list[SwingPoint]
    ema_full: list[float | None]
    atr_period: int
    swing_strength: int
    #: Higher-timeframe trend classification (j-independent), or None.
    htf_trend: dict[str, object] | None = None

    def matches(self, closed: list[Candle], swing_strength: int, atr_period: int) -> bool:
        return (
            self.swing_strength == swing_strength
            and self.atr_period == atr_period
            and len(closed) <= len(self.atr_full)
        )


def precompute_structure(
    closed: list[Candle], *,
    swing_strength: int = 2,
    atr_period: int = 14,
    higher_timeframe: list[Candle] | None = None,
    htf_swing_strength: int = 3,
) -> StructurePrecompute:
    """Compute the full-series structure inputs once (fast-path source)."""
    closes = [c.close for c in closed]
    htf_trend: dict[str, object] | None = None
    if higher_timeframe is not None and len(higher_timeframe) >= 2 * htf_swing_strength + 1:
        htf_trend = classify_trend(
            find_swings(higher_timeframe, strength=htf_swing_strength)
        )
    return StructurePrecompute(
        atr_full=atr_series(closed, atr_period),
        swings_full=find_swings(closed, strength=swing_strength),
        ema_full=ema(closes, _MOMENTUM_EMA_PERIOD),
        atr_period=atr_period,
        swing_strength=swing_strength,
        htf_trend=htf_trend,
    )


@dataclass(frozen=True)
class SwingPoint:
    index: int
    price: float
    opened_at: datetime
    kind: str  # "high" | "low"


@dataclass(frozen=True)
class Zone:
    kind: str  # "support" | "resistance" | "supply" | "demand"
    lower: float
    upper: float
    origin_index: int
    origin_opened_at: datetime
    touches: int

    def as_dict(self) -> dict[str, object]:
        return {
            "kind": self.kind,
            "lower": self.lower,
            "upper": self.upper,
            "origin_index": self.origin_index,
            "origin_opened_at": self.origin_opened_at.isoformat(),
            "touches": self.touches,
        }


def find_swings(candles: list[Candle], *, strength: int = 2) -> list[SwingPoint]:
    """Confirmed swing highs/lows (fractal points).

    A swing high at index i requires ``high[i]`` strictly greater than the
    highs of the ``strength`` candles on each side; ties disqualify (a tie is
    not a pivot). Symmetric for swing lows. Candles within ``strength`` of
    either end can never be confirmed — structural recency is therefore
    delayed by ``strength`` candles and the LAST swing is always at least
    ``strength`` candles old.
    """
    if strength < 1:
        raise InvalidInputError(f"swing strength must be >= 1, got {strength}")
    if len(candles) < 2 * strength + 1:
        raise InvalidInputError(
            f"swing detection needs at least {2 * strength + 1} candles, "
            f"got {len(candles)}"
        )
    points: list[SwingPoint] = []
    for i in range(strength, len(candles) - strength):
        window = candles[i - strength : i + strength + 1]
        center = candles[i]
        if all(center.high > c.high for c in window if c is not center):
            points.append(SwingPoint(i, center.high, center.opened_at, "high"))
        if all(center.low < c.low for c in window if c is not center):
            points.append(SwingPoint(i, center.low, center.opened_at, "low"))
    return points


def classify_trend(swings: list[SwingPoint]) -> dict[str, object]:
    """Trend state from the last two swing highs and lows (Dow structure).

    up = higher high AND higher low; down = lower high AND lower low;
    ranging = neither consistently. Fewer than two of either side is
    ``insufficient`` (honest, not a guess).
    """
    highs = [s for s in swings if s.kind == "high"]
    lows = [s for s in swings if s.kind == "low"]
    if len(highs) < 2 or len(lows) < 2:
        return {
            "state": "insufficient",
            "reason": (
                f"need at least 2 swing highs and 2 swing lows, have "
                f"{len(highs)} highs / {len(lows)} lows"
            ),
            "last_highs": [s.price for s in highs[-2:]],
            "last_lows": [s.price for s in lows[-2:]],
        }
    h_prev, h_last = highs[-2].price, highs[-1].price
    l_prev, l_last = lows[-2].price, lows[-1].price
    if h_last > h_prev and l_last > l_prev:
        state = "up"
    elif h_last < h_prev and l_last < l_prev:
        state = "down"
    else:
        state = "ranging"
    return {
        "state": state,
        "reason": (
            f"highs {h_prev} -> {h_last}, lows {l_prev} -> {l_last} "
            f"({'higher' if h_last > h_prev else 'lower'} highs, "
            f"{'higher' if l_last > l_prev else 'lower'} lows)"
        ),
        "last_highs": [h_prev, h_last],
        "last_lows": [l_prev, l_last],
    }


def support_resistance_zones(candles: list[Candle], swings: list[SwingPoint],
                             atr_value: float, *, max_zones: int = 3) -> list[Zone]:
    """Zones around recent swing levels, tolerance 0.25 * ATR each side.

    Touches count candles whose extreme reaches into the zone (excluding the
    swing origin itself).
    """
    if atr_value <= 0:
        raise InvalidInputError(f"ATR must be positive, got {atr_value}")
    tolerance = 0.25 * atr_value
    zones: list[Zone] = []
    for kind, price_key in (("resistance", "high"), ("support", "low")):
        levels = [s for s in swings if s.kind == price_key][-max_zones:]
        for swing in levels:
            level = swing.price
            lower, upper = level - tolerance, level + tolerance
            touches = 0
            for j, candle in enumerate(candles):
                if j == swing.index:
                    continue
                if kind == "resistance" and candle.high >= lower:
                    touches += 1
                if kind == "support" and candle.low <= upper:
                    touches += 1
            zones.append(Zone(kind, lower, upper, swing.index, swing.opened_at, touches))
    return zones


def supply_demand_zones(candles: list[Candle], atr_value: float, *,
                        max_zones: int = 3) -> list[Zone]:
    """Simplified base+impulse zones.

    A demand zone is the range of a narrow base candle (range <= 0.5*ATR)
    immediately followed by an impulsive up candle (body >= 1.0*ATR);
    supply is the mirror. This is a documented simplification of the
    full drop-base-rally taxonomy, NOT a claim about real order flow.
    """
    if atr_value <= 0:
        raise InvalidInputError(f"ATR must be positive, got {atr_value}")
    zones: list[Zone] = []
    demand: list[Zone] = []
    supply: list[Zone] = []
    for i in range(len(candles) - 1):
        base, impulse = candles[i], candles[i + 1]
        if base.high - base.low > 0.5 * atr_value:
            continue
        body = abs(impulse.close - impulse.open)
        if body < 1.0 * atr_value:
            continue
        zone = Zone(
            kind="demand" if impulse.close > impulse.open else "supply",
            lower=base.low,
            upper=base.high,
            origin_index=i,
            origin_opened_at=base.opened_at,
            touches=1,
        )
        if zone.kind == "demand":
            demand.append(zone)
        else:
            supply.append(zone)
    for group in (demand, supply):
        for zone in group[-max_zones:]:
            zones.append(zone)
    return zones


def breakout_events(candles: list[Candle], zones: list[Zone]) -> list[dict[str, object]]:
    """Breakout of a zone by CLOSE, with subsequent retest / failure states.

    Up breakout: first close strictly above ``zone.upper`` after the origin.
    Retest: afterwards, a candle dips back to the zone (low <= upper) yet
    closes above ``upper``. Failure: a close back below ``lower``.
    Symmetric for support zones.
    """
    events: list[dict[str, object]] = []
    for zone in zones:
        if zone.kind not in ("support", "resistance"):
            continue
        up_break = zone.kind == "resistance"
        breakout_index: int | None = None
        retest_index: int | None = None
        failed = False
        for j in range(zone.origin_index + 1, len(candles)):
            close = candles[j].close
            if up_break:
                if breakout_index is None:
                    if close > zone.upper:
                        breakout_index = j
                        continue
                else:
                    if close < zone.lower:
                        failed = True
                        break
                    if retest_index is None and candles[j].low <= zone.upper and close > zone.upper:
                        retest_index = j
            else:
                if breakout_index is None:
                    if close < zone.lower:
                        breakout_index = j
                        continue
                else:
                    if close > zone.upper:
                        failed = True
                        break
                    if (
                        retest_index is None
                        and candles[j].high >= zone.lower
                        and close < zone.lower
                    ):
                        retest_index = j
        if breakout_index is None:
            continue
        events.append({
            "zone": zone.as_dict(),
            "direction": "up" if up_break else "down",
            "breakout_index": breakout_index,
            "breakout_opened_at": candles[breakout_index].opened_at.isoformat(),
            "breakout_close": candles[breakout_index].close,
            "retest_index": retest_index,
            "retest_opened_at": (
                candles[retest_index].opened_at.isoformat() if retest_index is not None else None
            ),
            "failed": failed,
            "bars_since_breakout": len(candles) - 1 - breakout_index,
        })
    return events


def volatility_regime(candles: list[Candle], *, atr_period: int = 14,
                      window: int = 100,
                      _atrs: list[float] | None = None) -> dict[str, object]:
    """ATR percentile regime: low (<30th pct), high (>70th), else normal.

    ``_atrs`` (fast path): the defined ATR values of THIS candle prefix,
    identical to what ``atr_series(candles, atr_period)`` would return -
    supplied so the caller avoids recomputation. Exactness: the ATR series
    is causal, so prefix values equal the full-series slice.
    """
    if len(candles) < atr_period:
        raise InvalidInputError(
            f"volatility regime needs at least {atr_period} candles, got {len(candles)}"
        )
    atrs = _atrs if _atrs is not None else [
        v for v in atr_series(candles, atr_period) if v is not None
    ]
    if len(atrs) < 10:
        raise InvalidInputError(
            f"volatility regime needs at least {atr_period + 9} candles, "
            f"got {len(candles)}"
        )
    current = atrs[-1]
    history = atrs[-(window + 1):-1] if len(atrs) > window else atrs[:-1]
    if not history:
        raise InvalidInputError("insufficient ATR history for regime classification")
    rank = sum(1 for v in history if v <= current) / len(history)
    regime = "low" if rank < 0.30 else "high" if rank > 0.70 else "normal"
    return {
        "regime": regime,
        "atr": current,
        "atr_period": atr_period,
        "percentile_rank": rank,
        "history_size": len(history),
        "note": (
            f"percentile of the latest ATR within {len(history)} prior ATR readings; "
            "thresholds 30/70"
        ) if len(history) < window else (
            f"percentile of the latest ATR within the last {window} ATR readings; "
            "thresholds 30/70"
        ),
    }


def momentum_state(closes: list[float], atr_value: float, *,
                   ema_period: int = 9, slope_bars: int = 5,
                   _ema_values: list[float | None] | None = None) -> dict[str, object]:
    """EMA slope normalised by ATR (per-bar drift measured in ATR units).

    ``_ema_values`` (fast path): the EMA series of this prefix - identical
    to ``ema(closes, ema_period)`` by causality.
    """
    if len(closes) < ema_period + slope_bars:
        raise InvalidInputError(
            f"momentum needs at least {ema_period + slope_bars} closes, "
            f"got {len(closes)}"
        )
    ema_values = _ema_values if _ema_values is not None else ema(closes, ema_period)
    latest = ema_values[-1]
    earlier = ema_values[-1 - slope_bars]
    if latest is None or earlier is None:
        raise InvalidInputError("insufficient EMA history for momentum")
    slope = (latest - earlier) / slope_bars
    normalized = slope / atr_value if atr_value > 0 else 0.0
    direction = "rising" if normalized > 0.1 else "falling" if normalized < -0.1 else "flat"
    return {
        "direction": direction,
        "ema_period": ema_period,
        "slope_per_bar": slope,
        "slope_in_atr_units": normalized,
        "threshold_atr_units": 0.1,
    }


def market_structure(series: CandleSeries, *,
                     swing_strength: int = 2,
                     atr_period: int = 14,
                     higher_timeframe: list[Candle] | None = None,
                     htf_swing_strength: int = 3,
                     _precomputed: StructurePrecompute | None = None) -> dict[str, object]:
    """Aggregate market-structure reading over a validated candle series.

    An incomplete last candle is excluded from every computation (indicators,
    swings, zones) — only CLOSED candles can support structure claims.

    ``_precomputed`` (Zhimski fast path, backtests): full-series ATR/swing/
    EMA inputs computed once over the same closed candles. Exactness rests on
    prefix invariance: the ATR/EMA series and the confirmed swing set of any
    prefix equal the corresponding slices/filters of the full series
    (indicators are causal; swings confirm only within the prefix).
    """
    closed = series.candles if series.last_complete else series.candles[:-1]
    minimum = max(20, atr_period + 10)
    if len(closed) < minimum:
        raise InvalidInputError(
            f"market structure needs at least {minimum} closed candles "
            f"(ATR history for regime classification), got {len(closed)}"
        )
    closes = [c.close for c in closed]
    if _precomputed is not None and _precomputed.matches(closed, swing_strength, atr_period):
        atrs = _precomputed.atr_full[: len(closed)]
        latest_atr = atrs[-1]
        if latest_atr is None:
            raise InvalidInputError("ATR undefined over the provided window")
        swings = [s for s in _precomputed.swings_full
                  if s.index + swing_strength <= len(closed) - 1]
        regime = volatility_regime(
            closed, atr_period=atr_period, _atrs=[v for v in atrs if v is not None]
        )
        momentum = momentum_state(
            closes, latest_atr, _ema_values=_precomputed.ema_full[: len(closed)]
        )
    else:
        atrs = atr_series(closed, atr_period)
        latest_atr = atrs[-1]
        if latest_atr is None:
            raise InvalidInputError("ATR undefined over the provided window")
        swings = find_swings(closed, strength=swing_strength)
        regime = volatility_regime(closed, atr_period=atr_period)
        momentum = momentum_state(closes, latest_atr)
    trend = classify_trend(swings)
    sr_zones = support_resistance_zones(closed, swings, latest_atr)
    sd_zones = supply_demand_zones(closed, latest_atr)
    breakouts = breakout_events(closed, sr_zones)

    mtf: dict[str, object] | None = None
    cached_htf = _precomputed.htf_trend if _precomputed is not None else None
    if cached_htf is not None:
        htf_trend = cached_htf
    elif higher_timeframe is not None and len(higher_timeframe) >= 2 * htf_swing_strength + 1:
        htf_trend = classify_trend(
            find_swings(higher_timeframe, strength=htf_swing_strength)
        )
    else:
        htf_trend = None
    if htf_trend is not None:
        agreement = (
            "aligned" if htf_trend["state"] in ("up", "down")
            and htf_trend["state"] == trend["state"] else
            "divergent" if htf_trend["state"] in ("up", "down")
            and trend["state"] in ("up", "down") else "unclassified"
        )
        mtf = {
            "trend": htf_trend,
            "agreement_with_current_timeframe": agreement,
            "note": "caller-supplied higher-timeframe candles; direction agreement only",
        }

    return {
        "window": {
            "closed_candles": len(closed),
            "incomplete_last_excluded": not series.last_complete,
            "first_opened_at": closed[0].opened_at.isoformat(),
            "last_opened_at": closed[-1].opened_at.isoformat(),
        },
        "parameters": {
            "swing_strength": swing_strength,
            "atr_period": atr_period,
            "zone_tolerance_atr": 0.25,
            "supply_demand_base_max_atr": 0.5,
            "supply_demand_impulse_min_atr": 1.0,
        },
        "trend": trend,
        "swings": {
            "count": len(swings),
            "last_six": [
                {"index": s.index, "kind": s.kind, "price": s.price,
                 "opened_at": s.opened_at.isoformat()}
                for s in swings[-6:]
            ],
            "confirmation_delay_bars": swing_strength,
        },
        "support_resistance_zones": [z.as_dict() for z in sr_zones],
        "supply_demand_zones": [z.as_dict() for z in sd_zones],
        "breakouts": breakouts,
        "volatility_regime": regime,
        "momentum": momentum,
        "multi_timeframe": mtf,
        "observed_facts": {
            "median_close": median(closes),
            "last_close": closes[-1],
            "atr": latest_atr,
            "volume_valid": series.volume_valid,
        },
        "limitations": [
            "swing points confirm only after swing_strength candles — the most recent "
            f"{swing_strength} candles can hold unconfirmed pivots",
            "supply/demand zones use the simplified base+impulse definition, not the "
            "full drop-base-rally taxonomy",
            "structure claims are valid only for the supplied observation window",
        ],
        "invalidation": (
            "a close beyond the last swing against the stated trend invalidates the "
            "trend reading; zone breakouts by close invalidate those zones"
        ),
    }
