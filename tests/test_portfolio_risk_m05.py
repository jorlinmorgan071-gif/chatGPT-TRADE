"""Portfolio & risk mathematics cross-checks (Mission 05 section 4):
instrument-aware currency exposure, labelled correlations, risk-summary
schema, and long/short symmetry / pip / margin / leverage / rounding
cross-checks across EURUSD, USDJPY, GBPJPY, XAUUSD and US30."""

from __future__ import annotations

from decimal import Decimal

import pytest

from moneypulator.errors import InvalidInputError
from moneypulator.trading.instruments import InstrumentSpec
from moneypulator.trading.portfolio import (
    CorrelationInput,
    PortfolioPosition,
    aggregate_risk_labelled,
    currency_exposure,
    position_notional,
    position_risk,
    risk_summary,
)
from moneypulator.trading.risk.sizing import position_size
from moneypulator.trading.units import snap_down_to_step

from .conftest import eurusd_spec, usdjpy_spec


def spec(data: dict) -> InstrumentSpec:
    return InstrumentSpec.model_validate(data)


GBPJPY = {
    "symbol": "GBPJPY", "asset_class": "forex", "base": "GBP", "quote": "JPY",
    "contract_size": "100000", "tick_size": "0.001", "pip_size": "0.01",
    "lot_step": "0.01", "min_volume": "0.01", "max_volume": "100",
    "price_precision": 3, "volume_precision": 2,
    "account_currency": "USD",
    # 1 GBP = 190 JPY, 1 JPY = 1/155 USD -> 1 GBP = 190/155 USD
    "quote_to_account_rate": str(Decimal("190") / Decimal("155")),
}

XAUUSD = {
    "symbol": "XAUUSD", "asset_class": "metal", "base": "XAU", "quote": "USD",
    "contract_size": "100", "tick_size": "0.01", "pip_size": "0.1",
    "lot_step": "0.01", "min_volume": "0.01", "max_volume": "50",
    "price_precision": 2, "volume_precision": 2,
    "account_currency": "USD", "quote_to_account_rate": None,
}

US30 = {
    "symbol": "US30", "asset_class": "index", "quote": "USD",
    "contract_size": "1", "tick_size": "1", "pip_size": "1",
    "lot_step": "0.1", "min_volume": "0.1", "max_volume": "200",
    "price_precision": 0, "volume_precision": 1,
    "account_currency": "USD", "quote_to_account_rate": None,
}


def position(instrument: InstrumentSpec, *, direction="long",
             volume="1", entry="1", current=None, stop=None,
             leverage=Decimal("30")) -> PortfolioPosition:
    return PortfolioPosition(
        instrument=instrument, direction=direction,  # type: ignore[arg-type]
        volume=Decimal(volume), entry_price=Decimal(entry),
        current_price=Decimal(current) if current else None,
        stop_price=Decimal(stop) if stop else None,
        leverage=leverage,
    )


# --------------------------------------------------------------------------- #
# Currency exposure
# --------------------------------------------------------------------------- #

