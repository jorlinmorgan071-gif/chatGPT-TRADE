# Market & Stream Contracts — Eurelia, versioned (Mission 06)

**Owner:** Eurelia (`agent/eurelia-market`). This is the published,
versioned contract for the market-data and stream surfaces, derived
entirely from source (never from report prose). Cross-checked read-only
against peer consumption: MORGÆN's SSE client
(`agent/morgaen-experience@f0840c3`, `frontend/src/api/marketStream.ts`)
consumes exactly the shapes in §3; Lin's `docs/integration-contracts.md`
§7-§8 (verified at my `a467e28`) covers the REST tools and the stream
endpoint, and their OpenAPI artifact does not include the SSE route
(SSE is not an OpenAPI-encodable response schema — this document is its
machine-checkable companion).

- **Contract version: market-v1.2 / stream-sse-v2** (both additive over
  the Mission 04 baseline; nothing removed, nothing renamed).
- Verified from source at `agent/eurelia-market@fb429508` baseline of
  this mission.

## 1. REST market tools (market-v1)

Tools (all `market:read`; honest statuses `unconfigured`/`unavailable`
with exact reasons — never fake data):

| Tool | Input | Output fields (JSON) |
|---|---|---|
| `market.quote` | `{instrument}` | instrument, bid, ask, mid, spread, timestamp (naive-UTC ISO), provider, quality, reference_rate, received_at |
| `market.candles` | `{instrument, timeframe, limit}` | instrument, timeframe, provider, quality, candles[{opened_at, open, high, low, close, volume, complete}] |
| `market.health` | `{}` | see §5 (provider + capability + stream + credential_state) |
| `market.observations` | `{instrument?, timeframe?, kind?, limit, offset}` | persisted observation rows with transport provenance |

**Data-quality values (closed set):** `live`, `delayed`,
`historical`, `replay`, `simulated`, `unavailable`. Every observation
carries exactly one; states are never silently mixed.

**Error semantics:** 422 invalid input (bad instrument/limit; provider
4xx mapped to typed 422 only for caller-fault cases), 503
`provider_failure` (transport/5xx/malformed provider data — the
original error travels in `details`), 503 `tool_unconfigured`
(status + hint with the exact missing credential/prerequisite), 429
`rate_limited` (provider Retry-After honored).

## 2. Provider capability matrix (source: `MarketDataProvider` ClassVars)

Per-provider fields surfaced by `market.health` → `capability`:
`name`, `asset_classes`, `quote_type` (`two_sided_book` |
`single_rate_reference`), `executable_pricing` (bool), `intraday`
(bool), `timeframes`, `streaming` (adapter-level),
`transport` (rest polling | websocket), `stream_layer`,
`auth`, `rate_limits`, `sessions`, `historical_depth`,
`symbol_convention`, `official_docs`, `intended_use`.

Current providers: `binance` (crypto, two-sided, executable, intraday,
WS stream layer), `frankfurter` (FX daily reference rates,
single-rate-reference, NOT executable, NOT intraday), `oanda`
(FX practice two-sided book, executable, intraday, REST-polling-only
adapter). Full matrix: `docs/market-data-providers.md`.

## 3. SSE stream contract (stream-sse-v2)

`GET /api/v1/market/stream?instrument=BTCUSDT&timeframe=1m`
(bearer auth, `market:read`; header-only auth — query-token auth is
deliberately not offered). `text/event-stream`,
`X-Transport: websocket-upstream`. Per-user concurrent-stream cap: 5
(429 beyond). SSE clients (MORGÆN's `marketStream.ts` verified against
this) parse:

**Initial event:**
`{"type": "subscribed", "stream": {instrument, timeframe, stream, messages, holders, transport}, "transport": "websocket", "schema_version": 2, "provider": "binance"}`

**Quote event:**
`{"type": "quote", instrument, bid, ask, timestamp, transport, schema_version: 2, provider: "binance", quality: "live", update_id, gap: bool, stale: bool, age_seconds}`

