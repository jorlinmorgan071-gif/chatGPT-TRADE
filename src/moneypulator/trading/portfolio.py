"""Deterministic portfolio quantitative calculations (Zhimski, Mission 04).

Scope honesty: this module provides exact, deterministic PORTFOLIO-LEVEL
quant calculations for research and analysis — notional exposure, currency
concentration, aggregate (correlation-adjusted) risk, daily loss tracking,
drawdown and margin utilisation. It is a complement to, never a duplicate
of, Eurelia's server-side ``RiskGuardian`` (which gates individual order
SUBMISSION at the tool layer). Nothing here blocks orders; callers use it
to measure and explain portfolio state.

All monetary arithmetic is Decimal; inputs are validated instrument specs
(no guessed contract metadata). Correlations are caller-supplied
assumptions — they are REPORTED as assumptions, never as measurements.
"""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from ..errors import InvalidInputError
from .instruments import InstrumentSpec
from .stats import max_drawdown
from .trade_math import notional_exposure
from .units import D

Direction = Literal["long", "short"]


class PortfolioPosition(BaseModel):
    """One position in a portfolio analysis (validated instrument contract)."""

    model_config = ConfigDict(extra="forbid")

    instrument: InstrumentSpec
    direction: Direction
    volume: Decimal = Field(gt=0)
    entry_price: Decimal = Field(gt=0)
    #: current mark; defaults to the entry price when omitted (stated in output)
    current_price: Decimal | None = Field(default=None, gt=0)
    #: stop distance in PRICE units; a position without it has unknown risk
    stop_price: Decimal | None = Field(default=None, gt=0)
    #: leverage for margin computation (1..500)
    leverage: Decimal = Field(default=Decimal("30"), gt=0, le=500)


def position_notional(position: PortfolioPosition) -> Decimal:
    """|Notional| exposure of one position in ACCOUNT currency."""
    price = position.current_price if position.current_price is not None \
        else position.entry_price
    return notional_exposure(position.instrument, position.volume, price)


def position_risk(position: PortfolioPosition) -> Decimal | None:
    """Money lost at the stop for one position (account currency), or None
    when no stop is supplied (risk unknown — reported, never guessed)."""
    entry = position.entry_price
    stop = position.stop_price
    if stop is None:
        return None
    factor = Decimal(1) if position.direction == "long" else Decimal(-1)
    # loss magnitude when price moves against the position to the stop
    adverse = (entry - stop) * factor
    if adverse <= 0:
        raise InvalidInputError(
            f"stop for {position.instrument.symbol} is on the wrong side of "
            f"entry for a {position.direction} position"
        )
    spec = position.instrument
    return adverse * spec.contract_size * position.volume * spec.conversion_to_account()


def portfolio_exposure(positions: list[PortfolioPosition]) -> dict[str, Any]:
    """Total notional exposure with per-instrument and currency breakdowns.

    Concentration is the share of |notional| per instrument and per QUOTE
    currency bucket. Long/short netting happens only inside a currency
    bucket (gross exposure is reported alongside).
    """
    if not positions:
        raise InvalidInputError("portfolio analysis requires at least one position")
    total = sum((position_notional(p) for p in positions), Decimal(0))
    if total <= 0:
        raise InvalidInputError("portfolio total exposure must be positive")

    by_instrument: dict[str, dict[str, Decimal]] = {}
    by_currency: dict[str, dict[str, Decimal]] = {}
    for position in positions:
        symbol = position.instrument.symbol
        quote = position.instrument.quote or "?"
        notional = position_notional(position)
        signed = notional if position.direction == "long" else -notional
        bucket = by_instrument.setdefault(
            symbol, {"notional": Decimal(0), "signed": Decimal(0)}
        )
        bucket["notional"] += notional
        bucket["signed"] += signed
        cur = by_currency.setdefault(
            quote, {"gross": Decimal(0), "net": Decimal(0)}
        )
        cur["gross"] += notional
        cur["net"] += signed

    def pct(value: Decimal) -> str:
        return str((value / total).quantize(Decimal("0.0001")))

    return {
        "total_notional": str(total),
        "account_currency": positions[0].instrument.account_currency,
        "gross_concentration": {
            symbol: {
                "notional": str(bucket["notional"]),
                "signed": str(bucket["signed"]),
                "share": pct(bucket["notional"]),
            }
            for symbol, bucket in by_instrument.items()
        },
        "currency_buckets": {
            currency: {
                "gross": str(bucket["gross"]),
                "net": str(bucket["net"]),
                "gross_share": pct(bucket["gross"]),
            }
            for currency, bucket in by_currency.items()
        },
        "notes": [
            "concentration uses |notional| per instrument and per quote currency",
            "currency buckets do NOT convert bases — FX base-currency netting "
            "requires conversion rates beyond contract metadata",
        ],
    }


