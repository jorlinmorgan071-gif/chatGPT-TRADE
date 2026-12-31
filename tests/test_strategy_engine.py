"""Strategy evaluation: baselines, WAIT paths, evidence separation, determinism."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from moneypulator.errors import InvalidInputError
from moneypulator.trading.strategy.catalog import list_definitions
from moneypulator.trading.strategy.engine import evaluate_strategy
from moneypulator.trading.ta.indicators import atr, bollinger
from moneypulator.trading.ta.ohlcv import Candle, validate_candles
from moneypulator.trading.ta.structure import market_structure


def seg(a: float, b: float, steps: int) -> list[float]:
    return [a + (b - a) * (i + 1) / steps for i in range(steps)]


def stair(closes: list[float], *, wick: float = 0.05,
          volumes: float | None = 100.0) -> list[Candle]:
    base = datetime(2024, 1, 1)
    out: list[Candle] = []
    prev = closes[0]
    for i, close in enumerate(closes):
        opened = (prev + close) / 2
        out.append(Candle(opened_at=base + timedelta(hours=i),
                          open=round(opened, 10),
                          high=max(opened, close) + wick,
                          low=min(opened, close) - wick,
                          close=close, volume=volumes))
        prev = close
    return out


# --- deterministic price paths ------------------------------------------------ #

UP_STAIRCASE = (                       # 71 candles, structure "up"
    seg(10.0, 11.0, 10) + seg(11.0, 10.4, 6)
    + seg(10.4, 11.5, 11) + seg(11.5, 11.0, 5)
    + seg(11.0, 12.0, 10) + seg(12.0, 11.6, 4)
    + seg(11.6, 12.4, 20) + seg(12.4, 12.5, 5)
)
def expanding_osc(cycles: int, bars: int = 5, step: float = 0.05) -> list[float]:
    """Expanding oscillation: higher peaks AND lower lows (mixed -> ranging)."""
    out: list[float] = []
    level = 10.0
    for k in range(1, cycles + 1):
        high = 10.2 + step * k
        low = 10.0 - step * k
        out += seg(level, high, bars)
        out += seg(high, low, bars)
        level = low
    return out


RANGING = expanding_osc(8) + seg(9.65, 10.3, 5)      # 85 candles, structure ranging
MR_BUY = (                                           # ranging + accelerating decline
    expanding_osc(6) + [9.6, 9.4, 9.2, 9.0, 8.8, 8.3, 7.8, 7.3, 6.8, 6.0]
)


class TestTrendFollowing:
    def test_buy_on_uptrend(self):
        candles = stair(UP_STAIRCASE)
        series = validate_candles(candles)
        decision = evaluate_strategy("trend_following", series)
        assert decision.action == "BUY"
        assert decision.entry == pytest.approx(candles[-1].close)
        atr_value = atr(candles, 14)[-1]
        assert atr_value is not None
        assert decision.stop == pytest.approx(decision.entry - 2.0 * atr_value)
        assert decision.target is None
        assert decision.evidence.evidence_strength == "strong"
        assert decision.evidence.conflicting_evidence == []
        assert decision.regime_assessment == "up"
        assert "EMA(20)" in decision.evidence.observed_facts[1]

    def test_wait_with_conflict_on_ranging(self):
        decision = evaluate_strategy("trend_following", validate_candles(stair(RANGING)))
        assert decision.action == "WAIT"
        assert decision.regime_assessment == "ranging"
        conflicts = decision.evidence.conflicting_evidence
        assert any("conflicts with structure trend ranging" in c for c in conflicts)

    def test_insufficient_data_is_wait(self):
        decision = evaluate_strategy("trend_following",
                                     validate_candles(stair(seg(10.0, 11.0, 30))))
        assert decision.action == "WAIT"
        assert any("insufficient closed candles" in m
                   for m in decision.evidence.missing_inputs)
        assert decision.evidence.evidence_strength == "weak"


class TestMeanReversion:
    def test_buy_at_lower_band_with_oversold_rsi(self):
        candles = stair(MR_BUY)
        series = validate_candles(candles)
        decision = evaluate_strategy("mean_reversion", series)
        assert decision.action == "BUY"
        assert decision.entry == pytest.approx(candles[-1].close)
        atr_value = atr(candles, 14)[-1]
        assert atr_value is not None
        assert decision.stop == pytest.approx(decision.entry - 1.0 * atr_value)
        middle = bollinger([c.close for c in candles], period=20, std_devs=2.0).middle[-1]
        assert middle is not None
        assert decision.target == pytest.approx(middle)
        assert decision.evidence.evidence_strength == "strong"

    def test_sell_mirror(self):
        mirrored = [20.0 - c for c in MR_BUY]
        decision = evaluate_strategy("mean_reversion", validate_candles(stair(mirrored)))
        assert decision.action == "SELL"
        assert decision.stop is not None and decision.stop > decision.entry

    def test_wait_in_trending_regime(self):
        decision = evaluate_strategy("mean_reversion",
                                     validate_candles(stair(UP_STAIRCASE)))
        assert decision.action == "WAIT"
        assert any("requires a ranging regime" in c
                   for c in decision.evidence.conflicting_evidence)


class TestMomentumBreakout:
    def _closes(self) -> list[float]:
        return seg(9.0, 10.0, 20) + seg(10.0, 11.0, 10) \
            + seg(11.0, 10.4, 6) + seg(10.4, 12.6, 30)

    def test_buy_on_volume_confirmed_breakout(self):
        candles = stair(self._closes())
        for candle in candles[-5:]:
            candle.volume = 300.0
        series = validate_candles(candles)
        decision = evaluate_strategy("momentum_breakout", series)
        assert decision.action == "BUY"
        assert decision.entry == pytest.approx(candles[-1].close)
        structure = market_structure(series)
        zones = structure["support_resistance_zones"]
        assert isinstance(zones, list)
        broken = [z for z in zones if z["kind"] == "resistance"
                  and candles[-1].close > float(z["upper"])]
        assert broken, "construction must break a resistance zone"
        zone = max(broken, key=lambda z: int(z["origin_index"]))
        atr_value = atr(candles, 14)[-1]
        assert atr_value is not None
        assert decision.stop == pytest.approx(float(zone["lower"]) - 0.25 * atr_value)
        risk = decision.entry - decision.stop
        assert decision.target == pytest.approx(decision.entry + 2.0 * risk)
        assert decision.evidence.evidence_strength == "strong"

    def test_wait_without_volume_data(self):
        candles = stair(self._closes(), volumes=None)
        decision = evaluate_strategy("momentum_breakout", validate_candles(candles))
        assert decision.action == "WAIT"
        assert any("volume evidence unavailable" in m
                   for m in decision.evidence.missing_inputs)

    def test_wait_breakout_without_volume_expansion(self):
        candles = stair(self._closes())   # constant volume -> relative ~ 1.0
        decision = evaluate_strategy("momentum_breakout", validate_candles(candles))
        assert decision.action == "WAIT"
        assert any("without required volume expansion" in c
                   for c in decision.evidence.conflicting_evidence)


class TestBreakoutRetest:
    def _closes(self) -> list[float]:
        return seg(9.0, 10.0, 38) + seg(10.0, 11.0, 10) \
            + seg(11.0, 10.4, 6) + seg(10.4, 12.5, 11)

    def test_buy_after_held_retest(self):
        candles = stair(self._closes())
        candles.append(Candle(
            opened_at=candles[-1].opened_at + timedelta(hours=1),
            open=12.4, high=12.45, low=11.0, close=12.0, volume=100.0,
        ))
        decision = evaluate_strategy("breakout_retest", validate_candles(candles))
        assert decision.action == "BUY"
        assert decision.entry == pytest.approx(12.0)
        assert decision.stop is not None and decision.stop < 11.0
        assert decision.evidence.evidence_strength == "strong"

    def test_wait_when_retest_pending_is_a_hypothesis(self):
        candles = stair(self._closes())   # no hammer: breakout, retest pending
        decision = evaluate_strategy("breakout_retest", validate_candles(candles))
        assert decision.action == "WAIT"
        assert any("retest is PENDING" in h for h in decision.evidence.hypotheses)
        assert "this is not a signal" in decision.evidence.hypotheses[0]


class TestFramework:
    def test_unknown_kind_rejected_with_available(self):
        with pytest.raises(InvalidInputError) as err:
            evaluate_strategy("nonexistent", validate_candles(stair(UP_STAIRCASE)))
        assert "available" in str(err.value.details)

    def test_unknown_parameter_rejected(self):
        with pytest.raises(InvalidInputError):
            evaluate_strategy("trend_following",
                               validate_candles(stair(UP_STAIRCASE)),
                               {"nope": 1})

    def test_parameter_bounds_enforced(self):
        with pytest.raises(InvalidInputError):
            evaluate_strategy("trend_following",
                              validate_candles(stair(UP_STAIRCASE)),
                              {"fast": 1})   # below minimum 2

    def test_overrides_applied(self):
        decision = evaluate_strategy("trend_following",
                                     validate_candles(stair(UP_STAIRCASE)),
                                     {"fast": 15, "stop_atr": 1.5})
        assert decision.parameters["fast"] == 15
        assert decision.parameters["stop_atr"] == pytest.approx(1.5)

    def test_deterministic_and_input_not_mutated(self):
        candles = stair(UP_STAIRCASE)
        snapshot = [c.close for c in candles]
        first = evaluate_strategy("trend_following", validate_candles(candles))
        second = evaluate_strategy("trend_following", validate_candles(candles))
        assert first.model_dump() == second.model_dump()
        assert [c.close for c in candles] == snapshot

    def test_incomplete_last_candle_excluded(self):
        candles = stair(UP_STAIRCASE)
        candles[-1].complete = False
        decision = evaluate_strategy("trend_following", validate_candles(candles))
        assert decision.window.incomplete_last_excluded is True
        assert decision.window.closed_candles == len(UP_STAIRCASE) - 1
        assert decision.window.last_opened_at == candles[-2].opened_at.isoformat()

    def test_no_probability_only_qualitative_strength(self):
        decision = evaluate_strategy("trend_following",
                                     validate_candles(stair(UP_STAIRCASE)))
        assert decision.evidence.probability is None
        assert "no calibrated probability" in decision.evidence.probability_note

    def test_catalog_lists_all_baselines(self):
        definitions = list_definitions()
        kinds = {d["kind"] for d in definitions}
        assert kinds == {"trend_following", "mean_reversion",
                         "momentum_breakout", "breakout_retest",
                         "volatility_squeeze", "ema_pullback"}
        for d in definitions:
            assert d["version"] == "1.0.0"
            assert d["parameters"] and d["regime_fit"]