**Candle event:**
`{"type": "candle", instrument, timeframe, opened_at, open, high, low, close, volume, complete, transport, schema_version: 2, provider, quality: live|historical (complete ⇒ historical), gap}`

**Heartbeat comment (every 15 s):**
`: heartbeat {stream} connected={true|false} provider=binance last_message_at={iso}`

v1 fields are unchanged (schema v2 is additive). Semantics guarantees:
`complete=false` is the developing candle and never persists as a
completed bar; `gap=true` marks events following a detected sequence
gap; `connected=false` heartbeats mean the upstream socket is
reconnecting — render honestly, never fabricate prices. **Revocation:**
the bearer credential is re-validated at heartbeat cadence; a revoked
key closes the stream (client should re-authenticate then reconnect).
Duplicate events: per-stream update ids are deduplicated server-side
(late/duplicate `u` dropped before fan-out).

### 3.1 Subscription model — the supported event types per stream
**(conclusive answer to MORGÆN R7, Mission 07)**

The upstream subscription is EXACTLY ONE Binance stream per
subscription, chosen by the `timeframe` parameter:

- **`timeframe` omitted ⇒ `bookTicker` stream ⇒ QUOTE events only.**
  No candle events are produced on this stream (bookTicker carries no
  OHLCV data).
- **`timeframe` given ⇒ `kline_{tf}` stream ⇒ CANDLE events only.**
  No quote events are produced on this stream: the socket is not
  subscribed to bookTicker, so no top-of-book data exists to fan out.
  Protocol-level deterministic evidence: subscribing with
  `timeframe=1m` produces a handshake of exactly
  `/stream?streams=btcusdt@kline_1m` (no bookTicker in the URL), and a
  bookTicker frame pushed onto the socket is NOT routed to listeners
  while a kline frame IS — locked by the test
  `TestSubscriptionModel.test_quote_events_do_not_fan_out_on_timeframe_streams`
  in `tests/test_market_streaming.py`.

A client wanting both quote ticks AND candle updates for one
instrument must open TWO SSE connections (one with `timeframe`, one
without), subject to the per-user cap of 5 concurrent streams. Quote
and candle events are never combined under ambiguous semantics: every
event carries an explicit `type` discriminator. (The UI must not imply
quote streaming on a timeframe-subscribed stream — MORGÆN's panel
already renders quotes only when present and claims nothing else,
which is exactly right.)

**Client-facing examples (the three supported watch shapes):**

*Quote-only watch* — top-of-book ticks, no candles:

```
GET /api/v1/market/stream?instrument=BTCUSDT
Authorization: Bearer <token>
→ data: {"type":"subscribed","stream":{"instrument":"BTCUSDT",...},"schema_version":2,"provider":"binance"}
→ data: {"type":"quote","instrument":"BTCUSDT","bid":100.1,"ask":100.2,
        "timestamp":"...","transport":"websocket","schema_version":2,
        "provider":"binance","quality":"live","update_id":741,
        "gap":false,"stale":false,"age_seconds":0.4}
```

*Candle-only watch* — OHLCV updates for one timeframe (developing candle
labelled `complete:false`, closed candles `historical`):

```
GET /api/v1/market/stream?instrument=BTCUSDT&timeframe=1m
→ data: {"type":"candle","instrument":"BTCUSDT","timeframe":"1m",
        "opened_at":"...","open":100.0,"high":101.0,"low":99.0,
        "close":100.5,"volume":12.5,"complete":false,
        "transport":"websocket","schema_version":2,"provider":"binance",
        "quality":"live","gap":false}
```

*Combined watch* — BOTH quote ticks and candles: **two connections**
(2 of the 5 concurrent streams per user):

```
GET /api/v1/market/stream?instrument=BTCUSDT                     (quotes)
GET /api/v1/market/stream?instrument=BTCUSDT&timeframe=1m        (candles)
```

Each connection independently disconnects/reconnects and releases its
upstream reference when it closes; the two connections NEVER share a
subscription (separate streams, separate reference counts).

### 3.2 Event field definitions (unambiguous, closed)