class TestCurrencyExposure:
    def test_fx_pair_decomposes_into_base_and_quote_legs(self):
        eurusd = spec(eurusd_spec())
        result = currency_exposure([
            position(eurusd, direction="long", volume="1",
                     entry="1.0850", current="1.0850"),
        ])
        per = result["per_currency"]
        # Long 1 lot EURUSD: +100,000 EUR, -108,500 USD.
        assert Decimal(per["EUR"]["net_native"]) == Decimal("100000")
        assert Decimal(per["USD"]["net_native"]) == Decimal("-108500")
        assert per["EUR"]["legs"] == 1 and per["USD"]["legs"] == 1

    def test_short_mirrors_both_legs(self):
        eurusd = spec(eurusd_spec())
        result = currency_exposure([
            position(eurusd, direction="short", volume="1",
                     entry="1.0850", current="1.0850"),
        ])
        per = result["per_currency"]
        assert Decimal(per["EUR"]["net_native"]) == Decimal("-100000")
        assert Decimal(per["USD"]["net_native"]) == Decimal("108500")

    def test_currencies_never_summed_across(self):
        eurusd = spec(eurusd_spec())
        usdjpy = spec(usdjpy_spec())
        result = currency_exposure([
            position(eurusd, direction="long", volume="1", entry="1.0850",
                     current="1.0850"),
            position(usdjpy, direction="long", volume="1", entry="155.00",
                     current="155.00"),
        ])
        # JPY leg: -100000 * 155 = -15,500,000 JPY (native JPY, not USD).
        assert Decimal(result["per_currency"]["JPY"]["net_native"]) == \
            Decimal("-15500000")
        assert set(result["per_currency"]) == {"EUR", "USD", "JPY"}
        assert "never summed across" in result["per_currency"]["JPY"]["note"]

    def test_non_fx_quote_leg_only(self):
        gold = spec(XAUUSD)
        result = currency_exposure([
            position(gold, direction="long", volume="1", entry="2020",
                     current="2020"),
        ])
        # Long 100 oz at 2020: +202,000 USD quote leg; base XAU leg exists
        # because XAUUSD declares base XAU.
        assert Decimal(result["per_currency"]["XAU"]["net_native"]) == \
            Decimal("100")
        assert Decimal(result["per_currency"]["USD"]["net_native"]) == \
            Decimal("-202000")

    def test_index_has_quote_leg_only(self):
        dow = spec(US30)
        result = currency_exposure([
            position(dow, direction="short", volume="1", entry="39000",
                     current="39000"),
        ])
        assert set(result["per_currency"]) == {"USD"}
        assert Decimal(result["per_currency"]["USD"]["net_native"]) == \
            Decimal("39000")

    def test_rates_view_converts_with_caller_rates(self):
        eurusd = spec(eurusd_spec())
        result = currency_exposure(
            [position(eurusd, direction="long", volume="1",
                      entry="1.0850", current="1.0850")],
            rates={"EUR": Decimal("1.0850")},
        )
        view = result["account_currency_view"]
        # 100,000 EUR * 1.0850 = 108,500 USD; the USD bucket is itself.
        assert Decimal(view["per_currency"]["EUR"]["net_account"]) == \
            Decimal("108500")
        assert Decimal(view["per_currency"]["USD"]["net_account"]) == \
            Decimal("-108500")
        assert view["per_currency"]["EUR"]["rate"] == "1.0850"
        assert "CALLER-SUPPLIED" in view["note"]

    def test_missing_rates_reported_never_defaulted(self):
        eurusd = spec(eurusd_spec())
        result = currency_exposure(
            [position(eurusd, direction="long", volume="1",
                      entry="1.0850", current="1.0850")],
            rates={},
        )
        view = result["account_currency_view"]
        assert view["missing_rates"] == ["EUR"]

    def test_gross_is_sum_of_abs_legs(self):
        eurusd = spec(eurusd_spec())
        result = currency_exposure([
            position(eurusd, direction="long", volume="1",
                     entry="1.0850", current="1.0850"),
            position(eurusd, direction="long", volume="1",
                     entry="1.0850", current="1.0850"),
        ])
        per = result["per_currency"]
        assert Decimal(per["EUR"]["net_native"]) == Decimal("200000")
        assert Decimal(per["EUR"]["gross_native"]) == Decimal("200000")
        assert per["EUR"]["legs"] == 2


# --------------------------------------------------------------------------- #
# Labelled correlations
# --------------------------------------------------------------------------- #

