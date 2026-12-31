# Environment Variables

All settings are loaded from the `MONEYPULATOR_` prefix (environment or
`.env` file; `.env` is git-ignored). Validation happens at startup —
invalid configuration refuses to boot with a precise error.

| Variable | Default | Description |
|---|---|---|
| `MONEYPULATOR_ENVIRONMENT` | `development` | `development` / `production` / `test`. Production demands an explicit secret key. |
| `MONEYPULATOR_HOST` | `127.0.0.1` | Bind address. |
| `MONEYPULATOR_PORT` | `8000` | Bind port (1–65535). |
| `MONEYPULATOR_LOG_LEVEL` | `info` | `debug` / `info` / `warning` / `error`. |
| `MONEYPULATOR_DATABASE_URL` | `sqlite:///./moneypulator.db` | Any SQLAlchemy URL (e.g. `postgresql://…`). SQLite gets WAL, FK enforcement and a busy timeout automatically. |
| `MONEYPULATOR_RUN_MIGRATIONS` | `true` | Run `alembic upgrade head` on startup. |
| `MONEYPULATOR_SECRET_KEY` | *(empty)* | HMAC/session secret. **Required in production.** Empty in dev/test ⇒ ephemeral key generated, health reports auth `degraded`. Never log or commit. |
| `MONEYPULATOR_BOOTSTRAP_ADMIN_TOKEN` | *(empty)* | When set, ensures an `admin` user whose API key equals this token. Use a long random string; rotate by changing the value and restarting. |
| `MONEYPULATOR_AUTH_REQUIRED` | `true` | `false` allows anonymous principals with **no permissions** (useful for route smoke tests; data routes still fail closed). |
| `MONEYPULATOR_RATE_LIMIT_REQUESTS` | `240` | Token-bucket capacity per credential/IP. |
| `MONEYPULATOR_RATE_LIMIT_WINDOW_SECONDS` | `60` | Refill window. |
| `MONEYPULATOR_TOOL_TIMEOUT_SECONDS` | `5` | Default wall-clock timeout for tools that opt into timeouts. |
| `MONEYPULATOR_ORCHESTRATOR_MAX_WORKERS` | `4` | Upper bound on parallel mission tasks (1–32). |
| `MONEYPULATOR_WORKER_ID` | *(empty)* | Mission worker identifier (empty ⇒ generated). Shown on every job it holds (`leased_by`). |
| `MONEYPULATOR_WORKER_POLL_INTERVAL_SECONDS` | `1.0` | Worker queue poll interval. |
| `MONEYPULATOR_WORKER_LEASE_SECONDS` | `60` | Job lease window; a heartbeat extends it while the job runs, expiry triggers crash recovery. |
| `MONEYPULATOR_WORKER_MAX_ATTEMPTS` | `3` | Default attempt budget per async job (1–10) before the terminal `dead` state. |
| `MONEYPULATOR_WORKER_BACKOFF_BASE_SECONDS` | `5` | Base for exponential retry backoff (capped at 10× base). |
| `MONEYPULATOR_CORS_ORIGINS` | *(empty)* | Comma-separated exact origins allowed to call the API from a browser (e.g. `https://workstation.example`). Empty (default) ⇒ no CORS middleware, cross-origin browser requests unchanged. Bearer-token auth only — cookies/credentials are never enabled. |
| `MONEYPULATOR_MARKET_DATA_PROVIDER` | *(empty)* | Provider name. **Implemented: `binance`** (keyless public spot REST; live crypto quotes/candles) and **`frankfurter`** (official ECB-blended FX reference rates, keyless: `EURUSD`/`GBPJPY`/`XAUUSD` quotes and 1d candles; quality `delayed`, `reference_rate`-flagged) and **`oanda`** (official REST-v20 PRACTICE market data — read-only two-sided pricing + midpoint candles + instrument metadata; requires a practice token; the LIVE environment `api-fxtrade.oanda.com` is refused structurally — see `docs/market-data-providers.md`). Empty ⇒ `unconfigured`; unknown names ⇒ `unavailable`. |
| `MONEYPULATOR_MARKET_DATA_API_KEY` | *(empty)* | Provider credential. Never logged, never echoed in errors. Binance public market data needs NO key. For `oanda` this is the PRACTICE personal access token (Authorization: Bearer). |
| `MONEYPULATOR_MARKET_DATA_BASE_URL` | *(empty)* | REST base override for the provider (proxies/mirrors/tests; default `https://api.binance.com` for binance, `https://api.frankfurter.dev` for frankfurter, `https://api-fxpractice.oanda.com` for oanda). For oanda: plain http is accepted only on localhost (test doubles) and https is required otherwise; the live environment is refused. |
| `MONEYPULATOR_OANDA_ACCOUNT_ID` | *(empty)* | OANDA practice accountID for the account-scoped pricing endpoint (`/v3/accounts/{accountID}/pricing`). Without it, oanda quotes state the exact prerequisite (candles/metadata still work). |
| `MONEYPULATOR_MARKET_DATA_FAILOVER_PROVIDERS` | *(empty)* | Comma-separated provider names tried (in order) when the primary provider fails. Only KEYLESS providers are valid candidates (keyed providers are refused with the exact reason); a candidate is only ever used when semantically compatible with the request (same quote type + intraday semantics + timeframe support) — daily reference rates can never substitute intraday quotes. The observation's provider field shows the actual server. |
| `MONEYPULATOR_MARKET_OBSERVATIONS_RETENTION` | `2000` | Rows kept per (provider, instrument, timeframe) in `market_observations` (bounded retention; 100–100000). |
| `MONEYPULATOR_MARKET_STREAM_BASE_URL` | *(empty ⇒ `wss://stream.binance.com:9443`)* | Binance combined-stream WebSocket base (tests/mirrors). Binance only — no other provider supports streaming. |
| `MONEYPULATOR_MARKET_STREAM_STALE_SECONDS` | `90` | Force-reconnect a stream socket that received NO frames (pings included) for this long; >5 s. |
| `MONEYPULATOR_MARKET_STREAM_QUEUE_BOUND` | `2000` | Bound for the persister/listener queues; overflow drops the OLDEST events and counts them (10–100000). |
| `MONEYPULATOR_DEMO_BROKER` | *(empty)* | Demo execution venue. **`paper-simulated`** selects Eurelia's internal PAPER venue (Mission 03): genuine deterministic simulator — SIMULATED labels everywhere, fills `paper_simulated_fill`, priced from real observations. Empty ⇒ `unconfigured`; any other name ⇒ `unavailable` (no EXTERNAL driver ships; HFM/FxPro have no official public/demo REST API — see integration guide). Real money is structurally out of this seam. |
| `MONEYPULATOR_DEMO_BROKER_API_KEY` | *(empty)* | Demo-broker credential. Never logged. |
| `MONEYPULATOR_DEMO_BROKER_API_SECRET` | *(empty)* | Demo-broker secret. Never logged. |
| `MONEYPULATOR_PAPER_SPREAD` | `0` | Paper venue fill assumption: full bid-ask spread (price units). Persisted with every fill. |
| `MONEYPULATOR_PAPER_SLIPPAGE` | `0` | Paper venue fill assumption: adverse slippage per side (price units). |
| `MONEYPULATOR_PAPER_COMMISSION_PER_UNIT` | `0` | Paper venue fill assumption: commission per volume unit per side (account currency). |
| `MONEYPULATOR_REAL_TRADING_ENABLED` | `false` | Real-money trading switch. **Requires acknowledgement.** |
| `MONEYPULATOR_REAL_TRADING_ACK` | *(empty)* | Must equal `REAL-TRADING-ENABLED-I-ACCEPT-RISK` when the switch above is `true`, or startup fails. |

## Security-relevant behaviour

- Startup fails on: production without a secret key; real trading enabled
  without the exact acknowledgement; invalid log level/port.
- `GET /health/ready` reports configuration truthfully: market data
  `unconfigured`, real trading `disabled`, auth `degraded` while the
  secret key is ephemeral.
- Settings summaries used in logs mask database credentials and never
  include secret values (`tests/test_config.py` enforces this).
