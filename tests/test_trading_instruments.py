"""Instrument contract metadata: coherence validation and value arithmetic."""

from __future__ import annotations

from decimal import Decimal

import pytest

from moneypulator.errors import InvalidInputError
from moneypulator.trading.instruments import InstrumentSpec

from .conftest import eurusd_spec, usdjpy_spec


def build(**overrides) -> InstrumentSpec:
    return InstrumentSpec.model_validate(eurusd_spec(**overrides))


class TestSpecValidation:
    def test_valid_forex_spec_constructs(self):
        spec = build()
        assert spec.symbol == "EURUSD"
        assert spec.conversion_to_account() == Decimal(1)

    def test_pip_not_multiple_of_tick_rejected(self):
        with pytest.raises(InvalidInputError) as err:
            build(tick_size="0.00002", pip_size="0.00005")  # 2.5 ticks per pip
        assert any("pip_size" in p for p in err.value.details["problems"])

    def test_max_volume_below_min_rejected(self):
        with pytest.raises(InvalidInputError):
            build(min_volume="0.10", max_volume="0.05")

    def test_lot_step_above_max_volume_rejected(self):
        with pytest.raises(InvalidInputError):
            build(lot_step="200", max_volume="100")

    def test_forex_symbol_must_match_base_quote(self):
        with pytest.raises(InvalidInputError) as err:
            build(symbol="EURGBP")
        assert any("base+quote" in p for p in err.value.details["problems"])

    def test_forex_requires_currencies(self):
        with pytest.raises(InvalidInputError) as err:
            build(base=None, quote=None)
        assert any("require base and quote" in p for p in err.value.details["problems"])

    def test_cross_quote_requires_conversion_rate(self):
        with pytest.raises(InvalidInputError) as err:
            build(quote="JPY", quote_to_account_rate=None)
        assert any("quote_to_account_rate required" in p for p in err.value.details["problems"])

    def test_rate_must_be_one_when_quote_equals_account(self):
        with pytest.raises(InvalidInputError):
            build(quote_to_account_rate="1.1")

    def test_unknown_fields_rejected(self):
        with pytest.raises(ValueError):  # pydantic extra=forbid
            build(nonsense="x")

    def test_jpy_spec_converts(self):
        spec = InstrumentSpec.model_validate(usdjpy_spec())
        assert spec.conversion_to_account() == Decimal("0.006451612903225806")


class TestPriceAndVolume:
    def test_price_off_tick_grid_rejected(self):
        spec = build()
        with pytest.raises(InvalidInputError):
            spec.require_valid_price("1.084235")  # half a tick off the grid

    def test_non_positive_price_rejected(self):
        with pytest.raises(InvalidInputError):
            build().require_valid_price("0")

    def test_volume_snapped_down_never_up(self):
        spec = build()
        assert spec.normalize_volume("0.017") == Decimal("0.01")
        assert spec.normalize_volume("0.034") == Decimal("0.03")
        assert spec.normalize_volume("0.01") == Decimal("0.01")

    def test_volume_below_min_rejected_after_snap(self):
        spec = build(min_volume="0.10")
        with pytest.raises(InvalidInputError):
            spec.normalize_volume("0.05")

    def test_volume_above_max_rejected(self):
        spec = build()
        with pytest.raises(InvalidInputError):
            spec.validate_volume("150")


class TestDistancesAndValues:
    def test_pip_and_tick_distances(self):
        spec = build()
        assert spec.pips_between("1.0842", "1.0852") == Decimal(10)
        assert spec.pips_between("1.0852", "1.0842") == Decimal(-10)
        assert spec.ticks_between("1.0842", "1.0843") == Decimal(10)

    def test_pip_value_forex_quote_equals_account(self):
        # 0.0001 * 100000 = 10 USD per pip per lot.
        assert build().value_per_pip("1") == Decimal(10)

    def test_tick_value(self):
        assert build().value_per_tick("1") == Decimal(1)

    def test_pip_value_cross_converted(self):
        # USDJPY: 0.01 * 100000 = 1000 JPY -> * rate = 6.4516129... USD.
        value = InstrumentSpec.model_validate(usdjpy_spec()).value_per_pip("1")
        assert value == Decimal("0.01") * Decimal(100000) * Decimal("0.006451612903225806")