class TestLabelledCorrelations:
    def _positions(self) -> list[PortfolioPosition]:
        eurusd = spec(eurusd_spec())
        gold = spec(XAUUSD)
        return [
            position(eurusd, volume="1", entry="1.0850", current="1.0850",
                     stop="1.0800"),
            position(gold, volume="1", entry="2020", current="2020",
                     stop="2000"),
        ]

    def test_rho_one_reproduces_naive_sum(self):
        inputs = [CorrelationInput(
            symbol_a="EURUSD", symbol_b="XAUUSD", rho=1.0,
            source="user-estimate", window="90d of 1h returns",
            method="pearson-returns",
        )]
        result = aggregate_risk_labelled(self._positions(), inputs)
        naive = Decimal(result["total_stop_risk"])
        adjusted = Decimal(result["correlation_adjusted_risk"])
        assert adjusted == naive

    def test_rho_zero_is_sqrt_of_sum_of_squares(self):
        inputs = [CorrelationInput(
            symbol_a="EURUSD", symbol_b="XAUUSD", rho=0.0,
            source="historic returns", window="60d of 1d returns",
            method="pearson-returns",
        )]
        result = aggregate_risk_labelled(self._positions(), inputs)
        # EURUSD: 50 pips * 10 = 500; XAU: 20 * 100 = 2000.
        adjusted = Decimal(result["correlation_adjusted_risk"])
        expected = Decimal(500 ** 2 + 2000 ** 2).sqrt()
        assert adjusted == expected

    def test_labels_carried_in_output(self):
        inputs = [CorrelationInput(
            symbol_a="EURUSD", symbol_b="XAUUSD", rho=0.7,
            source="user-estimate", window="30d of 4h returns",
            method="spearman-returns",
        )]
        result = aggregate_risk_labelled(self._positions(), inputs)
        used = result["correlation_inputs"]["used"][0]
        assert used["pair"] == ["EURUSD", "XAUUSD"]
        assert used["source"] == "user-estimate"
        assert used["window"] == "30d of 4h returns"
        assert used["method"] == "spearman-returns"
        assert "never as a measurement" in used["classification"]

    def test_unsupplied_pair_defaults_to_zero_and_is_listed(self):
        result = aggregate_risk_labelled(self._positions(), [])
        assert result["correlation_inputs"]["defaulted_to_zero"] == \
            [["EURUSD", "XAUUSD"]]
        assert "ZERO correlation" in \
            result["correlation_inputs"]["default_note"]

    def test_self_correlation_rejected(self):
        inputs = [CorrelationInput(
            symbol_a="EURUSD", symbol_b="EURUSD", rho=1.0,
            source="user-estimate", window="90d", method="pearson",
        )]
        with pytest.raises(InvalidInputError, match="self-correlation"):
            aggregate_risk_labelled(self._positions(), inputs)

    def test_correlation_input_requires_labels(self):
        from pydantic import ValidationError

        with pytest.raises(ValidationError):
            CorrelationInput.model_validate({
                "symbol_a": "EURUSD", "symbol_b": "XAUUSD", "rho": 0.5,
            })

    def test_unlabelled_correlations_rejected_by_tool(self, client, alice):
        positions = [
            {"instrument": eurusd_spec(), "direction": "long",
             "volume": "1", "entry_price": "1.0850", "stop_price": "1.08"},
            {"instrument": XAUUSD, "direction": "long",
             "volume": "1", "entry_price": "2020", "stop_price": "2000"},
        ]
        from .conftest import auth
        response = client.post(
            "/api/v1/tools/portfolio.analyze/invoke", headers=auth(alice),
            json={"input": {
                "positions": positions, "equity": "100000",
                "correlation_inputs": [
                    {"symbol_a": "EURUSD", "symbol_b": "XAUUSD",
                     "rho": 0.5},
                ],
            }},
        )
        assert response.status_code == 422


# --------------------------------------------------------------------------- #
# Risk summary schema
# --------------------------------------------------------------------------- #