def aggregate_risk(
    positions: list[PortfolioPosition],
    correlations: dict[str, dict[str, float]] | None = None,
) -> dict[str, Any]:
    """Aggregate portfolio risk with optional correlation adjustment.

    Without correlations: simple sum of per-position stop risks (an upper
    bound assuming perfectly coincident stops). With a caller-supplied
    correlation matrix, the correlation-adjusted aggregate is
    ``sqrt(sum_ij rho_ij * r_i * r_j)`` — the standard variance-style
    aggregation under the stated correlation ASSUMPTIONS (reported as
    assumptions, never measurements).
    """
    if not positions:
        raise InvalidInputError("portfolio analysis requires at least one position")
    risks: dict[str, Decimal] = {}
    unknown: list[str] = []
    for position in positions:
        risk = position_risk(position)
        if risk is None:
            unknown.append(position.instrument.symbol)
        else:
            risks[position.instrument.symbol] = risk
    if not risks and unknown:
        return {
            "total_stop_risk": None,
            "positions_with_unknown_risk": unknown,
            "note": "no position carries a stop — aggregate risk is undefined, "
                    "not zero",
        }

    naive = sum(risks.values(), Decimal(0))
    result: dict[str, Any] = {
        "total_stop_risk": str(naive),
        "per_position": {s: str(r) for s, r in risks.items()},
        "positions_with_unknown_risk": unknown,
        "note": "naive sum assumes all stops hit simultaneously (worst case)",
    }

    if correlations is not None:
        for a in correlations:
            for b, value in correlations[a].items():
                if not -1.0 <= value <= 1.0:
                    raise InvalidInputError(
                        f"correlation {a}/{b} out of range [-1, 1]: {value}"
                    )
        symbols = list(risks)
        acc = Decimal(0)
        for a in symbols:
            for b in symbols:
                rho = D(str(correlations.get(a, {}).get(b, 0.0)))
                acc += rho * risks[a] * risks[b]
        adjusted = abs(acc).sqrt()
        high_pairs = [
            (a, b, correlations[a][b])
            for a in correlations for b in correlations[a]
            if a != b and abs(correlations[a][b]) >= 0.7
        ]
        result["correlation_adjusted_risk"] = str(adjusted)
        result["highly_correlated_pairs"] = [
            {"a": a, "b": b, "rho": rho} for a, b, rho in high_pairs
        ]
        result["correlation_assumptions"] = (
            "correlation-adjusted aggregate = sqrt(sum_ij rho_ij * r_i * r_j) "
            "under CALLER-SUPPLIED correlation assumptions; they are inputs, "
            "not measurements"
        )
    return result


def margin_utilization(
    positions: list[PortfolioPosition], equity: Decimal | float,
) -> dict[str, Any]:
    """Required margin vs equity (per position and total).

    Margin = |notional| / leverage per position. Utilisation > 1 (100%)
    is reported as a breach flag — analysis only; order gating is
    Eurelia's RiskGuardian.
    """
    if not positions:
        raise InvalidInputError("portfolio analysis requires at least one position")
    eq = D(equity)
    if eq <= 0:
        raise InvalidInputError(f"equity must be positive, got {eq}")
    per_position: dict[str, str] = {}
    total_margin = Decimal(0)
    for position in positions:
        notional = position_notional(position)
        margin = notional / position.leverage
        total_margin += margin
        per_position[position.instrument.symbol] = str(margin)
    utilization = total_margin / eq
    return {
        "equity": str(eq),
        "total_margin_required": str(total_margin),
        "utilization": str(utilization.quantize(Decimal("0.0001"))),
        "free_margin": str(eq - total_margin),
        "per_position_margin": per_position,
        "breach": utilization > 1,
        "breach_note": (
            "required margin exceeds equity (analysis flag; order-submission "
            "gating is the RiskGuardian's, not this module's)"
        ) if utilization > 1 else None,
    }


