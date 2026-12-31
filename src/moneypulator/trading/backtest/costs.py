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
    spread_atr_fraction: Decimal = Field(
        default=Decimal("0"), ge=0,
        description="volatility-scaled spread component: fraction of the fill-bar ATR "
                    "added to the full spread (visible in every result)",
    )
    slippage_atr_fraction: Decimal = Field(
        default=Decimal("0"), ge=0,
        description="volatility-scaled slippage: fraction of the fill-bar ATR added "
                    "per side (visible in every result)",
    )

    def adverse_adjustment(self, atr: Decimal | float | None = None) -> Decimal:
        """Price adjustment applied to a fill, adverse direction.

        Fixed components always apply; ATR-scaled components apply only when
        the caller supplies the fill-bar ATR (volatility proxy) - engines
        without an ATR context keep the fixed-only model, never a guessed
        volatility.
        """
        fixed = self.spread / 2 + self.slippage
        if atr is None or (self.spread_atr_fraction == 0 and self.slippage_atr_fraction == 0):
            return fixed
        scaled = (self.spread_atr_fraction / 2 + self.slippage_atr_fraction) * D(atr)
        return fixed + scaled

    def buy_fill(self, reference_price: Decimal | float,
                 atr: Decimal | float | None = None) -> Decimal:
        return D(reference_price) + self.adverse_adjustment(atr)

    def sell_fill(self, reference_price: Decimal | float,
                  atr: Decimal | float | None = None) -> Decimal:
        return D(reference_price) - self.adverse_adjustment(atr)

    def fill_price(self, reference_price: Decimal | float, direction: str,
                   atr: Decimal | float | None = None) -> Decimal:
        if direction == "long":
            return self.buy_fill(reference_price, atr)
        if direction == "short":
            return self.sell_fill(reference_price, atr)
        raise InvalidInputError(f"invalid direction: {direction!r}")

    def commission(self, volume: Decimal | float) -> Decimal:
        """Two sides: entry and exit."""
        return D(volume) * self.commission_per_unit * 2

    def swap(self, volume: Decimal | float, bars_held: int) -> Decimal:
        return D(volume) * self.swap_per_unit_per_bar * bars_held

    def spread_cost(self, spec: InstrumentSpec, volume: Decimal | float,
                    atr: Decimal | float | None = None) -> Decimal:
        """Round-trip spread cost in account currency.

        With ``atr`` supplied the volatility-scaled spread component applies
        with the same half-per-side convention.
        """
        spread = self.spread
        if atr is not None and self.spread_atr_fraction != 0:
            spread = spread + self.spread_atr_fraction * D(atr)
        return spread * spec.contract_size * D(volume) * spec.conversion_to_account()

    def slippage_cost(self, spec: InstrumentSpec, volume: Decimal | float,
                      atr: Decimal | float | None = None) -> Decimal:
        """Round-trip slippage cost in account currency (2 sides)."""
        slippage = self.slippage
        if atr is not None and self.slippage_atr_fraction != 0:
            slippage = slippage + self.slippage_atr_fraction * D(atr)
        conversion = spec.conversion_to_account()
        return slippage * 2 * spec.contract_size * D(volume) * conversion

    def cost_detail(self, spec: InstrumentSpec, volume: Decimal | float,
                    atr: Decimal | float | None = None) -> dict[str, str]:
        """Per-trade decomposition for result visibility (never hidden)."""
        atr_value = D(atr) if atr is not None else None
        return {
            "spread_fixed": str(self.spread),
            "spread_atr_scaled": (
                str(self.spread_atr_fraction * atr_value)
                if atr_value is not None and self.spread_atr_fraction != 0 else "0"
            ),
            "slippage_fixed": str(self.slippage),
            "slippage_atr_scaled": (
                str(self.slippage_atr_fraction * atr_value)
                if atr_value is not None and self.slippage_atr_fraction != 0 else "0"
            ),
            "commission_per_unit": str(self.commission_per_unit),
            "swap_per_unit_per_bar": str(self.swap_per_unit_per_bar),
            "atr_used": str(atr_value) if atr_value is not None else "none (fixed costs only)",
        }