class TestRiskSummary:
    def _positions(self) -> list[PortfolioPosition]:
        eurusd = spec(eurusd_spec())
        return [
            position(eurusd, volume="1", entry="1.0850", current="1.0850",
                     stop="1.0800"),
        ]

    def test_platform_limit_vocabulary_is_pinned(self):
        """The summary publishes the RiskGuardian's authoritative limit
        field names (verified at Eurelia @ fb42950) for consumer
        correlation - and never claims to enforce them."""
        summary = risk_summary(self._positions(), equity=Decimal("10000"))
        block = summary["platform_risk_limits_enforced_by"]
        assert block["limit_fields"] == [
            "max_risk_per_trade_pct", "max_position_value",
            "max_aggregate_exposure", "max_open_positions",
            "max_daily_loss_pct", "max_equity_drawdown_pct",
            "min_trade_interval_seconds",
        ]
        assert "never duplicated" in block["note"]
        assert "NOT performed here" in summary["consumer_note"]

    def test_schema_shape_and_flags(self):
        summary = risk_summary(
            self._positions(), equity=Decimal("10000"),
            daily_pnls=[Decimal("-500")], daily_loss_limit=Decimal("400"),
            equity_curve=[10000.0, 9900.0, 9500.0],
        )
        assert summary["schema"] == "risk-summary/1.0"
        assert summary["position_count"] == 1
        for key in ("exposure", "currency_exposure", "risk", "margin",
                    "daily_loss", "drawdown", "flags"):
            assert key in summary
        assert any(f.startswith("daily_loss_breached") for f in summary["flags"])
        assert "order-submission gating" in summary["consumer_note"]

    def test_no_stops_flagged_as_unknown_risk(self):
        eurusd = spec(eurusd_spec())
        summary = risk_summary(
            [position(eurusd, volume="1", entry="1.0850")],
            equity=Decimal("10000"),
        )
        assert any(f.startswith("unknown_risk") for f in summary["flags"])

    def test_margin_breach_flagged(self):
        eurusd = spec(eurusd_spec())
        summary = risk_summary(
            [position(eurusd, volume="1", entry="1.0850",
                       current="1.0850", stop="1.0800",
                       leverage=Decimal("1"))],
            equity=Decimal("100"),   # margin needed 108,500 >> 100
        )
        assert any(f.startswith("margin_breach") for f in summary["flags"])

    def test_summary_over_http(self, client, alice):
        from .conftest import auth
        response = client.post(
            "/api/v1/tools/portfolio.analyze/invoke", headers=auth(alice),
            json={"input": {
                "positions": [{
                    "instrument": eurusd_spec(), "direction": "long",
                    "volume": "1", "entry_price": "1.0850",
                    "stop_price": "1.08",
                }],
                "equity": "100000",
                "correlation_inputs": [],
            }},
        )
        assert response.status_code == 200
        output = response.json()["output"]
        assert output["risk_summary"]["schema"] == "risk-summary/1.0"
        assert "currency_exposure" in output
        assert output["currency_exposure"]["per_currency"]["EUR"][
            "net_native"] == "100000"


# --------------------------------------------------------------------------- #
# Five-instrument cross-checks
# --------------------------------------------------------------------------- #

