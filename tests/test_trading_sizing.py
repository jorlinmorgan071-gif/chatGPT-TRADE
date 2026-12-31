"""Position sizing: risk-derived volume, snapping, infeasible budgets."""

from __future__ import annotations

from decimal import Decimal

import pytest

from moneypulator.errors import InvalidInputError
from moneypulator.trading.instruments import InstrumentSpec
from moneypulator.trading.risk.sizing import position_size, validate_volume

from .conftest import eurusd_spec


@pytest.fixture()
def eurusd() -> InstrumentSpec:
    return InstrumentSpec.model_validate(eurusd_spec())


class TestPositionSize:
    def test_clean_numbers(self, eurusd: InstrumentSpec):
        # 10k equity, 1% risk, 20-pip stop -> 0.5 lots (200 USD per lot risked).
        result = position_size(eurusd, "10000", "0.01", "0.0020", reference_price="1.0842")
        assert result.volume == Decimal("0.5")
        assert result.requested_risk == Decimal(100)
        assert result.actual_risk == Decimal(100)
        assert result.value_per_pip == Decimal(5)

    def test_snapped_down_with_lower_actual_risk(self, eurusd: InstrumentSpec):
        result = position_size(eurusd, "10000", "0.0115", "0.0020", reference_price="1.0842")
        assert result.volume == Decimal("0.57")         # raw 0.575 snapped down
        assert result.requested_risk == Decimal("115")
        assert result.actual_risk == Decimal("114")
        assert any("snapped down" in n for n in result.notes)

    def test_infeasible_risk_budget_rejected(self, eurusd: InstrumentSpec):
        # Risking 1 USD with a 20-pip stop is below one minimum lot's risk.
        with pytest.raises(InvalidInputError):
            position_size(eurusd, "100", "0.01", "0.0020", reference_price="1.0842")

    def test_capped_at_max_volume(self, eurusd: InstrumentSpec):
        # 1000% of a large equity with a tight stop -> capped at max volume.
        result = position_size(eurusd, "100000000", "0.1", "0.0005", reference_price="1.0842")
        assert result.volume == eurusd.max_volume
        assert any("capped" in n for n in result.notes)
        assert result.actual_risk < result.requested_risk

    def test_zero_stop_rejected(self, eurusd: InstrumentSpec):
        with pytest.raises(InvalidInputError):
            position_size(eurusd, "10000", "0.01", "0", reference_price="1.0842")

    def test_risk_pct_bounds(self, eurusd: InstrumentSpec):
        with pytest.raises(InvalidInputError):
            position_size(eurusd, "10000", "0", reference_price="1.0842", stop_distance="0.002")
        with pytest.raises(InvalidInputError):
            position_size(eurusd, "10000", "1.5", reference_price="1.0842", stop_distance="0.002")

    def test_leverage_validated_when_given(self, eurusd: InstrumentSpec):
        with pytest.raises(InvalidInputError):
            position_size(
                eurusd, "10000", "0.01", "0.0020", reference_price="1.0842", leverage=1000
            )

    def test_cross_currency_sizing(self):
        from .conftest import usdjpy_spec

        usdjpy = InstrumentSpec.model_validate(usdjpy_spec())
        # 20-pip stop on USDJPY: risk per lot = 0.20 JPY*100000*rate... exact via loss unit:
        # stop 0.20 price units -> 20000 JPY per lot -> 129.0322... USD per lot.
        result = position_size(usdjpy, "1000", "0.1", "0.20", reference_price="155.000")
        expected_raw = Decimal("100") / (Decimal("0.20") * Decimal(100000)
                                         * Decimal("0.006451612903225806"))
        assert float(result.raw_volume) == pytest.approx(float(expected_raw))
        assert result.volume == Decimal("0.77")   # snapped down from 0.775


class TestVolumeValidation:
    def test_validate_volume_snaps(self, eurusd: InstrumentSpec):
        assert validate_volume(eurusd, "0.123") == Decimal("0.12")
        with pytest.raises(InvalidInputError):
            validate_volume(eurusd, "0.005")
