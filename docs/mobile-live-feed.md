# Mobile live-feed readiness (Eurelia, Mission 04)

What the platform already provides for web/Android live market data, what
consuming it looks like, and — honestly — what is NOT provided yet. This
document is the readiness statement: server-side pieces are complete and
tested; the client work is scoped, not built.

## The stable subscription API (server-side: COMPLETE)

`GET /api/v1/market/stream?instrument=BTCUSDT&timeframe=1m`

- Bearer auth with `market:read` (no query-string token auth — URLs leak
  into logs; browsers must use `fetch()`-based streaming, which sets
  headers fine; `EventSource` cannot).
- Server-Sent Events: `text/event-stream` responses with
  `X-Transport: websocket-upstream` — the server itself consumes the
  genuine Binance WebSocket stream (see
  `docs/market-data-providers.md#streaming-layer)`.
- One connection per instrument(+timeframe); reference-counted: your
  disconnect never kills another client's feed; the upstream stream tears
  down when the LAST holder leaves.
- Per-user concurrent-stream cap (5) — HTTP 429 beyond it.
- Heartbeat comment every 15 s (`: heartbeat ... connected=true/false`) —
  liveness proof and proxy keep-alive; `connected=false` means the
  upstream socket is reconnecting: render honestly (stale indicator),
  never fabricate prices.
- Events carry `transport: "websocket"`; developing candles are labelled
  `complete: false` — only closed candles are persisted as final bars.

### Event shapes — SSE schema v2 (Mission 05)

Every event carries `schema_version: 2` and the enriching metadata:
provider, source quality, bid/ask, the complete-candle flag, sequence/gap
metadata and (for quotes) a stale flag. The v1 fields are unchanged —
the schema is additive and backward compatible.

```
data: {"type": "subscribed", "stream": {"instrument": "BTCUSDT", ...},
       "transport": "websocket", "schema_version": 2, "provider": "binance"}

data: {"type": "quote", "instrument": "BTCUSDT", "bid": 100.1, "ask": 100.2,
       "timestamp": "2026-12-31T12:00:00", "transport": "websocket",
       "schema_version": 2, "provider": "binance", "quality": "live",
       "update_id": 741, "gap": false, "stale": false, "age_seconds": 0.4}

data: {"type": "candle", "instrument": "BTCUSDT", "timeframe": "1m",
       "opened_at": "...", "open": 100.0, "high": 101.0, "low": 99.0,
       "close": 100.5, "volume": 12.5, "complete": false,
       "transport": "websocket", "schema_version": 2, "provider": "binance",
       "quality": "live", "gap": false}
```

- `quality` on a candle: `live` while developing, `historical` once
  complete — `complete` stays the explicit authority.
- `gap` marks events following a detected sequence gap (skipped update
  ids / skipped candle intervals); `update_id` is Binance's `u`.
- `stale`/`age_seconds` let consumers judge per-event fitness.
- The heartbeat comment carries upstream state:
  `: heartbeat <stream> connected=<bool> provider=binance last_message_at=<iso>`.

**Authentication revocation mid-stream**: the endpoint re-validates the
bearer credential at heartbeat cadence; a revoked/expired key closes the
stream (the listener and its subscription are cleaned up). Consumers
should treat an unexplained close as "re-authenticate, then reconnect".

**Slow consumers**: each listener has a bounded queue; overflow drops the
OLDEST events and is counted (`listener_drops` in `market.stream.status`)
— a slow client never blocks others and never grows server memory.

## Consuming it

**Web (works today against the API):**

```js
const resp = await fetch("/api/v1/market/stream?instrument=BTCUSDT", {
  headers: { Authorization: `Bearer ${token}` },
});
const reader = resp.body.getReader();
const decoder = new TextDecoder();
let buffer = "";
for (;;) {
  const { done, value } = await reader.read();
  if (done) break;                       // reconnect with backoff
  buffer += decoder.decode(value, { stream: true });
  for (const line of buffer.split("\n\n")) {
    if (line.startsWith("data: ")) onEvent(JSON.parse(line.slice(6)));
  }
  buffer = buffer.endsWith("\n\n") ? "" : buffer.slice(buffer.lastIndexOf("\n\n") + 2);
}
```

**Android:** any HTTP client that streams the response body works (OkHttp
`response.body.source()`/`EventSource` equivalent); the auth header is the
only requirement. Reconnect with capped backoff (the server-side stream
already reconnects its upstream Binance socket and REST-backfills candle
gaps; the client only re-establishes its own SSE connection).

**Client reconnect policy (recommended):** reconnect immediately, capped
exponential backoff up to ~30 s; treat 15 s without any line (data or
heartbeat comment) as a dead connection; treat `connected=false`
heartbeats as "data paused, connection alive" — show the disconnect
state, keep the last labelled prices greyed, never extrapolate.

## What is ready vs. not (the honest list)

| Concern | State |
|---|---|
| Stable subscription API | **ready** — SSE endpoint, per above |
| Genuine upstream streaming | **ready** — Binance WS with reconnect/backoff, resubscription, stale timeout, gap detection + REST backfill, counted backpressure (`market.stream.status`) |
| Heartbeats / liveness | **ready** — 15 s SSE comments; upstream any-frame liveness incl. pings |
| Per-user rate control | **ready** — 5 concurrent streams/user (429) |
| Auth on mobile | **ready** — bearer header; API keys are user-scoped |
| Candle completeness labelling | **ready** — `complete: false` until the interval closes |
| Multi-instrument watchlists | **one connection per instrument** — N streams, subject to the cap; a multiplexed endpoint is future work if needed |
| Push notifications | **not provided** — no FCM/APNs surface exists; mobile must poll or stream while foregrounded |
| Offline behaviour | **not provided** — no local cache/shipping SDK; clients persist what they received |
| A shipped mobile app | **does not exist in this repo** — the frontend is web only (`frontend/`) |
| Binary/protobuf framing | **not provided** — SSE JSON only (adequate for quote/candle rates at the capped per-user stream counts) |

**Conclusion:** the server contract for a mobile live feed is complete
and independently verifiable (19 streaming tests, SSE tests included). The
remaining work is client-side: the app, its persistence and its reconnect
policy — which is exactly why the endpoint's event shapes, heartbeat
semantics and honest degraded states are documented here as the
interface.