class TestFiveInstrumentCrossChecks:
    def test_eurusd_pip_value_and_risk(self):
        eurusd = spec(eurusd_spec())
        assert eurusd.value_per_pip(Decimal("1")) == Decimal("10")
        pos = position(eurusd, volume="1", entry="1.0850", current="1.0850",
                       stop="1.0800")
        # 50 pips * $10 = $500 at the stop.
        assert position_risk(pos) == Decimal("500")
        assert position_notional(pos) == Decimal("108500")

    def test_usdjpy_pip_value_with_explicit_rate(self):
        usdjpy = spec(usdjpy_spec())
        # 0.01 * 100000 * (1/155) = 0.64516... USD per pip per lot.
        per_pip = usdjpy.value_per_pip(Decimal("1"))
        assert per_pip == Decimal("0.01") * Decimal("100000") * \
            Decimal("0.006451612903225806")
        pos = position(usdjpy, volume="1", entry="155.00", current="155.00",
                       stop="154.00")
        # 100 JPY pips/lot: risk = 1.00 JPY * 100000 * rate = 645.16 USD.
        expected = (Decimal("155.00") - Decimal("154.00")) * \
            Decimal("100000") * Decimal("0.006451612903225806")
        assert position_risk(pos) == expected

    def test_gbpjpy_pip_value_with_composed_rate(self):
        gbpjpy = spec(GBPJPY)
        # pip 0.01 JPY * 100000 * (190/155) = 1.22580645... USD.
        expected = Decimal("0.01") * Decimal("100000") * \
            (Decimal("190") / Decimal("155"))
        assert gbpjpy.value_per_pip(Decimal("1")) == expected
        pos = position(gbpjpy, volume="1", entry="190.00", current="190.00",
                       stop="189.00")
        risk = position_risk(pos)
        # 100 pips * value per pip.
        assert risk == Decimal("100") * expected

    def test_xauusd_pip_value_and_stop_risk(self):
        gold = spec(XAUUSD)
        assert gold.value_per_pip(Decimal("1")) == Decimal("10")  # 0.1*100
        pos = position(gold, volume="1", entry="2020", current="2020",
                       stop="2000")
        # 20 price units / 0.1 pip = 200 pips * $10 = $2000.
        assert position_risk(pos) == Decimal("2000")

    def test_us30_point_value_and_stop_risk(self):
        dow = spec(US30)
        # 1 point tick * contract 1 = $1 per point per lot.
        assert dow.value_per_tick(Decimal("1")) == Decimal("1")
        pos = position(dow, volume="1", entry="39000", current="39000",
                       stop="38900")
        assert position_risk(pos) == Decimal("100")   # 100 points * $1

    @pytest.mark.parametrize("spec_dict,entry,stop,expected", [
        (eurusd_spec(), "1.0850", "1.0800", "500"),
        (usdjpy_spec(), "155.00", "154.00",
         str(Decimal("100000") * Decimal("0.006451612903225806"))),
        (GBPJPY, "190.00", "189.00",
         str(Decimal("100") * Decimal("0.01") * Decimal("100000") *
             (Decimal("190") / Decimal("155")))),
        (XAUUSD, "2020", "2000", "2000"),
        (US30, "39000", "38900", "100"),
    ])
    def test_long_short_symmetry_of_risk(self, spec_dict, entry, stop,
                                          expected):
        instrument = spec(spec_dict)
        long_pos = position(instrument, direction="long", volume="1",
                            entry=entry, current=entry, stop=stop)
        short_pos = position(instrument, direction="short", volume="1",
                             entry=entry, current=entry,
                             stop=str(Decimal(entry) * 2 - Decimal(stop)))
        long_risk = position_risk(long_pos)
        short_risk = position_risk(short_pos)
        # Equal stop distance on the mirrored side must give EQUAL risk.
        assert long_risk == short_risk
        assert long_risk == Decimal(expected)

    @pytest.mark.parametrize("spec_dict", [
        eurusd_spec(), usdjpy_spec(), GBPJPY, XAUUSD, US30,
    ])
    def test_lot_grid_snaps_down_never_up(self, spec_dict):
        instrument = spec(spec_dict)
        raw = instrument.lot_step + instrument.lot_step / 2
        snapped = snap_down_to_step(raw, instrument.lot_step)
        assert snapped == instrument.lot_step
        with pytest.raises(InvalidInputError):
            instrument.validate_volume(instrument.lot_step / 2)

    def test_position_size_round_trip_across_instruments(self):
        # Risk-based sizing snaps to the lot grid and never rounds up.
        cases = [
            (eurusd_spec(), "1.0850", "1.0800", Decimal("500")),
            (XAUUSD, "2020", "2000", Decimal("2000")),
            (US30, "39000", "38900", Decimal("100")),
        ]
        for spec_dict, entry, stop, _risk in cases:
            instrument = spec(spec_dict)
            result = position_size(
                instrument, Decimal("1000000"), Decimal("0.01"),
                Decimal(entry) - Decimal(stop),
                reference_price=Decimal(entry),
            )
            assert result.volume >= instrument.min_volume
            assert result.volume % instrument.lot_step == 0

    def test_incomplete_specs_rejected_with_reasons(self):
        # tick/pip contradiction and precision contradictions.
        bad = eurusd_spec(tick_size="0.000015", price_precision=4)
        with pytest.raises(InvalidInputError) as err:
            spec(bad)
        assert "problems" in err.value.details
        problems = err.value.details["problems"]
        assert any("pip_size" in p for p in problems)
        assert any("price_precision" in p for p in problems)

    def test_margin_and_leverage_math(self):
        eurusd = spec(eurusd_spec())
        # margin = notional / leverage; leverage 30 -> 108500/30.
        pos = position(eurusd, volume="1", entry="1.0850",
                       current="1.0850", leverage=Decimal("30"))
        from moneypulator.trading.portfolio import margin_utilization
        result = margin_utilization([pos], Decimal("10000"))
        assert Decimal(result["total_margin_required"]) == \
            Decimal("108500") / Decimal("30")
        assert Decimal(result["utilization"]) == \
            Decimal(Decimal("108500") / Decimal("30") / Decimal("10000")
                    ).quantize(Decimal("0.0001"))