def daily_loss_status(
    daily_pnls: Sequence[Decimal | float], *, limit: Decimal | float,
) -> dict[str, Any]:
    """Cumulative daily loss vs a caller-supplied limit.

    ``daily_pnls`` is the running list of today's realised entries (most
    recent last). Breach is cumulative loss beyond the limit; the count of
    entries AFTER breach shows how much activity continued past it.
    """
    limit_value = D(limit)
    if limit_value <= 0:
        raise InvalidInputError(f"loss limit must be positive, got {limit_value}")
    if not daily_pnls:
        return {
            "cumulative_pnl": "0", "limit": str(limit_value),
            "loss_breached": False, "entries_after_breach": 0,
            "note": "no entries yet today",
        }
    cumulative = Decimal(0)
    breached = False
    entries_after = 0
    for pnl in daily_pnls:
        cumulative += D(pnl)
        if breached:
            entries_after += 1
        if cumulative <= -limit_value:
            breached = True
    return {
        "cumulative_pnl": str(cumulative),
        "limit": str(limit_value),
        "loss_breached": breached,
        "entries_after_breach": entries_after,
        "note": (
            "cumulative daily loss reached the configured limit"
            if breached else "within the daily loss limit"
        ),
    }


def drawdown_status(equity_curve: list[float]) -> dict[str, Any]:
    """Current/max drawdown of an equity curve (reuse of the tested engine)."""
    if len(equity_curve) < 2:
        raise InvalidInputError("drawdown needs at least two equity points")
    dd = max_drawdown(equity_curve)
    return {
        "max_drawdown_absolute": dd.absolute,
        "max_drawdown_pct": dd.percentage,
        "current_drawdown": _current_drawdown(equity_curve),
    }


def _current_drawdown(equity: list[float]) -> float:
    """Drawdown AT the latest point (running peak minus last value)."""
    peak = max(equity)
    return peak - equity[-1]


# --------------------------------------------------------------------------- #
# Mission 05 section 4: instrument-aware currency exposure
# --------------------------------------------------------------------------- #

def currency_exposure(
    positions: list[PortfolioPosition],
    *,
    rates: dict[str, Decimal | float] | None = None,
) -> dict[str, Any]:
    """Per-CURRENCY signed exposure decomposed per instrument legs.

    Instrument-aware decomposition: a forex/crypto position is TWO legs -
    long EURUSD 1.0 lot is +contract_size EUR and -contract_size * price
    USD (and mirrored for shorts). Non-FX instruments (no base) carry only
    their quote-currency leg. Aggregation is PER CURRENCY in that
    currency's native units - different currencies are never summed
    together. When the caller supplies per-currency conversion ``rates``
    (to the account currency), each bucket is additionally expressed in
    account currency, labelled as CALLER-SUPPLIED rates; missing rates
    are reported per currency, never defaulted.
    """
    if not positions:
        raise InvalidInputError("currency exposure requires at least one position")
    buckets: dict[str, dict[str, Decimal]] = {}
    leg_count: dict[str, int] = {}
    for position in positions:
        spec = position.instrument
        price = position.current_price if position.current_price is not None \
            else position.entry_price
        sign = Decimal(1) if position.direction == "long" else Decimal(-1)
        units = spec.contract_size * position.volume
        legs: list[tuple[str, Decimal]] = []
        if spec.base:
            legs.append((spec.base, sign * units))
        legs.append((spec.quote or "?", -sign * units * price))
        for currency, amount in legs:
            bucket = buckets.setdefault(
                currency, {"gross": Decimal(0), "net": Decimal(0)}
            )
            bucket["gross"] += abs(amount)
            bucket["net"] += amount
            leg_count[currency] = leg_count.get(currency, 0) + 1

    out: dict[str, Any] = {
        "account_currency": positions[0].instrument.account_currency,
        "per_currency": {
            currency: {
                "net_native": str(bucket["net"]),
                "gross_native": str(bucket["gross"]),
                "legs": leg_count[currency],
                "note": f"amounts in {currency} (native units); currencies "
                        "are never summed across",
            }
            for currency, bucket in buckets.items()
        },
        "note": "decomposition: long base/short quote for FX pairs "
                "(short mirrored); non-FX instruments contribute their "
                "quote-currency leg only",
    }
    if rates is not None:
        account = positions[0].instrument.account_currency
        converted: dict[str, dict[str, str]] = {}
        missing: list[str] = []
        for currency, bucket in buckets.items():
            if currency == account:
                converted[currency] = {
                    "net_account": str(bucket["net"]),
                    "gross_account": str(bucket["gross"]),
                    "rate": "1 (account currency itself)",
                }
            elif currency in rates:
                rate = D(rates[currency])
                converted[currency] = {
                    "net_account": str(bucket["net"] * rate),
                    "gross_account": str(bucket["gross"] * rate),
                    "rate": str(rate),
                }
            else:
                missing.append(currency)
        out["account_currency_view"] = {
            "account_currency": account,
            "per_currency": converted,
            "missing_rates": missing,
            "note": "conversion uses CALLER-SUPPLIED per-currency rates "
                    "(labelled inputs, not measurements); currencies "
                    "without a rate stay native and are listed",
        }
    return out


