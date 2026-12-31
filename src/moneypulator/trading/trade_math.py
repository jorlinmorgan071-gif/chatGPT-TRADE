"""Deterministic single-trade arithmetic.

All functions are pure and ``Decimal``-based: pip/tick distances, notional
exposure, margin, spread/commission/swap costs, long/short P&L, percentage
return and multiplicative compounding. Every result is expressed in ACCOUNT
currency using the instrument's validated conversion — never a guessed rate.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Literal

from ..errors import InvalidInputError
from .instruments import InstrumentSpec
from .units import D

Direction = Literal["long", "short"]


def _direction_factor(direction: Direction) -> Decimal:
    if direction == "long":
        return Decimal(1)
    if direction == "short":
        return Decimal(-1)
    raise InvalidInputError(f"invalid direction: {direction!r} (use 'long' or 'short')")


def price_distance_pips(spec: InstrumentSpec, entry: Decimal | float,
                         exit_: Decimal | float) -> Decimal:
    """Signed pip distance entry -> exit."""
    return spec.pips_between(entry, exit_)


def notional_exposure(spec: InstrumentSpec, volume: Decimal | float,
                      price: Decimal | float) -> Decimal:
    """Position notional value in account currency (volume * contract * price * conversion)."""
    price_value = spec.require_valid_price(price)
    return D(volume) * spec.contract_size * price_value * spec.conversion_to_account()


def margin_required(spec: InstrumentSpec, volume: Decimal | float,
                    price: Decimal | float, leverage: Decimal | float) -> Decimal:
    """Margin at the given leverage (>= 1, <= 500): notional / leverage."""
    lev = D(leverage)
    if lev < 1 or lev > 500:
        raise InvalidInputError(f"leverage must be within 1..500, got {lev}")
    return notional_exposure(spec, volume, price) / lev


def pnl(spec: InstrumentSpec, direction: Direction, volume: Decimal | float,
        entry: Decimal | float, exit_: Decimal | float) -> Decimal:
    """Gross P&L in account currency (before costs)."""
    entry_price = spec.require_valid_price(entry, "entry price")
    exit_price = spec.require_valid_price(exit_, "exit price")
    move = (exit_price - entry_price) * _direction_factor(direction)
    return move * spec.contract_size * D(volume) * spec.conversion_to_account()


def risk_reward(entry: Decimal | float, stop: Decimal | float,
                target: Decimal | float, direction: Direction) -> dict[str, Decimal | None]:
    """Risk/reward decomposition of one setup (price units).

    Returns risk/reward distances and their ratio; ``None`` ratio when the
    stop coincides with the entry (undefined, not infinity).
    """
    e, s, t = D(entry), D(stop), D(target)
    if s == e:
        raise InvalidInputError("stop cannot equal entry (risk distance is zero)")
    factor = _direction_factor(direction)
    if (e - s) * factor <= 0 or (t - e) * factor <= 0:
        raise InvalidInputError(
            "stop and target must sit on opposite sides of entry for the given direction"
        )
    risk = abs(e - s)
    reward = abs(t - e)
    return {
        "risk_distance": risk,
        "reward_distance": reward,
        "ratio": None if reward == 0 else reward / risk,
    }


# --------------------------------------------------------------------------- #
# Costs
# --------------------------------------------------------------------------- #


def spread_cost(spec: InstrumentSpec, volume: Decimal | float,
                spread: Decimal | float) -> Decimal:
    """Cost of paying the spread (both crossing sides), in account currency.

    ``spread`` is in price units (ask - bid). One round trip pays it once.
    """
    s = D(spread)
    if s < 0:
        raise InvalidInputError(f"spread cannot be negative, got {s}")
    return s * spec.contract_size * D(volume) * spec.conversion_to_account()


def commission_cost(volume: Decimal | float, rate_per_unit: Decimal | float) -> Decimal:
    """Commission for ``volume`` units at ``rate_per_unit`` per unit (per side)."""
    rate = D(rate_per_unit)
    if rate < 0:
        raise InvalidInputError(f"commission rate cannot be negative, got {rate}")
    return D(volume) * rate


def commission_pct_cost(spec: InstrumentSpec, volume: Decimal | float,
                        price: Decimal | float, pct: Decimal | float) -> Decimal:
    """Commission as a percentage of notional (per side), account currency."""
    rate = D(pct)
    if rate < 0:
        raise InvalidInputError(f"commission percentage cannot be negative, got {rate}")
    return notional_exposure(spec, volume, price) * rate


def swap_cost(volume: Decimal | float, nights: int,
              rate_per_unit_per_night: Decimal | float) -> Decimal:
    """Financing/swap charge for holding ``nights`` nights, account currency.

    ``rate_per_unit_per_night`` is charged per volume unit per night (sign
    follows the broker's long/short convention; the caller supplies the
    signed rate).
    """
    if nights < 0:
        raise InvalidInputError(f"nights cannot be negative, got {nights}")
    rate = D(rate_per_unit_per_night)
    return D(volume) * rate * nights


def pct_return(profit: Decimal | float, invested: Decimal | float) -> Decimal:
    """Percentage return on the invested amount."""
    base = D(invested)
    if base <= 0:
        raise InvalidInputError(f"invested amount must be positive, got {base}")
    return D(profit) / base


def compound(initial: Decimal | float, period_returns: list[Decimal | float]) -> list[Decimal]:
    """Multiplicative equity path: equity_t = equity_{t-1} * (1 + r_t).

    Returns ``len(period_returns) + 1`` points including the initial equity.
    Each return must be > -1 (a -100% return ends the path with zero).
    """
    equity = D(initial)
    if equity <= 0:
        raise InvalidInputError(f"initial equity must be positive, got {equity}")
    path = [equity]
    for r in period_returns:
        rate = D(r)
        if rate <= -1:
            raise InvalidInputError(f"period return must be > -1, got {rate}")
        equity *= Decimal(1) + rate
        path.append(equity)
    return path
