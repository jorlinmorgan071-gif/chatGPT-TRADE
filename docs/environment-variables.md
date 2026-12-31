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
| `MONEYPULATOR_MARKET_DATA_PROVIDER` | *(empty)* | Provider name. **`binance` is implemented** (genuine keyless PUBLIC spot API: `market.quote`/`market.candles` fetch, validate, persist and emit `MARKET_DATA_UPDATED`). Empty ⇒ market tools honestly report `unconfigured`. Any other value ⇒ `unavailable` (no driver). |
| `MONEYPULATOR_MARKET_DATA_API_KEY` | *(empty)* | Provider credential. Never logged. Binance public market data needs NO key. |
| `MONEYPULATOR_MARKET_DATA_BASE_URL` | *(empty)* | REST base override for the provider (proxies/mirrors/tests; default `https://api.binance.com` for binance). |
| `MONEYPULATOR_MARKET_OBSERVATIONS_RETENTION` | `2000` | Rows kept per (provider, instrument, timeframe) in `market_observations` (bounded retention; 100–100000). |
| `MONEYPULATOR_DEMO_BROKER` | *(empty)* | Demo-broker adapter name. **No driver ships with the platform**: any value ⇒ order tools honestly report `unavailable`; empty ⇒ `unconfigured`. Real money is structurally out of this seam. |
| `MONEYPULATOR_DEMO_BROKER_API_KEY` | *(empty)* | Demo-broker credential. Never logged. |
| `MONEYPULATOR_DEMO_BROKER_API_SECRET` | *(empty)* | Demo-broker secret. Never logged. |
| `MONEYPULATOR_REAL_TRADING_ENABLED` | `false` | Real-money trading switch. **Requires acknowledgement.** |
| `MONEYPULATOR_AI_ENABLED` | `true` | Master switch for AI conversation turns (`false` ⇒ honest refusal). |
| `MONEYPULATOR_AI_DEFAULT_TIMEOUT_SECONDS` | `60` | Per-turn provider timeout. |
| `MONEYPULATOR_AI_ROSTER_FILE` | *(empty)* | Optional JSON roster override (adds operator-VERIFIED free models; the router still hard-gates on `free_tier`). |
| `MONEYPULATOR_AI_OPENAI_COMPAT_BASE_URL` | *(empty)* | Operator-wired OpenAI-compatible endpoint — must be a VERIFIED FREE service; empty ⇒ provider honestly `unconfigured`. |
| `MONEYPULATOR_AI_OPENAI_COMPAT_API_KEY` | *(empty)* | Endpoint credential. Never logged. |
| `MONEYPULATOR_AI_MAX_TOOL_CALLS_PER_TURN` | `6` | Per-specialist tool-call budget per turn. |
| `MONEYPULATOR_AI_MAX_PARALLEL_AGENTS` | `4` | Bound on parallel specialists per turn. |
| `MONEYPULATOR_AI_PER_USER_CONCURRENCY` | `2` | Concurrent agent turns per user (429 above). |
| `MONEYPULATOR_AI_CIRCUIT_FAILURE_THRESHOLD` | `3` | Consecutive failures before a model's circuit opens. |
| `MONEYPULATOR_AI_CIRCUIT_OPEN_SECONDS` | `60` | Cooldown for a generic-failure open circuit. |
| `MONEYPULATOR_AI_RATE_LIMIT_COOLDOWN_SECONDS` | `120` | Longer observed backoff for rate-limited models (no official reset window is documented). |
| `MONEYPULATOR_AI_PROBE_COOLDOWN_SECONDS` | `300` | Minimum seconds between ACTIVE provider probes (quota protection; `force=true` bypasses for operators). |
| `MONEYPULATOR_AI_ROSTER_STALE_DAYS` | `30` | Roster entries not live-verified for this many days show `stale: true`. |
| `MONEYPULATOR_FILES_ROOT` | `/tmp/moneypulator-files` | Secure file-intake storage root (per-user dirs, random keys). |
| `MONEYPULATOR_FILES_MAX_BYTES` | `10485760` | Upload size limit (10 MiB). |
| `MONEYPULATOR_FILES_MAX_PAGES` | `200` | PDF page limit at extraction. |
| `MONEYPULATOR_FILES_TTL_SECONDS` | `86400` | Stored-file lifetime before automatic purge (24h). |
| `MONEYPULATOR_REAL_TRADING_ACK` | *(empty)* | Must equal `REAL-TRADING-ENABLED-I-ACCEPT-RISK` when the switch above is `true`, or startup fails. |

## Security-relevant behaviour

- Startup fails on: production without a secret key; real trading enabled
  without the exact acknowledgement; invalid log level/port.
- `GET /health/ready` reports configuration truthfully: market data
  `unconfigured`, real trading `disabled`, auth `degraded` while the
  secret key is ephemeral.
- Settings summaries used in logs mask database credentials and never
  include secret values (`tests/test_config.py` enforces this).
