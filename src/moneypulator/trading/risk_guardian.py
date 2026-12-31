"""Risk Guardian: server-enforced demo-trading limits.

Every demo order submission passes through :func:`RiskGuardian.check_order`
immediately before routing to a broker adapter. The check runs SERVER-SIDE
inside the tool pipeline (permission-checked, recorded, evented) — direct
tool calls cannot bypass it because the broker seam is only reachable via
the tools that call the guardian first.

Money math is Decimal (deterministic). Interpretations are documented per
limit; all defaults are deliberately conservative.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from sqlalchemy import select

from ..common import utcnow
from ..db.models import DemoAccount, Order, Position, RiskLimitsRow
from ..market_data.persistence import latest_reference_price

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

#: Conservative platform defaults (apply when a user has no explicit row).
DEFAULT_MAX_RISK_PER_TRADE_PCT = Decimal("1.0")      # 1% of equity per order
DEFAULT_MAX_POSITION_VALUE = Decimal("5000")        # account currency units
DEFAULT_MAX_AGGREGATE_EXPOSURE = Decimal("20000")   # across all open positions
DEFAULT_MAX_OPEN_POSITIONS = 5
DEFAULT_MAX_DAILY_LOSS_PCT = Decimal("3.0")         # 3% of starting balance
DEFAULT_MAX_DRAWDOWN_PCT = Decimal("10.0")          # 10% below starting balance
DEFAULT_MIN_TRADE_INTERVAL_SECONDS = 60

#: Quotation used for all money comparisons.
_Q8 = Decimal("0.00000001")


@dataclass(frozen=True)
class RiskDecision:
    """Outcome of a pre-submission risk check."""

    allowed: bool
    limit: str | None
    reason: str
    observed: dict[str, Any] | None = None

    @classmethod
    def deny(
        cls, limit: str, reason: str, observed: dict[str, Any] | None = None
    ) -> RiskDecision:
        return cls(False, limit, reason, observed)

    @classmethod
    def allow(cls) -> RiskDecision:
        return cls(True, None, "risk limits satisfied")


class RiskGuardian:
    """All limit enforcement for demo order submission."""

    def limits_for(self, session: Session, user_id: str) -> RiskLimitsRow:
        """The user's limit row, created with defaults on first access."""
        row = session.scalar(select(RiskLimitsRow).where(RiskLimitsRow.user_id == user_id))
        if row is not None:
            return row
        row = RiskLimitsRow(
            id=_new_risk_id(),
            user_id=user_id,
            max_risk_per_trade_pct=float(DEFAULT_MAX_RISK_PER_TRADE_PCT),
            max_position_value=float(DEFAULT_MAX_POSITION_VALUE),
            max_aggregate_exposure=float(DEFAULT_MAX_AGGREGATE_EXPOSURE),
            max_open_positions=DEFAULT_MAX_OPEN_POSITIONS,
            max_daily_loss_pct=float(DEFAULT_MAX_DAILY_LOSS_PCT),
            max_equity_drawdown_pct=float(DEFAULT_MAX_DRAWDOWN_PCT),
            min_trade_interval_seconds=DEFAULT_MIN_TRADE_INTERVAL_SECONDS,
            allowed_instruments=None,
        )
        session.add(row)
        session.flush()
        return row

    #: Columns that participate in the versioned before/after audit trail.
    _LIMIT_FIELDS = (
        "max_risk_per_trade_pct", "max_position_value",
        "max_aggregate_exposure", "max_open_positions",
        "max_daily_loss_pct", "max_equity_drawdown_pct",
        "min_trade_interval_seconds",
    )

    def _limit_snapshot(self, row: RiskLimitsRow) -> dict[str, Any]:
        return {
            "max_risk_per_trade_pct": float(row.max_risk_per_trade_pct),
            "max_position_value": float(row.max_position_value),
            "max_aggregate_exposure": float(row.max_aggregate_exposure),
            "max_open_positions": int(row.max_open_positions),
            "max_daily_loss_pct": float(row.max_daily_loss_pct),
            "max_equity_drawdown_pct": float(row.max_equity_drawdown_pct),
            "min_trade_interval_seconds": int(row.min_trade_interval_seconds),
        }

    def set_limits(
        self, session: Session, user_id: str, overrides: dict[str, Any]
    ) -> tuple[RiskLimitsRow, dict[str, Any]]:
        """Apply limit overrides for the user and return ``(row, change)``.

        Every change is VERSIONED: an audit event records the exact
        before/after values and which fields changed, so limit history is
        reconstructable (the tool invocation that caused it is recorded
        separately by the tool registry). Limits are per-user by
        construction (unique row per user).
        """
        from ..security import audit

        row = self.limits_for(session, user_id)
        before = self._limit_snapshot(row)
        changed: list[str] = []
        for key, value in overrides.items():
            if value is not None and hasattr(row, key):
                setattr(row, key, value)
                changed.append(key)
        after = self._limit_snapshot(row)
        session.flush()
        if changed:
            audit.record(
                session,
                action="risk.limits.set",
                resource=f"risk_limits:{user_id}",
                result="allowed",
                actor_user_id=user_id,
                details={
                    "changed": changed,
                    "before": before,
                    "after": after,
                },
            )
        change = {"changed": changed, "before": before, "after": after}
        return row, change

    def emergency_stop(self, session: Session, user_id: str, reason: str) -> RiskLimitsRow:
        from ..security import audit

        row = self.limits_for(session, user_id)
        row.emergency_stop = True
        row.emergency_stop_at = utcnow()
        row.emergency_stop_reason = reason[:255]
        session.flush()
        audit.record(
            session,
            action="risk.emergency_stop.set",
            resource=f"risk_limits:{user_id}",
            result="allowed",
            actor_user_id=user_id,
            reason=reason[:255],
        )
        return row

    def clear_emergency_stop(self, session: Session, user_id: str) -> RiskLimitsRow:
        from ..security import audit

        row = self.limits_for(session, user_id)
        row.emergency_stop = False
        row.emergency_stop_reason = None
        session.flush()
        audit.record(
            session,
            action="risk.emergency_stop.clear",
            resource=f"risk_limits:{user_id}",
            result="allowed",
            actor_user_id=user_id,
        )
        return row

    # ------------------------------------------------------------------ #
    # Pre-submission enforcement
    # ------------------------------------------------------------------ #

    def check_order(
        self,
        session: Session,
        *,
        user_id: str,
        account: DemoAccount,
        instrument: str,
        order_type: str,
        quantity: float,
        reference_price: float | None,
        reference_price_age_seconds: float | None,
        market_data_operational: bool,
        now: datetime | None = None,
        max_reference_age_seconds: float = 60.0,
        stop_distance: float | None = None,
        reference_provider: str | None = None,
    ) -> RiskDecision:
        """Evaluate every server-side limit for one order attempt.

        ``reference_price`` is the freshest observed provider price for the
        instrument (from market_observations; freshness measured from the
        quote time or the completed candle's close time). Without fresh
        market data the order is refused: refusing beats guessing.
        ``max_reference_age_seconds`` defaults to the 60s quote window;
        callers working on slower timeframes (mission ticks) pass a
        timeframe-scaled threshold. ``reference_provider`` names the
        provider that produced the reference; non-executable reference-rate
        providers (daily middle rates) are refused as execution pricing.
        """
        now = now or utcnow()
        limits = self.limits_for(session, user_id)

        if limits.emergency_stop:
            return RiskDecision.deny(
                "emergency_stop",
                f"emergency stop active since "
                f"{limits.emergency_stop_at.isoformat() if limits.emergency_stop_at else 'unknown'}"
                f" ({limits.emergency_stop_reason or 'no reason recorded'})",
            )

        if limits.allowed_instruments and instrument not in limits.allowed_instruments:
            return RiskDecision.deny(
                "allowed_instruments",
                f"instrument {instrument!r} is not in the allowed list",
            )

        # Provider executability: a published daily reference rate is NOT
        # executable pricing - the guardian refuses to risk-assess (and
        # the paper venue refuses to fill) on it.
        if order_type == "market" and reference_provider is not None:
            # Deny only KNOWN non-executable providers (daily reference
            # rates); other names carry their own observation semantics.
            from ..market_data.service import PROVIDER_CLASSES

            provider_cls = PROVIDER_CLASSES.get(reference_provider)
            if provider_cls is not None and not provider_cls.executable_pricing:
                return RiskDecision.deny(
                    "provider_not_executable",
                    f"reference provider {reference_provider!r} is a "
                    "non-executable reference-rate source; paper execution "
                    "requires executable pricing (intraday quotes), not "
                    "published reference rates",
                    {"provider": reference_provider},
                )

        # Market data freshness: a market order needs a current reference
        # price to be risk-assessable at all.
        if order_type == "market":
            if not market_data_operational:
                return RiskDecision.deny(
                    "provider_health", "market data is not operational"
                )
            if reference_price is None:
                return RiskDecision.deny(
                    "stale_market_data",
                    f"no persisted observation for {instrument!r}; refusing to guess",
                )
            if (
                reference_price_age_seconds is not None
                and reference_price_age_seconds > max_reference_age_seconds
            ):
                return RiskDecision.deny(
                    "stale_market_data",
                    f"reference price is {reference_price_age_seconds:.0f}s old "
                    f"(> {max_reference_age_seconds:g}s); refusing to submit "
                    "on stale data",
                    {"age_seconds": round(reference_price_age_seconds, 1)},
                )

        notional = Decimal(str(quantity)) * (
            Decimal(str(reference_price)) if reference_price is not None else Decimal(0)
        )
        equity = Decimal(str(account.current_balance)).quantize(_Q8)
        starting = Decimal(str(account.starting_balance)).quantize(_Q8)

        # Per-trade risk: with a stop distance (strategy-sized orders) the
        # honest max loss is quantity * stop_distance; without one the
        # conservative interpretation is the full notional at risk.
        if stop_distance is not None and stop_distance > 0:
            at_risk = Decimal(str(quantity)) * Decimal(str(stop_distance))
            risk_basis = f"stop-based max loss {at_risk}"
        else:
            at_risk = notional
            risk_basis = f"full notional {notional}"
        if equity > 0 and at_risk > equity * Decimal(str(limits.max_risk_per_trade_pct)) / 100:
            return RiskDecision.deny(
                "max_risk_per_trade_pct",
                f"order {risk_basis} exceeds "
                f"{limits.max_risk_per_trade_pct}% of equity {equity}",
                {"at_risk": float(at_risk), "risk_basis": (
                    "stop_distance" if stop_distance is not None else "notional"
                ), "equity": float(equity),
                 "limit_pct": float(limits.max_risk_per_trade_pct)},
            )

        if notional > Decimal(str(limits.max_position_value)):
            return RiskDecision.deny(
                "max_position_value",
                f"order notional {notional} exceeds max position value "
                f"{limits.max_position_value}",
                {"notional": float(notional), "limit": float(limits.max_position_value)},
            )

        open_rows = self._open_positions(session, user_id)
        aggregate = notional + self._open_notional(session, user_id, open_rows)
        if aggregate > Decimal(str(limits.max_aggregate_exposure)):
            return RiskDecision.deny(
                "max_aggregate_exposure",
                f"aggregate exposure {aggregate} (existing open + this order) "
                f"exceeds {limits.max_aggregate_exposure}",
                {"aggregate": float(aggregate),
                 "limit": float(limits.max_aggregate_exposure)},
            )

        if len(open_rows) >= int(limits.max_open_positions):
            return RiskDecision.deny(
                "max_open_positions",
                f"{len(open_rows)} open positions already at the maximum "
                f"{limits.max_open_positions}",
                {"open_positions": len(open_rows),
                 "limit": int(limits.max_open_positions)},
            )

        # Daily realized loss (closed positions today) against starting balance.
        daily_loss = self._realized_loss_today(session, user_id, now)
        daily_limit = starting * Decimal(str(limits.max_daily_loss_pct)) / 100
        if daily_loss >= daily_limit:
            return RiskDecision.deny(
                "max_daily_loss_pct",
                f"realized loss today {daily_loss} reached the "
                f"{limits.max_daily_loss_pct}% limit ({daily_limit})",
                {"daily_loss": float(daily_loss), "limit": float(daily_limit)},
            )

        # Equity drawdown against the account's starting balance.
        if starting > 0:
            drawdown_pct = (starting - equity) / starting * 100
            if drawdown_pct >= Decimal(str(limits.max_equity_drawdown_pct)):
                return RiskDecision.deny(
                    "max_equity_drawdown_pct",
                    f"account drawdown {drawdown_pct:.4f}% reached the "
                    f"{limits.max_equity_drawdown_pct}% limit",
                    {"drawdown_pct": float(drawdown_pct),
                     "limit_pct": float(limits.max_equity_drawdown_pct)},
                )

        # Trade frequency: minimum interval between submitted orders.
        last_order = session.scalar(
            select(Order)
            .where(
                Order.user_id == user_id,
                Order.submitted_at.is_not(None),
            )
            .order_by(Order.submitted_at.desc())
            .limit(1)
        )
        if last_order is not None and last_order.submitted_at is not None:
            elapsed = (now - last_order.submitted_at).total_seconds()
            interval = int(limits.min_trade_interval_seconds)
            if interval > 0 and elapsed < interval:
                return RiskDecision.deny(
                    "min_trade_interval_seconds",
                    f"last order submitted {elapsed:.0f}s ago; minimum interval "
                    f"is {interval}s",
                    {"elapsed_seconds": round(elapsed, 1), "limit_seconds": interval},
                )

        return RiskDecision.allow()

    # ------------------------------------------------------------------ #
    # Internals
    # ------------------------------------------------------------------ #

    def _open_positions(self, session: Session, user_id: str) -> list[Position]:
        return list(
            session.scalars(
                select(Position).where(
                    Position.user_id == user_id, Position.status == "open"
                )
            )
        )

    def _open_notional(
        self,
        session: Session,
        user_id: str,
        open_rows: list[Position],
    ) -> Decimal:
        """Notional of open positions, valuing each at its average fill price
        or, lacking that, the last persisted observation for THAT instrument."""
        total = Decimal(0)
        for row in open_rows:
            price = row.avg_price
            if price is None:
                latest = latest_reference_price(session, row.instrument)
                if latest is None:
                    # Unknowable positions are not counted as zero risk: the
                    # aggregate check fails closed if the NEW order alone
                    # already breaches the limit.
                    continue
                price = latest[0]
            total += Decimal(str(row.quantity)) * Decimal(str(price))
        return total

    def _realized_loss_today(self, session: Session, user_id: str, now: datetime) -> Decimal:
        rows = session.scalars(
            select(Position).where(
                Position.user_id == user_id,
                Position.closed_at.is_not(None),
                Position.closed_at >= now.replace(hour=0, minute=0, second=0, microsecond=0),
            )
        )
        loss = Decimal(0)
        for row in rows:
            realized = row.realized_pnl
            if realized is None:
                continue
            value = Decimal(str(realized))
            if value < 0:
                loss += -value
        return loss


def _new_risk_id() -> str:
    from ..common import new_id

    return new_id("rsk")
