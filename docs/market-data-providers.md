# Market Data Provider Capability Matrix (Eurelia, Mission 04)

Every provider driver in `src/moneypulator/market_data/` declares its
capabilities as class-level facts (see `MarketDataProvider`); this document
mirrors them plus the real/delayed/simulated classification. Nothing here is
aspirational — unverified capabilities are not claimed. All providers are
**market-data only**; none is an execution broker (execution is the internal
SIMULATED paper venue; the external broker registry ships empty).

## Capability matrix

| | `binance` | `frankfurter` | `oanda` |
|---|---|---|---|
| Asset classes | crypto (spot) | forex (219 currencies), metals | forex majors/crosses, metals (practice) |
| Instruments | `BTCUSDT`, `ETHUSDT`… (BASEQUOTE) | `EURUSD`, `USDJPY`, `GBPJPY`, `XAUUSD`… (BASEQUOTE) | `EURUSD`, `USDJPY`, `GBPUSD`, `EURGBP`, `XAUUSD` (internal BASEQUOTE; provider names are `EUR_USD` — explicit mapping) |
| Timeframes | 1m/5m/15m/30m/1h/4h/1d/1w | **1d only** (daily reference rates) | 1m/5m/15m/30m/1h/4h/1d/1w (granularity M1…W, midpoint candles) |
| Historical depth | klines, ≤1000 per request (paginated) | daily rates back to 1948 (USD; most currencies 1990s+) | candles by count (adapter bound: ≤5000/request); instrument metadata (pipLocation/displayPrecision) |
| Transport | REST polling (`api.binance.com/api/v3`), WebSocket streams optional (`stream.binance.com`) | REST polling (`api.frankfurter.dev/v2`) | REST polling of the **PRACTICE** environment only (`api-fxpractice.oanda.com`); the LIVE environment (`api-fxtrade.oanda.com`) is refused structurally |
| Streaming | WebSocket bookTicker/kline streams — supported (public, no key) | **none** — daily publication, nothing to stream | **none in this adapter** — OANDA documents a streaming pricing endpoint, but this adapter ships REST polling only (honest capability, no claim) |
| Auth | none (public market data) | none (public API, no key required) | practice personal access token (`Authorization: Bearer`); token is NEVER logged or echoed in errors |
| Rate limits | REQUEST_WEIGHT 6000/min, RAW_REQUESTS 300000/5min (from `/api/v3/exchangeInfo`) | no quotas; abuse-rate-limited, no monthly/daily caps (official FAQ) | pricing endpoint documented at 120 requests/second (REST-v20 pricing docs rate-limit section) |
| Sessions | 24/7 | business days; rates published once or a few times a day | 24/5 FX market (weekend gaps) |
| Timestamps | epoch ms, provider server time; converted to naive UTC | publication date only; stored as date 00:00 UTC (conservative) | RFC3339 with nanosecond precision; converted to naive UTC at the boundary |
| Quality | quotes `live`; candles `historical`; developing candle marked `complete=false` | `delayed` — published middle/reference rates | quotes `live` (two-sided practice book); candles `historical`; the provider's own `complete` flag is honoured |
| Bid/ask | real two-sided book | **no book**: bid == ask == rate, `reference_rate: true`, `spread: 0` | real two-sided book from the practice feed (`bids[0]/asks[0]` with liquidity); `reference_rate: false` |
| Volume | per-candle base volume | not published: candle volume `0` | per-candle "number of prices created" (midpoint volume) |
| Official docs | https://developers.binance.com/docs/binance-spot-api-docs | https://frankfurter.dev/ | https://developer.oanda.com/rest-live-v20/ (introduction, pricing, instrument, primitives — verified 2026-12-31) |
| Verified | live 2026-12-31 (quotes, klines, WS handshake) | live 2026-12-31 (`/v2/rates` latest + timeseries) | contract-verified 2026-12-31 against official response shapes; **not live-tested: no practice credentials exist in this environment** (exact prerequisite: a practice account + personal access token) |

## Real / delayed / simulated — the classification that never blurs

| Layer | Class | Marker |
|---|---|---|
| Binance quotes/candles | **real** | provider=`binance`, quality=`live`/`historical` |
| OANDA practice quotes/candles | **real (practice environment)** | provider=`oanda`, quality=`live`/`historical`; read-only, practice base enforced |
| Frankfurter rates | **real but delayed/reference** | provider=`frankfurter`, quality=`delayed`, `reference_rate: true` |
| Paper venue fills | **SIMULATED** | `execution_source=paper_simulated`, `paper_simulated_fill` |
| External brokers | **unavailable** | registry empty; per-broker prerequisites in `docs/broker-research.md` |

## Cross-provider semantics (Mission 05)

An asset-class label alone cannot judge fitness for a purpose, so every
provider also declares quote semantics, surfaced in `market.health`
(`capability`). Three PRICE CLASSES are distinguished across the
platform and never conflated:

- **executable bid/ask quotes** — a real two-sided book you could trade
  against (Binance spot book; OANDA practice pricing);