# --------------------------------------------------------------------------- #
# Mission 05 section 4: labelled correlation inputs
# --------------------------------------------------------------------------- #

class CorrelationInput(BaseModel):
    """One caller-supplied pairwise correlation with its full provenance.

    A correlation without a source, window and method is not accepted:
    the directive forbids fabricated or unlabelled correlation values.
    """

    model_config = ConfigDict(extra="forbid")

    symbol_a: str = Field(min_length=1, max_length=32)
    symbol_b: str = Field(min_length=1, max_length=32)
    rho: float = Field(ge=-1.0, le=1.0)
    source: str = Field(min_length=2, max_length=128,
                         description="e.g. 'user-estimate', 'historic returns'")
    window: str = Field(min_length=1, max_length=64,
                        description="e.g. '90d of 1h returns'")
    method: str = Field(min_length=2, max_length=64,
                        description="e.g. 'pearson-returns'")

    def key(self) -> tuple[str, str]:
        return tuple(sorted((self.symbol_a, self.symbol_b)))  # type: ignore[return-value]


def aggregate_risk_labelled(
    positions: list[PortfolioPosition],
    inputs: list[CorrelationInput],
) -> dict[str, Any]:
    """Correlation-adjusted aggregate risk over LABELLED inputs only.

    Same math as the legacy path (sqrt of the variance-style sum) but
    every used pair carries its source/window/method label in the output
    and the assumptions are stated per pair. Unsupplied pairs default to
    zero correlation EXCEPT the diagonal (1.0) - and the defaults are
    reported explicitly, never silently.
    """
    if not positions:
        raise InvalidInputError("portfolio analysis requires at least one position")
    risks: dict[str, Decimal] = {}
    unknown: list[str] = []
    for position in positions:
        risk = position_risk(position)
        if risk is None:
            unknown.append(position.instrument.symbol)
        else:
            risks[position.instrument.symbol] = risk
    if not risks:
        return {
            "total_stop_risk": None,
            "positions_with_unknown_risk": unknown,
            "note": "no position carries a stop - aggregate risk is "
                    "undefined, not zero",
        }
    naive = sum(risks.values(), Decimal(0))
    labelled: dict[tuple[str, str], CorrelationInput] = {
        item.key(): item for item in inputs
    }
    for item in inputs:
        if item.symbol_a == item.symbol_b:
            raise InvalidInputError(
                "self-correlation inputs are not accepted (the diagonal is "
                "1 by construction): "
                f"{item.symbol_a}"
            )
    symbols = list(risks)
    acc = Decimal(0)
    used_pairs: list[dict[str, Any]] = []
    defaulted_pairs: list[list[str]] = []
    for a in symbols:
        for b in symbols:
            if a == b:
                rho = Decimal(1)
            else:
                key = (a, b) if a <= b else (b, a)
                found = labelled.get(key)
                if found is None:
                    rho = Decimal(0)
                    if [a, b] not in defaulted_pairs and a < b:
                        defaulted_pairs.append([a, b])
                else:
                    rho = D(str(found.rho))
            acc += rho * risks[a] * risks[b]
    adjusted = abs(acc).sqrt()
    for (a, b), item in sorted(labelled.items()):
        if a in risks and b in risks:
            used_pairs.append({
                "pair": [a, b],
                "rho": item.rho,
                "source": item.source,
                "window": item.window,
                "method": item.method,
                "classification": "caller-supplied assumption - reported as "
                                   "an input, never as a measurement",
            })
    return {
        "total_stop_risk": str(naive),
        "per_position": {s: str(r) for s, r in risks.items()},
        "positions_with_unknown_risk": unknown,
        "note": "naive sum assumes all stops hit simultaneously (worst "
                "case)",
        "correlation_adjusted_risk": str(adjusted),
        "correlation_inputs": {
            "used": used_pairs,
            "defaulted_to_zero": defaulted_pairs,
            "default_note": "pairs without a supplied input default to "
                            "ZERO correlation (conservative for "
                            "diversification claims) and are listed",
            "assumption": "correlation-adjusted aggregate = sqrt(sum_ij "
                          "rho_ij * r_i * r_j) under the LABELLED "
                          "caller-supplied assumptions above",
        },
    }


