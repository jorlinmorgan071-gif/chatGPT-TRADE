"""Market alerts from actual observations.

Rules evaluate ONLY against persisted market observations — never invented
prices, never LLM guesses. Triggering is deduplicated (per-rule cooldown),
user-scoped (rules and notifications belong to one user), and honest about
insufficient data. A trigger emits ALERT_TRIGGERED (validated event
catalogue) and fans out a user notification.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select

from ..common import new_id, utcnow
from ..db.models import AlertRuleRow

ALERT_KINDS = frozenset({"price_above", "price_below", "percent_change"})


def create_rule(
    session: Any,
    *,
    user_id: str,
    instrument: str,
    kind: str,
    threshold: float,
    window_minutes: int = 60,
    cooldown_seconds: int = 300,
) -> AlertRuleRow:
    if kind not in ALERT_KINDS:
        raise ValueError(f"kind must be one of {sorted(ALERT_KINDS)}")
    if kind == "percent_change" and window_minutes <= 0:
        raise ValueError("percent_change requires window_minutes > 0")
    row = AlertRuleRow(
        id=new_id("alr"),
        user_id=user_id,
        instrument=instrument[:32],
        kind=kind,
        threshold=threshold,
        window_minutes=window_minutes,
        cooldown_seconds=cooldown_seconds,
        status="active",
    )
    session.add(row)
    session.flush()
    return row


def list_rules(session: Any, user_id: str, *, include_muted: bool = True) -> list[AlertRuleRow]:
    stmt = select(AlertRuleRow).where(AlertRuleRow.user_id == user_id).order_by(
        AlertRuleRow.created_at.desc()
    )
    if not include_muted:
        stmt = stmt.where(AlertRuleRow.status == "active")
    return list(session.scalars(stmt))


def get_rule(session: Any, user_id: str, rule_id: str) -> AlertRuleRow | None:
    row = session.get(AlertRuleRow, rule_id)
    if row is None or row.user_id != user_id:
        return None
    return row


def rule_view(row: AlertRuleRow) -> dict[str, Any]:
    return {
        "id": row.id,
        "instrument": row.instrument,
        "kind": row.kind,
        "threshold": float(row.threshold),
        "window_minutes": int(row.window_minutes),
        "cooldown_seconds": int(row.cooldown_seconds),
        "status": row.status,
        "last_triggered_at": row.last_triggered_at.isoformat()
        if row.last_triggered_at else None,
        "last_value": float(row.last_value) if row.last_value is not None else None,
    }


def evaluate_rule(
    session: Any,
    rule: AlertRuleRow,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Deterministic evaluation of ONE rule against persisted observations.

    Returns a result dict (never triggers side effects here — the caller
    persists the outcome, sets last_* fields and emits events/notifications).
    """
    now = now or utcnow()
    latest = _latest_quote_observation(session, rule.instrument)
    if latest is None:
        return _result(rule, "no_data", triggered=False, note=(
            f"no persisted observations for {rule.instrument!r}"
        ))
    observed_at, mid = latest
    age = (now - observed_at).total_seconds()
    if rule.kind == "price_above":
        hit = mid > float(rule.threshold)
        value, basis = mid, "latest quote mid"
    elif rule.kind == "price_below":
        hit = mid < float(rule.threshold)
        value, basis = mid, "latest quote mid"
    else:  # percent_change over window
        past = _quote_at_or_before(
            session, rule.instrument, now - timedelta(minutes=rule.window_minutes)
        )
        if past is None:
            return _result(rule, "insufficient_history", triggered=False, note=(
                f"no observation old enough for the "
                f"{rule.window_minutes}m window"
            ))
        past_ts, past_mid = past
        if past_mid <= 0:
            return _result(rule, "insufficient_history", triggered=False, note=(
                "invalid historical price"
            ))
        change_pct = (mid - past_mid) / past_mid * 100
        value, basis = change_pct, (
            f"change over {rule.window_minutes}m "
            f"({observed_at.isoformat()} vs {past_ts.isoformat()})"
        )
        hit = abs(change_pct) >= float(rule.threshold)
    if not hit:
        return _result(rule, "below_threshold", triggered=False, value=value,
                       note=basis)
    # Deduplication via cooldown.
    if rule.last_triggered_at is not None:
        since = (now - rule.last_triggered_at).total_seconds()
        if since < int(rule.cooldown_seconds):
            return _result(rule, "cooldown", triggered=False, value=value, note=(
                f"last triggered {since:.0f}s ago "
                f"(cooldown {int(rule.cooldown_seconds)}s)"
            ))
    return _result(rule, "triggered", triggered=True, value=value, note=basis,
                   observed_at=observed_at.isoformat(), age_seconds=round(age, 1))


def _result(
    rule: AlertRuleRow,
    outcome: str,
    *,
    triggered: bool,
    value: float | None = None,
    note: str = "",
    observed_at: str | None = None,
    age_seconds: float | None = None,
) -> dict[str, Any]:
    return {
        "rule_id": rule.id,
        "instrument": rule.instrument,
        "kind": rule.kind,
        "threshold": float(rule.threshold),
        "outcome": outcome,
        "triggered": triggered,
        "value": value,
        "note": note,
        "observed_at": observed_at,
        "age_seconds": age_seconds,
    }


def _latest_quote_observation(session: Any, instrument: str):
    from ..db.models import MarketObservation

    row = session.scalar(
        select(MarketObservation)
        .where(
            MarketObservation.instrument == instrument,
            MarketObservation.timeframe == "",
        )
        .order_by(MarketObservation.observed_at.desc())
        .limit(1)
    )
    if row is None or not row.payload:
        return None
    mid = row.payload.get("mid")
    if mid is None:
        return None
    return row.observed_at, float(mid)


def _quote_at_or_before(session: Any, instrument: str, threshold: datetime):
    """Latest persisted quote at or before ``threshold`` (naive UTC).

    Pure naive-datetime comparison: never converts through epoch —
    ``naive.timestamp()`` silently applies the host's local timezone.
    """
    from ..db.models import MarketObservation

    row = session.scalar(
        select(MarketObservation)
        .where(
            MarketObservation.instrument == instrument,
            MarketObservation.timeframe == "",
            MarketObservation.observed_at <= threshold,
        )
        .order_by(MarketObservation.observed_at.desc())
        .limit(1)
    )
    if row is None or not row.payload:
        return None
    mid = row.payload.get("mid")
    if mid is None:
        return None
    return row.observed_at, float(mid)
