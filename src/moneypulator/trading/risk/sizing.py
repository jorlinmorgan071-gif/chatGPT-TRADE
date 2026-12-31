"""Position sizing from equity and risk percentage.

Deterministic and Decimal-based. The output volume is snapped DOWN onto the
instrument's lot grid (never up) and re-validated against min/max; the
actually-at-risk amount after snapping is reported so the caller can see the
true risk, which is <= the requested risk.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from ...errors import InvalidInputError
from ..instruments import InstrumentSpec
from ..trade_math import margin_required
from ..units import D


@dataclass(frozen=True)
class SizingResult:
    volume: Decimal
    requested_risk: Decimal
    actual_risk: Decimal
    raw_volume: Decimal
    value_per_pip: Decimal
    notes: list[str] = field(default_factory=list)


def position_size(spec: InstrumentSpec, equity: Decimal | float,
                  risk_pct: Decimal | float, stop_distance: Decimal | float,
                  *, reference_price: Decimal | float,
                  leverage: Decimal | float | None = None) -> SizingResult:
    """Volume such that a stop-out at ``stop_distance`` loses the risk budget.

    ``risk_pct`` is a fraction of equity (0.001 = 0.1%); ``stop_distance``
    is in price units (> 0). The conversion quote->account is taken from the
    instrument spec (validated, never guessed). When the computed volume
    exceeds ``max_volume`` it is capped there and the shortfall is reported
    as a note; when the snapped volume falls below ``min_volume`` the
    requested risk is infeasible and the call is rejected with the minimum
    viable risk budget in the error details.
    """
    eq = D(equity)
    if eq <= 0:
        raise InvalidInputError(f"equity must be positive, got {eq}")
    pct = D(risk_pct)
    if pct <= 0 or pct > 1:
        raise InvalidInputError(f"risk_pct must be within (0, 1] (fraction of equity), got {pct}")
    stop = D(stop_distance)
    if stop <= 0:
        raise InvalidInputError(f"stop_distance must be positive, got {stop}")
    risk_amount = eq * pct

    # Loss per volume unit at the stop: stop_distance * contract_size, in
    # quote currency, converted into account currency.
    loss_per_unit = stop * spec.contract_size * spec.conversion_to_account()
    raw_volume = risk_amount / loss_per_unit

    # Infeasible budgets are rejected with the MINIMUM VIABLE budget in
    # the details (Mission 05: the rejection must be precise, not just
    # "volume must be positive").
    if raw_volume < spec.min_volume:
        minimum_budget = spec.min_volume * loss_per_unit
        raise InvalidInputError(
            f"requested risk {risk_amount} cannot fund the minimum volume "
            f"{spec.min_volume} for {spec.symbol} (minimum viable risk "
            f"budget {minimum_budget})",
            details={
                "requested_risk": str(risk_amount),
                "minimum_volume": str(spec.min_volume),
                "minimum_viable_risk_budget": str(minimum_budget),
                "loss_per_volume_unit": str(loss_per_unit),
            },
        )

    notes: list[str] = []
    capped = raw_volume > spec.max_volume
    target = spec.max_volume if capped else raw_volume
    volume = spec.normalize_volume(target)
    if capped:
        notes.append(
            f"raw volume {raw_volume} exceeds max volume {spec.max_volume}; capped "
            f"(requested risk cannot be fully allocated to this position)"
        )
    elif volume != raw_volume:
        notes.append(f"volume snapped down to lot step {spec.lot_step} from raw {raw_volume}")
    else:
        notes.append(f"volume on lot grid at {volume}")

    actual_risk = volume * loss_per_unit
    if leverage is not None:
        # Validate the leverage here so sizing failures include margin checks.
        margin_required(spec, volume, reference_price, leverage)
    return SizingResult(
        volume=volume,
        requested_risk=risk_amount,
        actual_risk=actual_risk,
        raw_volume=raw_volume,
        value_per_pip=spec.value_per_pip(volume),
        notes=notes,
    )


def validate_volume(spec: InstrumentSpec, volume: Decimal | float) -> Decimal:
    """Validate a volume against the instrument grid (snap down + bounds)."""
    return spec.normalize_volume(volume)