- **indicative prices** — a quote-like number that is NOT a tradable
  book (e.g. an intraday indicative mid). None of the current providers
  serves this class; if one ever does it must declare a distinct
  `quote_type` and `executable_pricing: false`, and it is excluded from
  paper execution exactly like reference rates;
- **reference rates** — a single published number (Frankfurter's daily
  ECB-blended middle rates): `single_rate_reference`, delayed quality,
  `reference_rate: true` on every observation, bid==ask==rate.

| | `binance` | `frankfurter` | `oanda` |
|---|---|---|---|
| `quote_type` | `two_sided_book` | `single_rate_reference` | `two_sided_book` |
| `executable_pricing` | true | **false** | true |
| `intraday` | true | false | true |

- **Frankfurter is structurally barred from paper execution** (it declares
  `executable_pricing: false`): the risk guardian denies any market order
  whose reference price comes from it (`409 risk_limit_reached`, limit
  `provider_not_executable`, exact reason), and the paper venue refuses to
  price fills on it — a published daily middle rate is a reference number,
  not executable pricing. Intraday FX paper practice belongs on `oanda`
  (practice). The status/health surface explains exactly this.
- **Executable observations are judged by their own truth**: a known
  non-executable provider class, or an observation declaring
  `reference_rate: true`, is refused; unknown provider names without the
  reference-rate marker are treated as ordinary two-sided observations.

## Semantic failover (Mission 05)

`MONEYPULATOR_MARKET_DATA_FAILOVER_PROVIDERS` (comma-separated provider
names) configures a failover chain tried when the primary provider FAILS
(transport/HTTP errors — never for caller-input errors). Candidates must
have drivers and must be keyless (per-provider failover credentials are
not configurable today — honest config error otherwise; the primary's key
is never routed to another provider). A candidate is only ever used when
**semantically compatible** with the request:

- same `quote_type` (a two-sided book is never substituted by a single
  published reference rate),
- same `intraday` semantics (intraday quotes are never substituted by
  daily reference data),
- the timeframe is genuinely supported by the candidate.

**Daily reference rates can therefore never silently stand in for
intraday quotes.** The substitution is always visible: the observation's
`provider` field names the server that actually served it, and
`market.health` reports the failover count, the candidate list and the
last failover note. Candidates use their own documented default base URL
(the primary's base-URL override does not silently redirect them).

## What this means for use

- **Intraday FX paper practice belongs on `oanda` (practice) — never on
  Frankfurter.** Frankfurter is a daily reference-rate source: it is
  structurally barred from paper execution (`provider_not_executable`).
- **OANDA quotes require the practice accountID**
  (`MONEYPULATOR_OANDA_ACCOUNT_ID`): the pricing endpoint is
  account-scoped; candles and instrument metadata work without it, and
  the quote surface states this prerequisite exactly.
- **Streaming claims only exist for Binance WS.** REST polling is labelled
  "polling (not a stream)" everywhere it is surfaced; OANDA's documented
  streaming endpoint is not implemented and not claimed.
- **No invented bid/ask, volume or intraday candles.** Frankfurter
  observations declare exactly what a daily reference-rate series is.

## Configuration

| Provider | `MONEYPULATOR_MARKET_DATA_PROVIDER` | Key needed |
|---|---|---|
| Binance | `binance` | no (public data) |
| Frankfurter | `frankfurter` | no |
| OANDA | `oanda` | yes — practice token + practice accountID |

`MONEYPULATOR_MARKET_DATA_BASE_URL` overrides the REST base for any
provider (tests, mirrors). Any other provider name ⇒ honest `unavailable`.

## OANDA practice — operator checklist (credential setup)

Setting up practice credentials SAFELY, outside source control (values
never enter the repo, prompts, logs or reports):

1. Create an OANDA **practice** account at oanda.com (the demo/fxTrade
   Practice environment — never the live account).
2. In the practice account portal, generate a **personal access token**
   ("Manage API Access"); you will also need the practice **accountID**
   (e.g. `101-004-…`).
3. Configure the platform through environment/secret storage — a `.env`
   file (untracked; verified by gitignore) or your secret manager:

   ```
   MONEYPULATOR_MARKET_DATA_PROVIDER=oanda
   MONEYPULATOR_MARKET_DATA_API_KEY=<practice token>
   MONEYPULATOR_OANDA_ACCOUNT_ID=<practice account id>
   ```

   The adapter REFUSES the live environment (`api-fxtrade.oanda.com`)
   structurally; TLS is required; the token travels only in the
   Authorization header and is redacted from every error and surface.
4. Preflight WITHOUT exposing values:
   `python -m moneypulator.market_data.selftest` — the OANDA preflight
   reports exactly which prerequisite is missing (or that all are
   present) and states that live verification still requires a
   successful real request.
5. Verify live (read-only): run the opt-in live suite
   (`MONEYPULATOR_LIVE_TESTS=1` + the three variables above +
   `python -m pytest tests/test_market_oanda_live.py -q`) or the
   self-test's `--live` mode. Only a SUCCESSFUL real practice request
   upgrades the provider's verification class — nothing else claims it.
6. Rotate/revoke in the same portal; a revoked token yields honest 401s
   from every authenticated call (redacted), and `market.health` shows
   the degraded state.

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
