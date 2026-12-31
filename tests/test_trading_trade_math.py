"""Single-trade arithmetic: notional, margin, P&L, costs, compounding."""

from __future__ import annotations

from decimal import Decimal

import pytest

from moneypulator.errors import InvalidInputError
from moneypulator.trading import trade_math
from moneypulator.trading.instruments import InstrumentSpec

from .conftest import eurusd_spec, usdjpy_spec


@pytest.fixture()
def eurusd() -> InstrumentSpec:
    return InstrumentSpec.model_validate(eurusd_spec())


@pytest.fixture()
def usdjpy() -> InstrumentSpec:
    return InstrumentSpec.model_validate(usdjpy_spec())


class TestNotionalAndMargin:
    def test_notional_forex(self, eurusd: InstrumentSpec):
        # 1 lot EURUSD at 1.0842 -> 108,420 USD.
        assert trade_math.notional_exposure(eurusd, "1", "1.0842") == Decimal("108420")

    def test_notional_converted_cross(self, usdjpy: InstrumentSpec):
        # 1 lot USDJPY at 155.00 -> 15,500,000 JPY -> 100,000 USD at the supplied rate.
        value = trade_math.notional_exposure(usdjpy, "1", "155.000")
        assert value == Decimal("15500000") * Decimal("0.006451612903225806")

    def test_margin_30x(self, eurusd: InstrumentSpec):
        assert trade_math.margin_required(eurusd, "1", "1.0842", 30) == Decimal("3614")

    def test_leverage_bounds_enforced(self, eurusd: InstrumentSpec):
        with pytest.raises(InvalidInputError):
            trade_math.margin_required(eurusd, "1", "1.0842", 0.5)
        with pytest.raises(InvalidInputError):
            trade_math.margin_required(eurusd, "1", "1.0842", 1000)


class TestPnl:
    def test_long_pip_gain(self, eurusd: InstrumentSpec):
        # 1 lot long 1.0842 -> 1.0852 = 10 pips = 100 USD.
        assert trade_math.pnl(eurusd, "long", "1", "1.0842", "1.0852") == Decimal(100)

    def test_short_loss(self, eurusd: InstrumentSpec):
        assert trade_math.pnl(eurusd, "short", "1", "1.0842", "1.0852") == Decimal(-100)

    def test_fractional_volume(self, eurusd: InstrumentSpec):
        assert trade_math.pnl(eurusd, "long", "0.5", "1.0842", "1.0852") == Decimal(50)

    def test_cross_pair_pnl_converted(self, usdjpy: InstrumentSpec):
        # 1 lot long 155.00 -> 155.10 = 10 pips = 10,000 JPY -> 64.516... USD.
        value = trade_math.pnl(usdjpy, "long", "1", "155.000", "155.100")
        assert value == Decimal("10000") * Decimal("0.006451612903225806")

    def test_exit_off_tick_grid_rejected(self, eurusd: InstrumentSpec):
        with pytest.raises(InvalidInputError):
            trade_math.pnl(eurusd, "long", "1", "1.0842", "1.085235")  # half-tick price

    def test_decimal_exactness(self, eurusd: InstrumentSpec):
        # 0.1 + 0.2 style check: fractional pips stay exact in Decimal.
        value = trade_math.pnl(eurusd, "long", "1.1", "1.0800", "1.0803")
        assert value == Decimal("0.0003") * Decimal(100000) * Decimal("1.1")


class TestRiskReward:
    def test_rr_ratio(self):
        rr = trade_math.risk_reward("1.0842", "1.0822", "1.0902", "long")
        assert rr["risk_distance"] == Decimal("0.0020")
        assert rr["reward_distance"] == Decimal("0.0060")
        assert rr["ratio"] == Decimal(3)

    def test_short_rr(self):
        rr = trade_math.risk_reward("1.0842", "1.0862", "1.0782", "short")
        assert rr["ratio"] == Decimal(3)

    def test_stop_on_wrong_side_rejected(self):
        with pytest.raises(InvalidInputError):
            trade_math.risk_reward("1.0842", "1.0862", "1.0902", "long")

    def test_stop_equals_entry_rejected(self):
        with pytest.raises(InvalidInputError):
            trade_math.risk_reward("1.0842", "1.0842", "1.0902", "long")


class TestCosts:
    def test_spread_cost_round_trip(self, eurusd: InstrumentSpec):
        # 1 pip spread on 1 lot = 10 USD (paid once per round trip).
        assert trade_math.spread_cost(eurusd, "1", "0.0001") == Decimal(10)

    def test_commission_per_lot(self):
        assert trade_math.commission_cost("0.5", "7") == Decimal("3.5")

    def test_commission_pct_of_notional(self, eurusd: InstrumentSpec):
        value = trade_math.commission_pct_cost(eurusd, "1", "1.0842", "0.0002")
        assert value == Decimal("108420") * Decimal("0.0002")

    def test_swap_over_nights(self):
        assert trade_math.swap_cost("1", 3, "-2.5") == Decimal("-7.5")

    def test_negative_spread_rejected(self, eurusd: InstrumentSpec):
        with pytest.raises(InvalidInputError):
            trade_math.spread_cost(eurusd, "1", "-0.0001")


class TestReturns:
    def test_pct_return(self):
        assert trade_math.pct_return("25", "1000") == Decimal("0.025")

    def test_compounding_exact(self):
        path = trade_math.compound(1000, ["0.1", "0.1", "-0.05"])
        assert path == [Decimal(1000), Decimal(1100), Decimal(1210), Decimal("1149.5")]

    def test_compound_rejects_total_loss_return(self):
        with pytest.raises(InvalidInputError):
            trade_math.compound(1000, ["-1.0"])
