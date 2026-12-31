# Market Data Provider Capability Matrix (Eurelia, Mission 04)

Every provider driver in `src/moneypulator/market_data/` declares its
capabilities as class-level facts (see `MarketDataProvider`); this document
mirrors them plus the real/delayed/simulated classification. Nothing here is
aspirational — unverified capabilities are not claimed. All providers are
**market-data only**; none is an execution broker (execution is the internal
SIMULATED paper venue; the external broker registry ships empty).

## Capability matrix

| | `binance` | `frankfurter` |
|---|---|---|
| Asset classes | crypto (spot) | forex (majors/minors/crosses), metals (XAU/XAG/XPT/XPD), 219 currencies |
| Instruments | `BTCUSDT`, `ETHUSDT`… (BASEQUOTE) | `EURUSD`, `USDJPY`, `GBPJPY`, `XAUUSD`… (BASEQUOTE) |
| Timeframes | 1m/5m/15m/30m/1h/4h/1d/1w | **1d only** (daily reference rates) |
| Historical depth | klines, ≤1000 per request (paginated) | daily rates back to 1948 (USD; most currencies 1990s+) |
| Transport | REST polling (`api.binance.com/api/v3`), WebSocket streams optional (`stream.binance.com`) | REST polling (`api.frankfurter.dev/v2`) |
| Streaming | WebSocket bookTicker/kline streams — supported (public, no key) | **none** — daily publication, nothing to stream |
| Auth | none (public market data) | none (public API, no key required) |
| Rate limits | REQUEST_WEIGHT 6000/min, RAW_REQUESTS 300000/5min (from `/api/v3/exchangeInfo`) | no quotas; abuse-rate-limited, no monthly/daily caps (official FAQ) |
| Sessions | 24/7 | business days; rates published once or a few times a day |
| Timestamps | epoch ms, provider server time; converted to naive UTC | publication date only; stored as date 00:00 UTC (conservative) |
| Quality | quotes `live`; candles `historical`; developing candle marked `complete=false` | `delayed` — published middle/reference rates |
| Bid/ask | real two-sided book | **no book**: bid == ask == rate, `reference_rate: true`, `spread: 0` |
| Volume | per-candle base volume | not published: candle volume `0` |
| Official docs | https://developers.binance.com/docs/binance-spot-api-docs | https://frankfurter.dev/ |
| Verified | live 2026-12-31 (quotes, klines, WS handshake) | live 2026-12-31 (`/v2/rates` latest + timeseries) |

## Real / delayed / simulated — the classification that never blurs

| Layer | Class | Marker |
|---|---|---|
| Binance quotes/candles | **real** | provider=`binance`, quality=`live`/`historical` |
| Frankfurter rates | **real but delayed/reference** | provider=`frankfurter`, quality=`delayed`, `reference_rate: true` |
| Paper venue fills | **SIMULATED** | `execution_source=paper_simulated`, `paper_simulated_fill` |
| External brokers | **unavailable** | registry empty; no official public/demo REST API (HFM/FxPro research in the integration guide) |

## What this means for use

- **Intraday market orders on FX reference data are refused by design.**
  The risk guardian's market-order freshness gate (60 s by default) treats
  a daily reference rate as stale; FX paper practice on `frankfurter` runs
  at 1d cadence (timeframe-scaled windows) — documented, not accidental.
- **Streaming claims only exist for Binance WS.** REST polling is labelled
  "polling (not a stream)" everywhere it is surfaced.
- **No invented bid/ask, volume or intraday candles.** Frankfurter
  observations declare exactly what a daily reference-rate series is.

## Configuration

| Provider | `MONEYPULATOR_MARKET_DATA_PROVIDER` | Key needed |
|---|---|---|
| Binance | `binance` | no (public data) |
| Frankfurter | `frankfurter` | no |

`MONEYPULATOR_MARKET_DATA_BASE_URL` overrides the REST base for either
(tests, mirrors). Any other provider name ⇒ honest `unavailable`.

## Streaming layer (Binance WebSocket — the only stream)

The genuine streaming transport: a combined-stream socket
(`wss://stream.binance.com:9443/stream?streams=…`, public, no key)
consumed by `BinanceStreamManager` with a stdlib RFC 6455 client. It
starts lazily on the first subscription and idles to a stop when the last
holder of the last stream leaves. Reliability contract (each item tested
against a local stub server in `tests/test_market_streaming.py`):

- **reconnect with capped exponential backoff** (0.5 s → 30 s) and
  automatic **resubscription** (streams are re-requested in the
  handshake URL, so nothing is silently lost);
- **heartbeat**: server pings are answered; every received frame —
  pings included — refreshes the liveness clock, so a quiet-but-alive
  socket is not force-reconnected. True silence past
  `MONEYPULATOR_MARKET_STREAM_STALE_SECONDS` (default 90 s) is a
  force-reconnect; never fabricated data;
- **sequence-gap detection**: bookTicker `u` update ids (duplicates and
  late updates dropped, skipped ids counted) and kline interval
  continuity; kline gaps trigger an honest **REST backfill** persisted
  with provenance `rest_backfill_after_gap`;
- **backpressure**: bounded queues between the reader and both the
  persister and every listener; overflow drops the OLDEST events and
  counts them (`dropped_events` in `market.stream.status`), never hidden;
- **developing candles** fan out labelled `complete=false` but only
  closed candles persist.

Observations persist with `transport: websocket` provenance
(idempotently, like the REST tools). Streaming configuration:
`MONEYPULATOR_MARKET_STREAM_BASE_URL` (override for tests/mirrors),
`MONEYPULATOR_MARKET_STREAM_QUEUE_BOUND` (queue bound, default 2000).

### Consuming the stream

- **Tools** (`market:read`): `market.stream.subscribe` (instrument, optional
  timeframe), `market.stream.unsubscribe` (reference-counted: each
  subscribe holds one reference; the stream tears down at the last
  holder), `market.stream.status` (honest counters: messages, gaps,
  backfills, drops, last error). For non-Binance providers the subscribe
  tools report `unavailable` and refuse to start anything.
- **SSE endpoint** (the stable subscription API for web/Android):
  `GET /api/v1/market/stream?instrument=BTCUSDT&timeframe=1m` — bearer
  auth (`market:read`), per-user concurrent-stream cap (429 beyond 5),
  heartbeat comments every 15 s, `data:` JSON events carrying
  `transport: "websocket"` and candles labelled `complete: false` while
  developing. Browser `EventSource` cannot set headers, so clients
  should use `fetch()`-based streaming (headers work there); query-string
  token auth is deliberately not offered (URLs leak into logs).
