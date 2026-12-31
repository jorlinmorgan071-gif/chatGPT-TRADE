"""Server-Sent Events stream: the stable subscription API for web/Android.

``GET /api/v1/market/stream?instrument=BTCUSDT&timeframe=1m`` (bearer
auth, ``market:read``) streams genuine WebSocket market updates from the
in-process stream manager to the client as SSE ``data:`` events, with:

- reference-counted subscriptions (the manager subscribes on connect and
  releases the reference on disconnect; the stream only tears down when
  its last holder leaves, so one client leaving never kills the feed of
  the others);
- heartbeat comments every 15 s (keeps proxies alive, proves liveness);
- per-user concurrent-stream rate control (429 beyond the cap);
- honest transport metadata: events carry ``transport: websocket``; if
  the upstream socket is reconnecting, the heartbeat says so - never fake
  data while disconnected.

This endpoint CONSUMES the server feed; clients render their own charts.
Auth is via the Authorization header. The browser ``EventSource`` API
cannot set headers, so web/Android clients should use ``fetch()``-based
streaming (headers work there); query-string token auth is deliberately
NOT offered - URLs leak into logs.
"""

from __future__ import annotations

import asyncio
import json
import queue
import time
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse

from ...errors import RateLimitedError
from ...market_data.contracts import Timeframe
from ...security.permissions import Permission
from ..deps import require

router = APIRouter(prefix="/api/v1/market", tags=["market-stream"])

#: Concurrent SSE streams per user (rate control).
MAX_CONCURRENT_STREAMS_PER_USER = 5

#: Heartbeat comment interval (seconds).
HEARTBEAT_SECONDS = 15.0

_user_stream_counts: dict[str, int] = {}


@router.get(
    "/stream",
    summary="Server-Sent Events feed of genuine WebSocket market updates.",
    dependencies=[Depends(require(Permission.MARKET_READ))],
)
async def market_stream(
    request: Request,
    instrument: str = Query(min_length=1, max_length=32),
    timeframe: Annotated[Timeframe | None, Query()] = None,
) -> StreamingResponse:
    principal = request.state.principal
    user_id = principal.user_id or "anonymous"

    # Rate control: cap concurrent SSE streams per user.
    if _user_stream_counts.get(user_id, 0) >= MAX_CONCURRENT_STREAMS_PER_USER:
        raise RateLimitedError(retry_after_seconds=1.0)

    manager = request.app.state.market_stream
    listener_id, listener_queue = manager.add_listener()
    subscription = manager.subscribe(instrument.strip().upper(), timeframe)

    _user_stream_counts[user_id] = _user_stream_counts.get(user_id, 0) + 1

    def _reauthenticated() -> bool:
        """Re-resolve the caller mid-stream; a revoked credential must end
        the stream even though it started authenticated. Uses its own short
        session (the request transaction is busy streaming)."""
        auth_header = request.headers.get("authorization", "")
        token = auth_header[7:].strip() if auth_header.lower().startswith("bearer ") else ""
        if not token:
            return False
        from ...errors import UnauthenticatedError

        session_factory = request.app.state.session_factory
        try:
            with session_factory() as db:
                request.app.state.security.authenticate(db, token)
        except UnauthenticatedError:
            return False
        return True

    async def event_source() -> Any:
        try:
            # Initial event: subscription metadata (honest transport state).
            # SSE schema v2 (backward compatible: existing fields unchanged,
            # new keys additive; every event carries schema_version).
            initial = json.dumps({
                "type": "subscribed", "stream": subscription,
                "transport": "websocket", "schema_version": 2,
                "provider": "binance",
            })
            yield f"data: {initial}\n\n".encode()
            loop = asyncio.get_running_loop()
            last_reauth = time.monotonic()
            while True:
                if await request.is_disconnected():
                    break
                # Credential re-validation at heartbeat cadence (even while
                # events flow): a revoked key ends the stream promptly.
                if time.monotonic() - last_reauth >= HEARTBEAT_SECONDS:
                    if not await loop.run_in_executor(None, _reauthenticated):
                        break  # revoked/expired mid-stream
                    last_reauth = time.monotonic()
                try:
                    payload = await loop.run_in_executor(
                        None, listener_queue.get, True, HEARTBEAT_SECONDS
                    )
                except queue.Empty:
                    # Heartbeat comment: liveness + honest upstream state.
                    # `connected` is emitted lowercase true/false - the
                    # documented SSE contract (docs/market-stream-contracts.md
                    # §3) and exactly what the published frontend parser
                    # (morgaen marketStream.ts) matches; Python's bool repr
                    # (True/False) would break it.
                    connected = "true" if manager.health.connected else "false"
                    last_message = manager.health.last_message_at or ""
                    yield (
                        f": heartbeat {subscription.get('stream', '')} "
                        f"connected={connected} "
                        f"provider=binance last_message_at={last_message}\n\n"
                    ).encode()
                    continue
                yield f"data: {json.dumps(payload)}\n\n".encode()
        finally:
            manager.remove_listener(listener_id)
            remaining = manager.unsubscribe(instrument.strip().upper(), timeframe)
            _user_stream_counts[user_id] = max(
                0, _user_stream_counts.get(user_id, 0) - 1
            )
            if _user_stream_counts.get(user_id) == 0:
                _user_stream_counts.pop(user_id, None)
            del remaining  # unsubscribe outcome only matters to the manager

    return StreamingResponse(
        event_source(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "X-Transport": "websocket-upstream",
        },
    )
