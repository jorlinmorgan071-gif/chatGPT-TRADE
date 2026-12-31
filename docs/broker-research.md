# External broker research — Mission 04 re-verification (2026-12-31)

Re-verified from OFFICIAL primary sources (dated URLs below). Research rule:
read-only market-data access first, trading later; **no scraping, no
reverse-engineered private endpoints, no claims of automation the broker
does not document.** The external `BROKER_ADAPTERS` registry stays EMPTY
until a verified adapter + user credentials exist; every entry below
records the exact prerequisites. Real-money trading remains forbidden in
this scope.

## Findings per broker (all verified 2026-12-31)

### HFM — no official public API ⇒ honestly unavailable

- Official site: https://www.hfm.com/int/en (2026-12-31; direct fetch
  timed out, findings re-verified via official-site pages indexed by
  search: https://www.hfm.com/int/en/trading-tools,
  https://www.hfm.com/int/en/platforms/mt4-terminal,
  https://www.hfm.com/sc/en/trading-tools/vps-hosting).
- What HFM documents for automation: MetaTrader 4/5 terminals, VPS
  hosting for EAs ("install MetaTrader 4 or MetaTrader 5 on your VPS"),
  and an in-terminal one-click-trading EA. **No REST/web API is
  documented anywhere on the official site.**
- Verdict: `unavailable`. Prerequisite: an official public API (does not
  exist today). Do NOT bridge via MT4 EA automation — that is terminal
  automation, not a documented API, and is out of scope per the
  no-reverse-engineering rule.

### FxPro — no first-party public REST API; cTrader Open API is the credible path

- Official pages (2026-12-31; the main site serves a Cloudflare
  bot-check to non-browser clients — noted, not bypassed):
  https://www.fxpro.com/trading-tools/algo-trading ("Algorithmic
  trading available via cTrader Automate"), 
  https://www.fxpro.com/trading-platforms/ctrader.
- FxPro's own automation surfaces are MT4/MT5 + cTrader Automate
  (in-platform). **No first-party public REST API is documented.**
- The credible documented path is the **cTrader Open API**
  (https://help.ctrader.com/open-api, 2026-12-31): JSON or Protobuf
  messages, real-time market data and all trading operations, demo
  accounts recommended for development, rate limits ~50 req/s
  (non-historical) and ~5 req/s (historical). Access requires a cTrader
  ID (cTID), application registration, and a trading account with a
  cTrader-affiliated broker (FxPro offers cTrader).
- Verdict: `unavailable` for a first-party adapter. Prerequisite for the
  cTrader path: a cTrader demo account with an FxPro (or other
  cTrader-affiliated) broker + registered Open API application
  credentials — user-supplied, never embedded.

### OANDA — official REST-v20 with a practice environment ⇒ the recommended first target

- Official developer portal (2026-12-31): https://developer.oanda.com/
  and https://developer.oanda.com/rest-live-v20/introduction/
  ("REST-v20" APIs; account-based token auth).
- **Practice environment**: `https://api-fxpractice.oanda.com` (live:
  `https://api-fxtrade.oanda.com`) — both documented in the
  introduction's example configuration.
- Authentication: a personal access token generated in the account
  portal ("Manage API Access"), sent as a bearer token.
- Official pricing endpoints (2026-12-31,
  https://developer.oanda.com/rest-live-v20/pricing-ep/):
  - `GET /v3/accounts/{accountID}/pricing` — current bid/ask with
    liquidity levels, `since` parameter for efficient polling;
  - `GET /v3/accounts/{accountID}/candles/latest` — most recently
    completed candles with granularities;
  - `GET /v3/accounts/{accountID}/pricing/stream` — a documented
    STREAMING pricing endpoint (at most 4 prices/second per instrument).
- Order/trade/position endpoints exist in the same API family.
- Verdict: `unavailable` today only because **no user credentials exist
  in this environment** — the API is official, public and documented,
  with a genuine practice environment. Prerequisite: a user OANDA
  practice account + personal access token (env-configured). The
  integration order, if/when built: read-only pricing/candles first
  (market data + observations with provider provenance), order routing
  last, behind the existing RiskGuardian and `demo:trade` boundary.

### Interactive Brokers — official API lineup confirmed

- Official API hub (2026-12-31):
  https://www.interactivebrokers.com/campus/ibkr-api-page/ — TWS API
  (C++, C#, Java, Python, R…), Client Portal Web API, FIX, Excel
  integrations.
- These are genuine official APIs with paper-account support in IBKR's
  paper-trading environment; the Client Portal Web API additionally
  requires the local CP Gateway session, and TWS requires the TWS
  terminal running — heavier operational prerequisites than OANDA's.
- Verdict: `unavailable`; prerequisite: an IBKR (paper) account +
  credentials + the gateway/terminal process. Not the first target.

## Conclusion for the external seam

| Broker | Official public API | Demo/practice path | Credentials | Registry state |
|---|---|---|---|---|
| HFM | none documented | MT4/MT5 EAs only (not an API) | — | `unavailable` (prerequisite: an official API) |
| FxPro | none first-party | cTrader Open API (cTID + broker demo account + app registration) | — | `unavailable` (prerequisite: cTrader Open API credentials) |
| OANDA | **yes — REST-v20** | **practice environment `api-fxpractice.oanda.com`** | none present | `unavailable` (prerequisite: practice account + personal access token) |
| IBKR | **yes — TWS / Web API / FIX** | paper accounts | none present | `unavailable` (prerequisite: account + credentials) |

The internal PAPER venue (`paper-simulated`) remains the only execution
surface — by design, not by omission. The external seam's honest state is
surfaced where it is consumed: demo order tools report `unconfigured`
until `MONEYPULATOR_DEMO_BROKER` names a real driver, and mission views
carry the exact broker detail in their execution gate. The OANDA
practice REST API is the recommended first verified target should demo
execution move beyond the internal simulator.
