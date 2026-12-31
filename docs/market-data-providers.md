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
