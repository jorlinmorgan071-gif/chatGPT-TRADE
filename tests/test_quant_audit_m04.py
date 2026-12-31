"""Quant correctness audit (Mission 04): defect fixes + portfolio quant.

Covers the audit findings:
- zero-volume orders now REJECTED (previously a min_volume=0 instrument
  accepted a snapped-to-zero position carrying zero risk);
- price/volume precision must express the tick/lot grids;
- breakeven/drawdown semantics pinned as documented behaviour;
- portfolio quant: exposure, concentration, currency buckets, aggregate
  and correlation-adjusted risk, margin utilisation, daily loss, drawdown.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from moneypulator.errors import InvalidInputError
from moneypulator.trading import stats
from moneypulator.trading.instruments import InstrumentSpec
from moneypulator.trading.portfolio import (
    PortfolioPosition,
    aggregate_risk,
    daily_loss_status,
    drawdown_status,
    margin_utilization,
    portfolio_exposure,
    position_notional,
    position_risk,
)
from moneypulator.trading.risk.sizing import position_size

from .conftest import eurusd_spec

XAU = {
    "symbol": "XAUUSD", "asset_class": "metal", "base": "XAU", "quote": "USD",
    "contract_size": "100", "tick_size": "0.01", "pip_size": "0.1",
    "lot_step": "0.01", "min_volume": "0.01", "max_volume": "50",
    "price_precision": 2, "volume_precision": 2,
    "account_currency": "USD", "quote_to_account_rate": None,
}


def equity_spec(**overrides) -> dict:
    spec = {
        "symbol": "XYZ", "asset_class": "equity", "quote": "USD",
        "contract_size": "1", "tick_size": "0.01", "pip_size": "0.01",
        "lot_step": "0.01", "min_volume": "0", "max_volume": "10000",
        "price_precision": 2, "volume_precision": 2,
        "account_currency": "USD", "quote_to_account_rate": None,
    }
    spec.update(overrides)
    return spec


class TestAuditDefectZeroVolume:
    def test_zero_volume_rejected_when_min_is_zero(self):
        spec = InstrumentSpec.model_validate(equity_spec())
        with pytest.raises(InvalidInputError, match="positive"):
            spec.normalize_volume("0.004")   # snaps to 0 on the 0.01 grid

    def test_zero_volume_rejected_by_validate(self):
        spec = InstrumentSpec.model_validate(equity_spec())
        with pytest.raises(InvalidInputError, match="positive"):
            spec.validate_volume(0)

    def test_tiny_equity_sizing_rejects_not_zero(self):
        spec = InstrumentSpec.model_validate(equity_spec())
        with pytest.raises(InvalidInputError):
            position_size(spec, "10", "0.01", "50", reference_price="100")

    def test_negative_volume_rejected(self):
        spec = InstrumentSpec.model_validate(equity_spec())
        with pytest.raises(InvalidInputError):
            spec.validate_volume(-1)


class TestAuditDefectPrecision:
    def test_price_precision_below_tick_rejected(self):
        with pytest.raises(InvalidInputError) as err:
            InstrumentSpec.model_validate(equity_spec(tick_size="0.001",
                                                       price_precision=1))
        assert any("price_precision" in p for p in err.value.details["problems"])

    def test_volume_precision_below_lot_rejected(self):
        with pytest.raises(InvalidInputError) as err:
            InstrumentSpec.model_validate(equity_spec(lot_step="0.01",
                                                      volume_precision=0))
        assert any("volume_precision" in p for p in err.value.details["problems"])

    def test_consistent_precisions_accepted(self):
        spec = InstrumentSpec.model_validate(
            equity_spec(tick_size="0.001", price_precision=3)
        )
        assert spec.price_precision == 3


class TestAuditDocumentedSemantics:
    """Pinned (correct, documented) behaviour found during the audit."""

    def test_breakeven_counts_as_non_win(self):
        pnls = [100.0, 0.0, -50.0]
        assert stats.win_rate(pnls) == pytest.approx(1 / 3)

    def test_drawdown_can_exceed_100_percent(self):
        # Equity crossing below zero: peak 100 -> trough -50 = 150% drawdown.
        dd = stats.max_drawdown([100.0, -50.0])
        assert dd.absolute == pytest.approx(150.0)
        assert dd.percentage == pytest.approx(1.5)

    def test_jpy_style_pip_is_explicit_not_assumed(self):
        usdjpy = eurusd_spec(
            symbol="USDJPY", base="USD", quote="JPY", tick_size="0.001",
            pip_size="0.01", price_precision=3,
            quote_to_account_rate="0.006451612903225806",
        )
        spec = InstrumentSpec.model_validate(usdjpy)
        assert spec.value_per_pip("1") == Decimal("0.01") * Decimal(100000) \
            * Decimal("0.006451612903225806")

    def test_metal_point_value_explicit(self):
        spec = InstrumentSpec.model_validate(XAU)
        # 0.1 pip x 100 contract = $10 per pip per lot - explicit, not assumed.
        assert spec.value_per_pip("1") == Decimal(10)


class TestPortfolioExposure:
    def _fx_position(self) -> PortfolioPosition:
        return PortfolioPosition.model_validate({
            "instrument": eurusd_spec(),
            "direction": "long", "volume": "1", "entry_price": "1.0842",
            "current_price": "1.1000",
        })

    def _gold_position(self) -> PortfolioPosition:
        return PortfolioPosition.model_validate({
            "instrument": XAU, "direction": "long", "volume": "1",
            "entry_price": "2000", "current_price": "2020",
        })

    def test_hand_computed_exposure_and_concentration(self):
        result = portfolio_exposure([self._fx_position(), self._gold_position()])
        fx_notional = Decimal("1.1000") * Decimal(100000)      # 110,000 USD
        gold_notional = Decimal("2020") * Decimal(100)          # 202,000 USD
        total = fx_notional + gold_notional
        assert result["total_notional"] == str(total)
        assert result["gross_concentration"]["EURUSD"]["notional"] == str(fx_notional)
        assert result["gross_concentration"]["EURUSD"]["share"] \
            == str((fx_notional / total).quantize(Decimal("0.0001")))
        assert result["gross_concentration"]["XAUUSD"]["share"] \
            == str((gold_notional / total).quantize(Decimal("0.0001")))
        # Both quote USD -> one currency bucket, gross share 1.
        assert set(result["currency_buckets"]) == {"USD"}
        assert result["currency_buckets"]["USD"]["gross"] == str(total)
        assert result["currency_buckets"]["USD"]["gross_share"] == "1.0000"

    def test_short_signs_net_in_bucket(self):
        short = PortfolioPosition.model_validate({
            "instrument": eurusd_spec(), "direction": "short",
            "volume": "0.5", "entry_price": "1.0842", "current_price": "1.1000",
        })
        result = portfolio_exposure([self._fx_position(), short])
        net = Decimal("1.1000") * Decimal(100000) * (Decimal(1) - Decimal("0.5"))
        assert result["currency_buckets"]["USD"]["net"] == str(net)

    def test_mark_defaults_to_entry(self):
        position = PortfolioPosition.model_validate({
            "instrument": eurusd_spec(), "direction": "long",
            "volume": "1", "entry_price": "1.0842",
        })
        assert position_notional(position) == Decimal("1.0842") * Decimal(100000)

    def test_empty_portfolio_rejected(self):
        with pytest.raises(InvalidInputError):
            portfolio_exposure([])


class TestPortfolioRisk:
    def _positions(self):
        fx = PortfolioPosition.model_validate({
            "instrument": eurusd_spec(), "direction": "long",
            "volume": "1", "entry_price": "1.0842", "stop_price": "1.0822",
        })
        gold = PortfolioPosition.model_validate({
            "instrument": XAU, "direction": "short", "volume": "1",
            "entry_price": "2020", "stop_price": "2030",
        })
        return fx, gold

    def test_per_position_risk_hand_computed(self):
        fx, gold = self._positions()
        # FX: 20 pips = 0.0020 x 100000 x 1 = $200.
        assert position_risk(fx) == Decimal(200)
        # Gold: 10 USD x 100 contract = $1000.
        assert position_risk(gold) == Decimal(1000)

    def test_naive_aggregate_sums(self):
        fx, gold = self._positions()
        result = aggregate_risk([fx, gold])
        assert Decimal(result["total_stop_risk"]) == Decimal(1200)
        assert result["note"].startswith("naive sum")

    def test_correlation_adjusted_rho_one_equals_sum(self):
        fx, gold = self._positions()
        corr = {"EURUSD": {"EURUSD": 1.0, "XAUUSD": 1.0},
                "XAUUSD": {"EURUSD": 1.0, "XAUUSD": 1.0}}
        result = aggregate_risk([fx, gold], corr)
        assert Decimal(result["correlation_adjusted_risk"]) \
            == pytest.approx(Decimal(1200), rel=1e-6)

    def test_correlation_adjusted_rho_zero_is_root_sum_squares(self):
        fx, gold = self._positions()
        corr = {"EURUSD": {"EURUSD": 1.0, "XAUUSD": 0.0},
                "XAUUSD": {"EURUSD": 0.0, "XAUUSD": 1.0}}
        result = aggregate_risk([fx, gold], corr)
        expected = Decimal(200 * 200 + 1000 * 1000).sqrt()
        assert Decimal(result["correlation_adjusted_risk"]) \
            == pytest.approx(expected, rel=1e-6)
        assert "CALLER-SUPPLIED" in result["correlation_assumptions"]

    def test_high_correlation_pair_flagged(self):
        fx, gold = self._positions()
        corr = {"EURUSD": {"EURUSD": 1.0, "XAUUSD": 0.8},
                "XAUUSD": {"EURUSD": 0.8, "XAUUSD": 1.0}}
        result = aggregate_risk([fx, gold], corr)
        assert any(pair["rho"] == 0.8 for pair in result["highly_correlated_pairs"])

    def test_correlation_out_of_range_rejected(self):
        fx, gold = self._positions()
        with pytest.raises(InvalidInputError):
            aggregate_risk([fx, gold], {"EURUSD": {"XAUUSD": 1.5}})

    def test_missing_stop_reports_unknown_not_zero(self):
        fx, _ = self._positions()
        no_stop = PortfolioPosition.model_validate({
            "instrument": XAU, "direction": "long", "volume": "1",
            "entry_price": "2020",
        })
        result = aggregate_risk([fx, no_stop])
        assert Decimal(result["total_stop_risk"]) == Decimal(200)
        assert result["positions_with_unknown_risk"] == ["XAUUSD"]

    def test_all_missing_stops_is_undefined(self):
        no_stop = PortfolioPosition.model_validate({
            "instrument": XAU, "direction": "long", "volume": "1",
            "entry_price": "2020",
        })
        result = aggregate_risk([no_stop])
        assert result["total_stop_risk"] is None
        assert "not zero" in result["note"]

    def test_stop_on_wrong_side_rejected(self):
        position = PortfolioPosition.model_validate({
            "instrument": eurusd_spec(), "direction": "long",
            "volume": "1", "entry_price": "1.0842", "stop_price": "1.0900",
        })
        with pytest.raises(InvalidInputError, match="wrong side"):
            position_risk(position)


class TestMarginUtilization:
    def test_hand_computed(self):
        position = PortfolioPosition.model_validate({
            "instrument": eurusd_spec(), "direction": "long",
            "volume": "1", "entry_price": "1.0842", "leverage": "30",
        })
        result = margin_utilization([position], "10000")
        # 108420 / 30 = 3614 vs 10000 equity.
        margin = Decimal("1.0842") * Decimal(100000) / Decimal(30)
        assert result["total_margin_required"] == str(margin)
        assert Decimal(result["utilization"]) \
            == pytest.approx(margin / Decimal(10000), rel=1e-6)
        assert result["breach"] is False

    def test_breach_flag_when_margin_exceeds_equity(self):
        position = PortfolioPosition.model_validate({
            "instrument": eurusd_spec(), "direction": "long",
            "volume": "10", "entry_price": "1.0842", "leverage": "5",
        })
        result = margin_utilization([position], "10000")
        assert result["breach"] is True
        assert result["breach_note"].startswith("required margin exceeds")

    def test_non_positive_equity_rejected(self):
        with pytest.raises(InvalidInputError):
            margin_utilization([], "0")


class TestDailyLoss:
    def test_within_limit(self):
        result = daily_loss_status(["-100", "50", "-20"], limit="200")
        assert result["cumulative_pnl"] == "-70"
        assert result["loss_breached"] is False

    def test_breach_and_entries_after(self):
        result = daily_loss_status(["-150", "-100", "30"], limit="200")
        assert result["cumulative_pnl"] == "-220"
        assert result["loss_breached"] is True
        # The breaching entry itself (-100) is not counted; the +30 after it is.
        assert result["entries_after_breach"] == 1

    def test_empty_day(self):
        result = daily_loss_status([], limit="200")
        assert result["loss_breached"] is False

    def test_bad_limit_rejected(self):
        with pytest.raises(InvalidInputError):
            daily_loss_status(["-1"], limit="0")


class TestDrawdownStatus:
    def test_status_shape(self):
        result = drawdown_status([100.0, 120.0, 90.0, 95.0])
        assert result["max_drawdown_absolute"] == pytest.approx(30.0)
        # Current drawdown is measured at the LAST point: peak 120 vs 95.
        assert result["current_drawdown"] == pytest.approx(25.0)

    def test_needs_two_points(self):
        with pytest.raises(InvalidInputError):
            drawdown_status([100.0])
