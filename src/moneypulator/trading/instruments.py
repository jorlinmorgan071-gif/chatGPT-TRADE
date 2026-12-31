"""Typed instrument contract metadata.

Every calculation in the trading package takes an explicit
:class:`InstrumentSpec`. Nothing is assumed about conventions: pip size,
tick size, contract size, lot constraints and the quote->account currency
conversion are all explicit, validated fields. Missing metadata is never
guessed — the caller must supply it, and impossible specifications are
rejected at construction time.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..errors import InvalidInputError
from .units import D, decimal_places, is_multiple_of, snap_down_to_step

AssetClass = Literal["forex", "metal", "index", "equity", "crypto", "energy", "futures"]


class InstrumentSpec(BaseModel):
    """Full contract specification of a tradable instrument.

    Validation rejects impossible specifications early (pip not expressible
    in ticks, max < min volume, lot step larger than the tradable range,
    missing conversion rate when quote != account currency, ...), so every
    downstream calculation can rely on a coherent contract.
    """

    model_config = ConfigDict(extra="forbid")

    symbol: str = Field(min_length=1, max_length=32, pattern=r"^[A-Z0-9./\-]+$")
    asset_class: AssetClass
    base: str | None = Field(default=None, min_length=1, max_length=12, pattern=r"^[A-Z]+$")
    quote: str | None = Field(default=None, min_length=1, max_length=12, pattern=r"^[A-Z]+$")
    contract_size: Decimal = Field(gt=0, description="Units of base per 1.0 lot/volume unit")
    tick_size: Decimal = Field(gt=0, description="Minimum price increment")
    pip_size: Decimal = Field(gt=0, description="One pip in price units (e.g. 0.0001 or 0.01)")
    lot_step: Decimal = Field(gt=0, description="Minimum volume increment")
    min_volume: Decimal = Field(ge=0, description="Minimum tradable volume (0 = no minimum)")
    max_volume: Decimal = Field(gt=0, description="Maximum tradable volume")
    price_precision: int = Field(ge=0, le=12)
    volume_precision: int = Field(ge=0, le=8)
    account_currency: str = Field(min_length=1, max_length=12, pattern=r"^[A-Z]+$")
    quote_to_account_rate: Decimal | None = Field(
        default=None,
        gt=0,
        description="Rate converting one unit of quote currency into account currency. "
        "Required when quote != account currency.",
    )

    @model_validator(mode="after")
    def _validate_coherence(self) -> Self:
        problems: list[str] = []

        if self.pip_size < self.tick_size or not is_multiple_of(self.pip_size, self.tick_size):
            problems.append("pip_size must be an integer multiple of tick_size")
        if self.max_volume < self.min_volume:
            problems.append("max_volume must be >= min_volume")
        if self.lot_step > self.max_volume:
            problems.append("lot_step exceeds max_volume (volume grid unreachable)")
        # Audit fix (Mission 04): declared precisions must actually express the
        # tick/lot grids - a spec claiming 1 decimal price precision with a
        # 3-decimal tick is contradictory and would corrupt downstream rounding.
        tick_decimals = decimal_places(self.tick_size)
        if self.price_precision < tick_decimals:
            problems.append(
                f"price_precision {self.price_precision} cannot express tick_size "
                f"{self.tick_size} ({tick_decimals} decimals needed)"
            )
        lot_decimals = decimal_places(self.lot_step)
        if self.volume_precision < lot_decimals:
            problems.append(
                f"volume_precision {self.volume_precision} cannot express lot_step "
                f"{self.lot_step} ({lot_decimals} decimals needed)"
            )
        if self.asset_class in ("forex", "crypto"):
            if not self.base or not self.quote:
                problems.append(f"{self.asset_class} instruments require base and quote currencies")
            elif self.symbol != f"{self.base}{self.quote}":
                problems.append(
                    f"{self.asset_class} symbol must equal base+quote, got {self.symbol}"
                )
        if self.quote is not None and self.quote == self.account_currency:
            if self.quote_to_account_rate not in (None, Decimal(1)):
                problems.append(
                    "quote_to_account_rate must be 1 (or omitted) when quote == account_currency"
                )
        elif self.quote_to_account_rate is None:
            problems.append(
                "quote_to_account_rate required: quote currency "
                f"{self.quote or 'unspecified'} != account currency {self.account_currency}"
            )
        if problems:
            raise InvalidInputError(
                f"impossible instrument specification for {self.symbol}",
                details={"problems": problems},
            )
        return self

    # ------------------------------------------------------------------ #
    # Conversion (validated once, used everywhere)
    # ------------------------------------------------------------------ #

    def conversion_to_account(self) -> Decimal:
        """Quote -> account currency conversion factor (never guessed)."""
        if self.quote == self.account_currency:
            return Decimal(1)
        rate = self.quote_to_account_rate
        if rate is None:
            raise InvalidInputError(
                f"missing quote_to_account_rate for {self.symbol} "
                f"({self.quote} -> {self.account_currency})"
            )
        return rate

    # ------------------------------------------------------------------ #
    # Price / volume validation
    # ------------------------------------------------------------------ #

    def require_valid_price(self, price: Decimal | float, label: str = "price") -> Decimal:
        """Reject non-positive prices or prices off the tick grid."""
        value = D(price)
        if value <= 0:
            raise InvalidInputError(f"{label} must be positive, got {value}")
        if not is_multiple_of(value, self.tick_size):
            raise InvalidInputError(
                f"{label} {value} is not a multiple of tick_size {self.tick_size} "
                f"for {self.symbol}"
            )
        return value

    def validate_volume(self, volume: Decimal | float) -> Decimal:
        """Validate a raw volume against positivity and min/max (no snapping).

        Audit fix (Mission 04): a NON-POSITIVE volume is always invalid. With
        ``min_volume = 0`` (no minimum) a snapped-down raw volume could
        previously become 0 - a meaningless zero-size "position" carrying
        zero risk - and slipped through the ``value < min`` check.
        """
        value = D(volume)
        if value <= 0:
            raise InvalidInputError(
                f"volume must be positive for {self.symbol}, got {value}"
            )
        if value < self.min_volume:
            raise InvalidInputError(
                f"volume {value} below minimum {self.min_volume} for {self.symbol}"
            )
        if value > self.max_volume:
            raise InvalidInputError(
                f"volume {value} above maximum {self.max_volume} for {self.symbol}"
            )
        return value

    def normalize_volume(self, volume: Decimal | float) -> Decimal:
        """Snap volume DOWN onto the lot grid and validate min/max.

        Snapping down never increases risk; rounding up silently would.
        """
        value = snap_down_to_step(D(volume), self.lot_step)
        self.validate_volume(value)
        return value

    # ------------------------------------------------------------------ #
    # Distance / value arithmetic
    # ------------------------------------------------------------------ #

    def pips_between(self, price_from: Decimal | float, price_to: Decimal | float) -> Decimal:
        """Signed pip distance from -> to ((to - from) / pip_size)."""
        return (D(price_to) - D(price_from)) / self.pip_size

    def ticks_between(self, price_from: Decimal | float, price_to: Decimal | float) -> Decimal:
        """Signed tick distance from -> to."""
        return (D(price_to) - D(price_from)) / self.tick_size

    def value_per_pip(self, volume: Decimal | float) -> Decimal:
        """Monetary value of one pip for a given volume, in account currency."""
        return self.pip_size * self.contract_size * D(volume) * self.conversion_to_account()

    def value_per_tick(self, volume: Decimal | float) -> Decimal:
        """Monetary value of one tick for a given volume, in account currency."""
        return self.tick_size * self.contract_size * D(volume) * self.conversion_to_account()
