# External broker research — Mission 05 re-verification (2026-12-31)

Re-verified from OFFICIAL primary sources (dated URLs below). Research rule:
read-only market-data access first, trading later; **no scraping, no
reverse-engineered private endpoints, no claims of automation the broker
does not document.** The external `BROKER_ADAPTERS` registry stays EMPTY
until a verified adapter + user credentials exist; every entry below
records the exact prerequisites. Real-money trading remains forbidden in
this scope.

**Mission 05 re-verification separates each broker's API classes** —
market-data API vs account read-only API vs order-execution API — because
practice market data does NOT imply order execution, and account
read-only access does not imply either:

| Broker | Market-data API | Account read-only API | Order execution API | Practice/demo path | Registry state |
|---|---|---|---|---|---|
| HFM | none documented | none documented | none documented (MT4/MT5 EAs are terminal automation, not an API) | MT4/MT5 demo terminals | `unavailable` (an official API) |
| FxPro | none first-party (cTrader Automate in-platform) | none first-party | none first-party | cTrader Open API (cTID + broker demo account + app registration) | `unavailable` (cTrader Open API credentials) |
| OANDA | **yes — pricing/candles (+ documented streaming pricing)** | **yes — GET /v3/accounts, GET /v3/accounts/{id} (NAV/balance/positions/trades/orders), /summary** | documented (`/v3/accounts/{id}/orders` et al.) — **deliberately NOT implemented** | **practice environment** `api-fxpractice.oanda.com` | market-data adapter implemented + contract-tested; execution `unavailable` by scope |
| IBKR | yes — Web API market data | yes — Web API portfolio/account | yes — Web API/TWS/FIX orders | paper accounts (official: "We recommend using the paper account for initial testing") | `unavailable` (account + credentials + local CP gateway) |

## Findings per broker (all verified 2026-12-31)

### HFM — no official public API in any class ⇒ honestly unavailable

- Official site: https://www.hfm.com/int/en (2026-12-31; direct fetch
  timed out, findings re-verified via official-site pages indexed by
  search: https://www.hfm.com/int/en/trading-tools,
  https://www.hfm.com/int/en/platforms/mt4-terminal,
  https://www.hfm.com/sc/en/trading-tools/vps-hosting).
- What HFM documents for automation: MetaTrader 4/5 terminals, VPS
  hosting for EAs ("install MetaTrader 4 or MetaTrader 5 on your VPS"),
  and an in-terminal one-click-trading EA. **No REST/web API is
  documented anywhere on the official site.**
- Verdict: `unavailable` in every class. Prerequisite: an official
  public API (does not exist today). Do NOT bridge via MT4 EA
  automation — that is terminal automation, not a documented API, and is
  out of scope per the no-reverse-engineering rule.

### FxPro — no first-party public REST API in any class; cTrader Open API is the credible path

- Official pages (2026-12-31; the main site serves a Cloudflare
  bot-check to non-browser clients — noted, not bypassed):
  https://www.fxpro.com/trading-tools/algo-trading ("Algorithmic
  trading available via cTrader Automate"),
  https://www.fxpro.com/trading-platforms/ctrader.
- FxPro's own automation surfaces are MT4/MT5 + cTrader Automate
  (in-platform). **No first-party public REST API is documented in any
  class** (market data, account or execution).
