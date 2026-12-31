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

from datetime import datetime, timedelta
from typing import NamedTuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db.models import MarketObservation
from .contracts import CandleSeries, Quote

_QUOTE_TIMEFRAME = ""


class ReferencePrice(NamedTuple):
    """Latest usable price for an instrument (see latest_reference_price).

    Tuple-compatible with the historical (price, effective_at, kind) return;
    ``provider`` names which provider actually produced it so execution
    surfaces can enforce provider executability."""

    price: float
    effective_at: datetime
    kind: str
    provider: str


def persist_quote(session: Session, quote: Quote, *, transport: str = "rest") -> bool:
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
                "spread": round(quote.ask - quote.bid, 10),
                "reference_rate": quote.reference_rate,
                "quality": str(quote.quality),
                "transport": transport,
                "received_at": quote.received_at.isoformat(),
            },
        )
    )
    session.flush()
    return True


def persist_candles(
    session: Session, series: CandleSeries, *, transport: str = "rest"
) -> tuple[int, int]:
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
                    "transport": transport,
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


def latest_reference_price(
    session: Session, instrument: str
) -> ReferencePrice | None:
    """Newest usable price for an instrument: the latest quote (mid) or,
    lacking quotes, the latest CLOSED candle close.

    Returns ReferencePrice(price, effective_at, kind, provider) — tuple
    indexable as (price, effective_at, kind) for historical callers.
    ``effective_at`` is the time the price was actually true: the
    observation time for a quote, or the CLOSE time (open + timeframe) for
    a completed candle — freshness must never be measured from a
    completed candle's open time. Staleness is checked by the caller;
    stale data must be refused, not guessed from.
    """
    quote_row = session.scalar(
        select(MarketObservation)
        .where(
            MarketObservation.instrument == instrument,
            MarketObservation.timeframe == _QUOTE_TIMEFRAME,
        )
        .order_by(MarketObservation.observed_at.desc())
        .limit(1)
    )
    if quote_row is not None and quote_row.payload:
        mid = quote_row.payload.get("mid")
        if mid is not None:
            return ReferencePrice(
                float(mid), quote_row.observed_at, "quote", quote_row.provider
            )
    # Latest CLOSED candle: skip developing candles (the newest row can be
    # the still-forming one; the closed candle before it is the reference).
    candle_rows = list(
        session.scalars(
            select(MarketObservation)
            .where(
                MarketObservation.instrument == instrument,
                MarketObservation.timeframe != _QUOTE_TIMEFRAME,
            )
            .order_by(MarketObservation.observed_at.desc())
            .limit(5)
        )
    )
    for candle_row in candle_rows:
        if not candle_row.payload:
            continue
        if candle_row.payload.get("complete") is False:
            continue
        close = candle_row.payload.get("close")
        if close is None:
            continue
        close_time = _candle_close_time(candle_row)
        if close_time is None:
            continue
        return ReferencePrice(
            float(close), close_time, "candle", candle_row.provider
        )
    return None


def _candle_close_time(row: MarketObservation) -> datetime | None:
    """A candle's close moment = open + one timeframe (naive UTC)."""
    try:
        from .contracts import Timeframe

        timeframe = Timeframe(row.timeframe)
    except ValueError:
        return None
    return row.observed_at + timedelta(seconds=timeframe.seconds)
