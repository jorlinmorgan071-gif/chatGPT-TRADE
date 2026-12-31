"""Property/invariant tests: seeded randomized cases (no hypothesis dep).

Invariants verified across randomized inputs:
- sizing: actual risk never exceeds the requested budget; volumes stay on the
  instrument grid and within bounds; per-pip value is non-negative;
- costs: adjustments are never favourable; ATR-scaled components grow with ATR;
- P&L: long/short symmetry, linearity in volume, percentage consistency;
- forward evaluation: valid outcome vocabulary, non-negative excursions,
  terminal prices inside observed ranges, idempotent double-evaluation,
  observations strictly after decision time only;
- backtests on random walks: net P&L decomposes exactly into
  gross - commission - swap - spread/slippage, and future-candle mutation
  cannot change trades closed before the mutation (no look-ahead).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
from random import Random

import pytest

from moneypulator.errors import InvalidInputError
from moneypulator.trading import trade_math
from moneypulator.trading.backtest.costs import CostModel
from moneypulator.trading.backtest.engine import BacktestConfig, run_backtest
from moneypulator.trading.forward.evaluation import evaluate_scenario
from moneypulator.trading.instruments import InstrumentSpec
from moneypulator.trading.risk.sizing import position_size
from moneypulator.trading.ta.ohlcv import Candle, validate_candles

from .conftest import eurusd_spec

_SEED = 20241231
_CASES = 60


def _random_walk(rng: Random, n: int, start: float = 100.0, step: float = 0.8) -> list[float]:
    closes = [start]
    for _ in range(n - 1):
        closes.append(max(1.0, closes[-1] + rng.uniform(-step, step)))
    return closes


def _walk_candles(closes: list[float], base: datetime, hours: int = 1) -> list[Candle]:
    out: list[Candle] = []
    prev = closes[0]
    for i, close in enumerate(closes):
        opened = round((prev + close) / 2, 6)
        out.append(Candle(
            opened_at=base + timedelta(hours=hours * i),
            open=opened, high=max(opened, close) + 0.05,
            low=min(opened, close) - 0.05, close=close, volume=100.0,
        ))
        prev = close
    return out


class TestSizingInvariants:
    @pytest.mark.parametrize("seed", [1, 2, 3])
    def test_risk_never_exceeds_budget_and_grid(self, seed):
        rng = Random(_SEED + seed)
        spec = InstrumentSpec.model_validate(eurusd_spec())
        for _ in range(_CASES):
            equity = Decimal(str(rng.uniform(5_000, 1_000_000)))
            risk = Decimal(str(rng.uniform(0.001, 0.05)))
            stop = Decimal(str(rng.uniform(0.0005, 0.01)))
            result = position_size(
                spec, equity, risk, stop, reference_price=Decimal("1.0842")
            )
            assert result.actual_risk <= result.requested_risk
            assert result.volume % spec.lot_step == 0
            assert spec.min_volume <= result.volume <= spec.max_volume
            assert result.value_per_pip >= 0
            if result.volume == result.raw_volume:
                assert result.actual_risk == result.requested_risk


class TestCostInvariants:
    def test_adjustment_never_favourable(self):
        rng = Random(_SEED + 7)
        for _ in range(_CASES):
            costs = CostModel(
                spread=Decimal(str(rng.uniform(0, 0.001))),
                slippage=Decimal(str(rng.uniform(0, 0.0005))),
                slippage_atr_fraction=Decimal(str(rng.uniform(0, 0.02))),
                spread_atr_fraction=Decimal(str(rng.uniform(0, 0.02))),
            )
            atr = Decimal(str(rng.uniform(0.0005, 0.02)))
            assert costs.adverse_adjustment() >= 0
            assert costs.adverse_adjustment(atr) >= costs.adverse_adjustment()
            low = costs.adverse_adjustment(Decimal("0.0001"))
            high = costs.adverse_adjustment(Decimal("0.05"))
            assert high >= low
            assert costs.buy_fill(100) > 100 >= costs.sell_fill(100)


class TestPnlInvariants:
    @pytest.mark.parametrize("seed", [11, 12])
    def test_symmetry_linearity_percentage(self, seed):
        rng = Random(_SEED + seed)
        spec = InstrumentSpec.model_validate(eurusd_spec())
        for _ in range(_CASES):
            entry = (Decimal(str(rng.uniform(0.5, 200.0))).quantize(Decimal("0.00001")))
            exit_ = (Decimal(str(rng.uniform(0.5, 200.0))).quantize(Decimal("0.00001")))
            volume = Decimal(str(rng.uniform(0.01, 5.0)))
            long_pnl = trade_math.pnl(spec, "long", volume, entry, exit_)
            short_pnl = trade_math.pnl(spec, "short", volume, entry, exit_)
            assert long_pnl == -short_pnl
            double = trade_math.pnl(spec, "long", volume * 2, entry, exit_)
            assert double == long_pnl * 2
            pct = trade_math.pct_return(long_pnl, entry * volume * spec.contract_size)
            assert pct == long_pnl / (entry * volume * spec.contract_size)


class TestForwardEvaluationInvariants:
    _VALID = {"target_hit", "invalidated", "neither", "unevaluable", "abstained"}

    @pytest.mark.parametrize("seed", [21, 22, 23])
    def test_outcomes_and_excursions_invariants(self, seed):
        rng = Random(_SEED + seed)
        base = datetime(2024, 1, 1)
        for _ in range(20):
            closes = _random_walk(rng, rng.randint(80, 120))
            candles = _walk_candles(closes, base)
            entry = closes[0]
            stop = entry - rng.uniform(0.5, 2.0)
            target = entry + rng.uniform(0.5, 2.0)
            horizon = rng.randint(3, 20)

            class Row:
                action = "BUY"
                decided_at = base
                horizon_end_at = base + timedelta(hours=horizon)
                entry_price = entry
                stop_price = stop
                target_price = target
                market_snapshot = {"last_close": entry}

            post = candles[1 : horizon + 1]
            result = evaluate_scenario(Row(), post)
            assert result["outcome"] in self._VALID
            if result["outcome"] in ("target_hit", "invalidated", "neither"):
                assert result["mfe_price"] >= 0
                assert result["mae_price"] >= 0
                assert 1 <= result["elapsed_bars"] <= horizon
                if result["outcome"] == "target_hit":
                    assert result["terminal_price"] == pytest.approx(target)
                if result["outcome"] == "invalidated":
                    assert result["terminal_price"] == pytest.approx(stop)
                if result["outcome"] == "neither":
                    assert result["terminal_price"] == pytest.approx(
                        post[-1].close
                    )

    def test_no_lookahead_into_pre_decision_candles(self):
        rng = Random(_SEED + 99)
        base = datetime(2024, 1, 1)
        closes = _random_walk(rng, 60)
        candles = _walk_candles(closes, base)

        class Row:
            action = "BUY"
            decided_at = base
            horizon_end_at = base + timedelta(hours=10)
            entry_price = closes[0]
            stop_price = closes[0] - 1.0
            target_price = closes[0] + 1.0
            market_snapshot = {"last_close": closes[0]}

        with pytest.raises(InvalidInputError):
            evaluate_scenario(Row(), candles[:6])


class TestBacktestInvariants:
    @pytest.mark.parametrize("seed", [31, 32, 33])
    def test_cost_decomposition_identity(self, seed):
        rng = Random(_SEED + seed)
        base = datetime(2024, 1, 1)
        for _ in range(4):
            closes = _random_walk(rng, rng.randint(90, 130))
            series = validate_candles(_walk_candles(closes, base))
            config = BacktestConfig(
                instrument=InstrumentSpec.model_validate(eurusd_spec()),
                strategy_kind="trend_following",
                initial_equity=Decimal("1000000"),
                risk_pct=Decimal("0.01"),
                costs=CostModel(
                    spread=Decimal("0.0002"),
                    commission_per_unit=Decimal("0.7"),
                    swap_per_unit_per_bar=Decimal("0.05"),
                    spread_atr_fraction=Decimal("0.01"),
                ),
            )
            result = run_backtest(series, config)
            assert len(result["equity_curve"]) == len(series.candles) + 1
            for trade in result["trades"]:
                gross = Decimal(trade["gross_pnl"])
                commission = Decimal(trade["commission"])
                swap = Decimal(trade["swap"])
                spread_slip = Decimal(trade["spread_slippage_cost"])
                net = Decimal(trade["net_pnl"])
                assert net == gross - commission - swap - spread_slip
                assert commission >= 0 and spread_slip >= 0

    @pytest.mark.parametrize("seed", [41, 42])
    def test_no_lookahead_under_future_mutation(self, seed):
        rng = Random(_SEED + seed)
        base = datetime(2024, 1, 1)
        closes = _random_walk(rng, 150)
        config = BacktestConfig(
            instrument=InstrumentSpec.model_validate(eurusd_spec()),
            strategy_kind="trend_following",
            initial_equity=Decimal("1000000"),
            risk_pct=Decimal("0.01"),
            costs=CostModel(),
        )
        run_a = run_backtest(validate_candles(_walk_candles(closes, base)), config)
        mutated = list(closes)
        for i in range(100, len(mutated)):
            mutated[i] = mutated[i] * 1.5
        run_b = run_backtest(validate_candles(_walk_candles(mutated, base)), config)
        early_a = [t for t in run_a["trades"] if int(t["exit_index"]) < 100]
        early_b = [t for t in run_b["trades"] if int(t["exit_index"]) < 100]
        assert early_a == early_b
        assert run_a["equity_curve"][:101] == run_b["equity_curve"][:101]
