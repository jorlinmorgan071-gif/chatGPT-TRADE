"""Cost model: spread, slippage, commission and financing.

All money-denominated inputs are Decimals (pydantic coerces JSON floats
through their string form). Fill-price adjustment is adverse-only: a BUY
pays up, a SELL pays down - never the favourable direction.
"""

from __future__ import annotations

from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field

from ...errors import InvalidInputError
from ..instruments import InstrumentSpec
from ..units import D


class CostModel(BaseModel):
    """Per-side execution costs. Spread and slippage are price units."""

    model_config = ConfigDict(extra="forbid")

    spread: Decimal = Field(default=Decimal("0"), ge=0,
                            description="full bid-ask spread in price units (half paid per side)")
    slippage: Decimal = Field(default=Decimal("0"), ge=0,
                               description="adverse slippage in price units per side")
    commission_per_unit: Decimal = Field(
        default=Decimal("0"), ge=0,
        description="commission per volume unit per side, account currency")
    swap_per_unit_per_bar: Decimal = Field(
        default=Decimal("0"),
        description="financing per volume unit per bar held, account currency (signed)",
    )

    def adverse_adjustment(self) -> Decimal:
        """Price adjustment applied to every fill, adverse direction."""
        return self.spread / 2 + self.slippage

    def buy_fill(self, reference_price: Decimal | float) -> Decimal:
        return D(reference_price) + self.adverse_adjustment()

    def sell_fill(self, reference_price: Decimal | float) -> Decimal:
        return D(reference_price) - self.adverse_adjustment()

    def fill_price(self, reference_price: Decimal | float, direction: str) -> Decimal:
        if direction == "long":
            return self.buy_fill(reference_price)
        if direction == "short":
            return self.sell_fill(reference_price)
        raise InvalidInputError(f"invalid direction: {direction!r}")

    def commission(self, volume: Decimal | float) -> Decimal:
        """Two sides: entry and exit."""
        return D(volume) * self.commission_per_unit * 2

    def swap(self, volume: Decimal | float, bars_held: int) -> Decimal:
        return D(volume) * self.swap_per_unit_per_bar * bars_held

    def spread_cost(self, spec: InstrumentSpec, volume: Decimal | float) -> Decimal:
        """Round-trip spread cost in account currency."""
        return self.spread * spec.contract_size * D(volume) * spec.conversion_to_account()

    def slippage_cost(self, spec: InstrumentSpec, volume: Decimal | float) -> Decimal:
        """Round-trip slippage cost in account currency (2 sides)."""
        conversion = spec.conversion_to_account()
        return self.slippage * 2 * spec.contract_size * D(volume) * conversion