- The credible documented path is the **cTrader Open API**
  (https://help.ctrader.com/open-api, 2026-12-31): JSON or Protobuf
  messages, real-time market data AND all trading operations (both
  classes), demo accounts recommended for development, rate limits ~50
  req/s (non-historical) and ~5 req/s (historical). Access requires a
  cTrader ID (cTID), application registration, and a trading account
  with a cTrader-affiliated broker (FxPro offers cTrader).
- Verdict: `unavailable` for a first-party adapter. Prerequisite for the
  cTrader path: a cTrader demo account with an FxPro (or other
  cTrader-affiliated) broker + registered Open API application
  credentials — user-supplied, never embedded.

### OANDA — official REST-v20; market data implemented, execution deliberately not

- Official developer portal (2026-12-31): https://developer.oanda.com/
  and https://developer.oanda.com/rest-live-v20/introduction/
  ("REST-v20" APIs; account-scoped bearer-token auth; RequestID response
  headers on every endpoint).
- **Practice environment**: `https://api-fxpractice.oanda.com` (live:
  `https://api-fxtrade.oanda.com` — refused structurally by the
  platform's adapter).
- **Market-data API (implemented this mission, read-only)**:
  - `GET /v3/accounts/{accountID}/pricing` — two-sided bid/ask books
    with liquidity, `since` param for efficient polling (endpoint
    rate-limit note in the official docs: 120 requests/second);
  - `GET /v3/instruments/{instrument}/candles` — midpoint candles with
    the provider's own `complete` flag;
  - `GET /v3/instruments/{instrument}` — pipLocation/displayPrecision
    instrument metadata;
  - a documented STREAMING pricing endpoint
    (`/v3/accounts/{accountID}/pricing/stream`, max 4 prices/s per
    instrument) — NOT implemented; the adapter declares REST polling
    only (honest capability, no claim).
- **Account read-only API (documented, NOT implemented)**:
  `GET /v3/accounts` (token-scoped account list), `GET /v3/accounts/
  {accountID}` (full details: NAV, balance, currency, margin,
  positions, trades, orders), `GET /v3/accounts/{accountID}/summary`.
- **Order execution API (documented, NOT implemented and not connected
  by any code path)**: order/trade/position/transaction endpoint
  families exist in the same REST-v20 docs. Practice market data does
  NOT imply execution: this mission implements zero execution.
- Verdict: market data `implemented + contract-tested, not live-tested`
  (no practice credentials in this environment — exact prerequisite: a
  practice account + personal access token). Execution: `unavailable by
  scope` (the mission forbids implementing order submission).

### Interactive Brokers — official APIs in every class; paper accounts confirmed

- Official API hub (2026-12-31):
  https://www.interactivebrokers.com/campus/ibkr-api-page/ — TWS API
  (C++, C#, Java, Python, R…), Client Portal Web API, FIX, Excel
  integrations.
- Client Portal Web API (2026-12-31,
  https://www.interactivebrokers.com/campus/ibkr-api-page/webapi-doc,
  https://interactivebrokers.github.io/cpwebapi): REST over a localhost
  gateway client; official statement: "Client Portal API supports both
  paper and live accounts. We recommend using the paper account for
  initial testing and development, and only switching to live" — genuine
  market data, portfolio/account and order endpoints with a paper path.
- Operational prerequisite is heavier than OANDA's: the local CP
  Gateway session must be running (TWS API additionally requires the
  TWS terminal).
- Verdict: `unavailable`; prerequisite: an IBKR paper account +
  credentials + the local gateway/terminal process. Not the first
  target.

## Secrets lifecycle (setup, rotation, revocation, ownership, troubleshooting)

Applies to any future provider/broker credential (today: the OANDA
practice token is the only keyed provider surface):

- **Setup**: credentials enter ONLY via environment/secret storage
  (`MONEYPULATOR_MARKET_DATA_API_KEY`; OANDA practice accountID via
  `MONEYPULATOR_OANDA_ACCOUNT_ID`). They are never committed, logged,
  echoed in errors (the adapter's redaction is tested), sent to LLMs,
  or printed by the self-test command (it reports configured/not-
  configured booleans and masked URLs only).
- **Rotation**: replace the secret in the secret store and restart the
  process; the adapter reads the token per construction. Old tokens
  keep working until revoked provider-side.
- **Revocation**: revoke at the provider portal (OANDA: Account
  Management → Manage API Access). Platform effects: every authenticated
  call fails 401 with the redacted "credentials missing, malformed or
  revoked" message; tool status degrades honestly; no partial data is
  served. Revoke DURING an SSE stream and the stream closes (mid-stream
  re-authentication).
- **Ownership**: API keys are per-user platform credentials with
  per-user scoping (`market:read` etc.); provider credentials are
  process-level, owned by the operator who configured the environment —
  not per-trading-user. Demo and live accounts are separate; the OANDA
  adapter structurally cannot route to the live environment.
- **Troubleshooting**: `python -m moneypulator.market_data.selftest`
  prints the redacted configuration, the capability matrix and (with
  `--live`) one honest connectivity attempt per surface; `market.health`
  surfaces provider + stream state (last success, failures, circuit
  breaker, clock drift, gaps, reconnects, drops, last error). 401s mean
  the token is wrong/revoked; 429s mean rate limiting (Retry-After is
  honored); 5xx are provider outages (failover applies only across
  semantically compatible providers).

## Conclusion for the external seam

The internal PAPER venue (`paper-simulated`) remains the only execution
surface — by design, not by omission. The external seam's honest state is
surfaced where it is consumed: demo order tools report `unconfigured`
until `MONEYPULATOR_DEMO_BROKER` names a real driver, and mission views
carry the exact broker detail in their execution gate. The OANDA
practice REST API is the verified first target: its market-data class is
already implemented (read-only adapter), account read-only would be the
next additive step, and order execution remains behind explicit scope
decisions and the RiskGuardian — never implied by data access.

