"""Persistence of normalized market observations.

Observations are stored in Lin's ``market_observations`` table through the
caller's session (joining the request transaction, like every platform
write). Inserts are idempotent per (provider, instrument, timeframe,
observed_at) so re-fetches, replays and retries never duplicate rows.
Retention is bounded: after inserts the caller prunes each
(provider, instrument, timeframe) group to the configured number of newest
rows, so storage cannot grow without bound.

Portable kind mapping: quotes are stored with the empty timeframe, candles
with their real timeframe — ``kind`` filtering therefore needs no
engine-specific JSON functions.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db.models import MarketObservation
from .contracts import CandleSeries, Quote

_QUOTE_TIMEFRAME = ""


def persist_quote(session: Session, quote: Quote) -> bool:
    """Insert a quote observation. Returns False when the exact observation
    (same provider/instrument/timestamp) already exists — idempotent skip."""
    existing = session.scalar(
        select(MarketObservation).where(
            MarketObservation.provider == quote.provider,
            MarketObservation.instrument == quote.instrument,
            MarketObservation.timeframe == _QUOTE_TIMEFRAME,
            MarketObservation.observed_at == quote.timestamp,
        )
    )
    if existing is not None:
        return False
    session.add(
        MarketObservation(
            provider=quote.provider,
            instrument=quote.instrument,
            timeframe=_QUOTE_TIMEFRAME,
            observed_at=quote.timestamp,
            payload={
                "kind": "quote",
                "bid": quote.bid,
                "ask": quote.ask,
                "mid": quote.mid,
                "quality": str(quote.quality),
                "received_at": quote.received_at.isoformat(),
            },
        )
    )
    session.flush()
    return True


def persist_candles(session: Session, series: CandleSeries) -> tuple[int, int]:
    """Insert candle observations. Returns (inserted, skipped) — candles that
    already exist for the same open timestamp are skipped idempotently."""
    if not series.candles:
        return (0, 0)
    existing = set(
        session.scalars(
            select(MarketObservation.observed_at).where(
                MarketObservation.provider == series.provider,
                MarketObservation.instrument == series.instrument,
                MarketObservation.timeframe == series.timeframe.value,
                MarketObservation.observed_at.in_(
                    candle.opened_at for candle in series.candles
                ),
            )
        )
    )
    inserted = 0
    for candle in series.candles:
        if candle.opened_at in existing:
            continue
        session.add(
            MarketObservation(
                provider=series.provider,
                instrument=series.instrument,
                timeframe=series.timeframe.value,
                observed_at=candle.opened_at,
                payload={
                    "kind": "candle",
                    "open": candle.open,
                    "high": candle.high,
                    "low": candle.low,
                    "close": candle.close,
                    "volume": candle.volume,
                    "complete": candle.complete,
                    "quality": str(series.quality),
                },
            )
        )
        inserted += 1
    if inserted:
        session.flush()
    return (inserted, len(series.candles) - inserted)


def prune_retention(session: Session, keep_per_key: int) -> int:
    """Delete the oldest rows beyond ``keep_per_key`` newest per
    (provider, instrument, timeframe). Returns the number deleted."""
    if keep_per_key <= 0:
        return 0
    keys = session.execute(
        select(
            MarketObservation.provider,
            MarketObservation.instrument,
            MarketObservation.timeframe,
        ).distinct()
    ).all()
    deleted = 0
    for provider, instrument, timeframe in keys:
        stale_ids = session.scalars(
            select(MarketObservation.id)
            .where(
                MarketObservation.provider == provider,
                MarketObservation.instrument == instrument,
                MarketObservation.timeframe == timeframe,
            )
            .order_by(MarketObservation.observed_at.desc())
            .offset(keep_per_key)
        )
        for row_id in stale_ids:
            row = session.get(MarketObservation, row_id)
            if row is not None:
                session.delete(row)
                deleted += 1
    if deleted:
        session.flush()
    return deleted


def list_observations(
    session: Session,
    *,
    provider: str | None = None,
    instrument: str | None = None,
    timeframe: str | None = None,
    kind: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[MarketObservation]:
    """Newest-first query over persisted observations.

    ``kind`` uses the portable timeframe mapping ("" = quote, else candle)
    so no engine-specific JSON functions are needed.
    """
    stmt = (
        select(MarketObservation)
        .order_by(MarketObservation.observed_at.desc())
        .limit(max(1, limit))
        .offset(max(0, offset))
    )
    if provider:
        stmt = stmt.where(MarketObservation.provider == provider)
    if instrument:
        stmt = stmt.where(MarketObservation.instrument == instrument)
    if timeframe is not None:
        stmt = stmt.where(MarketObservation.timeframe == timeframe)
    if kind == "quote":
        stmt = stmt.where(MarketObservation.timeframe == _QUOTE_TIMEFRAME)
    elif kind == "candle":
        stmt = stmt.where(MarketObservation.timeframe != _QUOTE_TIMEFRAME)
    return list(session.scalars(stmt))


def observation_payload(row: MarketObservation) -> dict[str, object]:
    """Public JSON view of one observation row (no internal columns)."""
    payload = dict(row.payload or {})
    return {
        "provider": row.provider,
        "instrument": row.instrument,
        "timeframe": row.timeframe or None,
        "observed_at": row.observed_at.isoformat(),
        "created_at": row.created_at.isoformat(),
        **payload,
    }