Every event defines: `type` (`quote` | `candle` | `subscribed`),
`instrument`, `provider` (always `"binance"` — the only stream source),
`timestamp`/`opened_at` (naive-UTC ISO), `transport`
(`"websocket"`), `schema_version` (2), `quality` (`live` while
developing/`historical` once complete for candles; `live` for quotes),
`gap` (sequence discontinuity preceding this event), and for quotes:
`update_id` (Binance's `u` sequence), `stale` + `age_seconds`
(server-computed staleness). Backfilled candles (REST gap recovery)
are persisted with `transport: "rest_backfill_after_gap"` provenance
and are HISTORICAL data — they are never presented as live stream
ticks (see §6).

Tools: `market.stream.subscribe` /
`market.stream.unsubscribe` (reference-counted) / `market.stream.status`
(counters: messages, gaps, backfills, reconnects, queue +
listener drops, last error). Streaming is claimed ONLY for Binance WS;
every other provider surface (incl. OANDA) is labelled REST polling.

## 4. Timezone, timestamps and freshness

All platform datetimes are naive UTC (ISO-8601 without offset).
Provider-native timestamps (Binance epoch ms; OANDA RFC3339 with up to
9 fractional digits; Frankfurter publication dates) are converted at
the adapter boundary and documented per adapter. Freshness is measured
from the QUOTE time or the completed candle's CLOSE time (never a
candle's open); the risk guardian's freshness gate (default 60 s for
market orders; timeframe-scaled for missions) refuses stale data.
Future-dated data is rejected (`MAX_FUTURE_SKEW_SECONDS = 5.0` at
validation; missions pause on provider clock drift with the precise
skew).

## 5. Health & observability contract (market.health)

`provider` (name), `status` (operational | degraded | unconfigured |
unavailable), `detail` (exact reason), `last_success_at`,
`last_attempt_at`, `last_error`, `consecutive_failures`,
`circuit_open_until`, `clock_drift_seconds`, `last_latency_seconds`
(Mission 06: request latency of the most recent successful call),
`capability` (§2), `credential_state`
(`{market_data: configured | not configured | not required (public endpoints), account_access: not implemented, order_execution: not implemented and forbidden}` —
presence truth only, never values), `failovers` / `failover_providers`
/ `failover_note`, and `stream` (when the stream layer runs: running,
connected, transport, connect_attempts, reconnects, last_connected_at,
last_message_at, last_error, messages, quotes/candles_persisted,
sequence_gaps, backfills, dropped_events, listeners, listener_drops,
subscriptions).

The provider self-test CLI
(`python -m moneypulator.market_data.selftest [--live]`) prints the
same truth (redacted) from the CLI.

## 6. Paper execution eligibility (fail-closed rules)

Only EXECUTABLE pricing may price paper fills: known non-executable
provider classes (frankfurter) or observations declaring
`reference_rate: true` are refused by BOTH the risk guardian
(`409 risk_limit_reached`, limit `provider_not_executable`) and the
paper venue (fill rejection with the exact reason). Stale, future-dated,
malformed, out-of-session (weekend UTC for FX/metals specs) and
incomplete-candle data are rejected where relevant. Paper fills are
always `paper_simulated_fill` (never broker fills) and carry the full
audit trail (observation provenance, reference price, decision time,
assumptions, snap markers).

## 7. Stream source clarity (provider feed vs recovered data)

Two kinds of data leave the stream layer, and they are never conflated:

- **Provider feed (live)**: events carrying `transport: "websocket"`
  and `quality: "live"` — genuine WebSocket frames off the open socket.
- **Recovered data (historical)**: candles REST-backfilled after a
  detected kline gap are persisted with
  `transport: "rest_backfill_after_gap"` and `quality: "historical"`
  — they are observation rows for analysis/execution reference, and are
  NEVER re-fanned out as stream events (the SSE stream only carries
  frames the socket actually received). No replay/stream events are
  produced from persisted observations anywhere in the platform.

`quality`, `gap`, `stale`, `age_seconds` and the quote `update_id`
sequence semantics are defined in §3.2 and preserved end-to-end.
