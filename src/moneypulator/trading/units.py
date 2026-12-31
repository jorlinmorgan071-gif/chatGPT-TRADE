"""Precision helpers for money, price and volume arithmetic.

``D`` builds a ``Decimal`` from any boundary type through the shortest
string representation — identical to pydantic's coercion — so decimal
semantics (``0.1 + 0.2 == 0.3``) hold for values arriving as JSON floats.
Statistical code (``stats.py``) stays on floats by design; these helpers
must not leak into it.
"""

from __future__ import annotations

from decimal import ROUND_FLOOR, Decimal


def D(value: Decimal | float | int | str) -> Decimal:
    """Convert a boundary value to an exact ``Decimal`` (via ``str``)."""
    if isinstance(value, Decimal):
        return value
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, str):
        return Decimal(value)
    return Decimal(str(value))


def to_float(value: Decimal | float) -> float:
    """Decimal -> float at the JSON boundary only."""
    return float(value)


def is_multiple_of(value: Decimal, step: Decimal) -> bool:
    """True when ``value`` is an exact integer multiple of ``step``."""
    if step == 0:
        return False
    return value % step == 0


def snap_down_to_step(value: Decimal, step: Decimal) -> Decimal:
    """Largest multiple of ``step`` not exceeding ``value`` (never rounds up)."""
    if step <= 0:
        raise ValueError("step must be positive")
    return (value / step).to_integral_value(rounding=ROUND_FLOOR) * step


def quantize(value: Decimal, places: int) -> Decimal:
    """Round to ``places`` decimal places (half-even, Decimal default)."""
    quantum = Decimal(1).scaleb(-places)
    return value.quantize(quantum)


def decimal_places(step: Decimal) -> int:
    """Number of decimal places a step/precision value represents."""
    exponent = step.as_tuple().exponent
    if not isinstance(exponent, int):  # NaN/Infinity exponents
        raise ValueError("step must be a finite Decimal")
    return max(0, -exponent)