# --------------------------------------------------------------------------- #
# Mission 05 section 4: deterministic risk summary schema
# --------------------------------------------------------------------------- #

RISK_SUMMARY_SCHEMA_VERSION = "risk-summary/1.0"

#: The platform RiskGuardian's authoritative limit field names (Eurelia's
#: server-side risk contract, verified read-only at
#: origin/agent/eurelia-market @ fb42950 - risk_guardian._LIMIT_FIELDS).
#: Published here so consumers of this ANALYSIS schema can correlate the
#: summary's flags with the limits the SERVER-SIDE guardian actually
#: enforces. This module never enforces them - gating stays Eurelia's.
PLATFORM_RISK_LIMIT_VOCABULARY: tuple[str, ...] = (
    "max_risk_per_trade_pct", "max_position_value",
    "max_aggregate_exposure", "max_open_positions",
    "max_daily_loss_pct", "max_equity_drawdown_pct",
    "min_trade_interval_seconds",
)


def risk_summary(
    positions: list[PortfolioPosition],
    *,
    equity: Decimal | float,
    daily_pnls: Sequence[Decimal | float] | None = None,
    daily_loss_limit: Decimal | float | None = None,
    equity_curve: list[float] | None = None,
    correlation_inputs: list[CorrelationInput] | None = None,
    rates: dict[str, Decimal | float] | None = None,
) -> dict[str, Any]:
    """One deterministic portfolio risk summary for platform consumers.

    Intended consumption: Lin's Risk Guardian and Eurelia's server-side
    risk enforcement may render or forward this schema; it is ANALYSIS
    ONLY - order-submission gating stays theirs (never duplicated here).
    Sections: exposure, currency exposure, risk (naive + labelled
    correlation-adjusted), margin, daily loss, drawdown, flags.
    """
    if not positions:
        raise InvalidInputError("risk summary requires at least one position")
    flags: list[str] = []

    exposure = portfolio_exposure(positions)
    currencies = currency_exposure(positions, rates=rates)
    margin = margin_utilization(positions, equity)
    if margin["breach"]:
        flags.append("margin_breach: required margin exceeds equity")

    risk = (
        aggregate_risk_labelled(positions, correlation_inputs or [])
        if correlation_inputs is not None
        else aggregate_risk(positions)
    )
    if risk.get("total_stop_risk") is None:
        flags.append("unknown_risk: positions without stops - aggregate "
                     "risk undefined")

    daily: dict[str, Any] | None = None
    if daily_pnls is not None:
        if daily_loss_limit is None:
            raise InvalidInputError(
                "daily_loss_limit is required when daily_pnls are supplied"
            )
        daily = daily_loss_status(daily_pnls, limit=daily_loss_limit)
        if daily.get("loss_breached"):
            flags.append("daily_loss_breached: cumulative loss reached the "
                         "configured limit")

    drawdown: dict[str, Any] | None = None
    if equity_curve is not None:
        drawdown = drawdown_status(equity_curve)
        if drawdown["max_drawdown_pct"] > 50.0:
            flags.append("drawdown_gt_50pct: severe historical drawdown")

    return {
        "schema": RISK_SUMMARY_SCHEMA_VERSION,
        "account_currency": positions[0].instrument.account_currency,
        "platform_risk_limits_enforced_by": {
            "authority": "Eurelia's server-side RiskGuardian "
                         "(verified at agent/eurelia-market @ fb42950)",
            "limit_fields": list(PLATFORM_RISK_LIMIT_VOCABULARY),
            "note": "this schema is ANALYSIS ONLY; none of those limits are "
                    "enforced here - order gating is never duplicated",
        },
        "position_count": len(positions),
        "exposure": exposure,
        "currency_exposure": currencies,
        "risk": risk,
        "margin": margin,
        "daily_loss": daily,
        "drawdown": drawdown,
        "flags": flags,
        "consumer_note": (
            "deterministic analysis for rendering/forwarding by the risk "
            "guardian and server-side risk enforcement; order-submission "
            "gating is NOT performed here and must not be inferred from "
            "these flags alone"
        ),
    }
