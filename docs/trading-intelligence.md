# Zhimski Trading Intelligence (Mission 02)

Branch `agent/zhimski-intelligence`. This document is the engineering
contract for the trading-intelligence layer: what is implemented, how it
computes, what it assumes and where it deliberately stops. Everything below
is **implemented and tested** unless explicitly classified otherwise at the
end.

## Capability classification (honest)

| Capability | Status |
|---|---|
| Instrument contract metadata (typed, validated) | implemented and tested |
| Deterministic trade math (pips/tick, P&L, costs, RR, margin, compounding) | implemented and tested |
| Statistics (descriptive + performance, minimum-sample enforced) | implemented and tested |
| Monte Carlo bootstrap, Kelly criterion (labelled, capped) | implemented and tested |
| Position sizing with volume-grid validation | implemented and tested |
| OHLCV validation + indicators (SMA/EMA/RSI/MACD/Bollinger/ATR/volume) | implemented and tested |
| Market structure (swings, trend, zones, breakout/retest, regimes, MTF) | implemented and tested |
| Fibonacci retracement/extension | implemented and tested |
| Strategy catalog (4 baselines) + evidence-aware evaluation | implemented and tested |
| Backtesting engine (no-look-ahead, costs, rejections, benchmarks) | implemented and tested |
| IS/OOS split, walk-forward folds, parameter sensitivity | implemented and tested |
| Platform tools/agent/workflow integration | implemented and tested |
| Market-data fetching / live feeds / broker adapters | **not implemented** (Eurelia's scope) |
| Harmonic patterns, Elliott Wave | **not implemented** (optional per directive) |
| Parameter optimisation inside walk-forward | **not implemented** (v1 measures fixed-parameter stability) |

## Precision policy

- Money, price and volume arithmetic runs on `Decimal` (pydantic coerces
  JSON floats through their shortest string form, so `0.1 + 0.2 == 0.3`
  holds exactly). Boundary outputs are floats/strings as documented.
- Statistical aggregates (means, variances, Sharpe/Sortino, correlations)
  run on binary floats - the standard for such measures - and never
  re-enter money arithmetic.
- TA computations (indicators, structure) run on floats; they are
  analytical measurements, not boundary money values.

## Deterministic mathematics

`InstrumentSpec` (pydantic, extra=forbid) is fully explicit: pip/tick size,
contract size, lot grid, min/max volume, quote->account conversion. Coherence
is validated at construction: pip must be an integer multiple of tick,
max >= min volume, lot step within range, forex/crypto symbols must equal
base+quote, and a conversion rate is required whenever the quote currency
differs from the account currency. **Missing metadata is never guessed** -
rejecting is the honest outcome.

Formulas (all in account currency via the validated conversion):

- pip/tick value = pip/tick size x contract size x volume x conversion
- notional = volume x contract size x price x conversion
- margin = notional / leverage (1..500)
- P&L = (exit - entry) x direction x contract x volume x conversion
- spread cost = spread x contract x volume x conversion (round trip)
- sizing volume = risk budget / (stop distance x contract x conversion),
  snapped DOWN to the lot grid (actual risk <= requested risk)
- percentage return and multiplicative compounding on Decimal

Statistics carry minimum-sample rules (variance/correlation need >= 2
observations; Sharpe/Sortino undefined on zero variance -> `null` with a
reason, never NaN). Sharpe/Sortino are **per-trade** unless an explicit
annualisation factor is supplied; per-trade values are never presented as
annualised. Profit factor is `null` when no losing trades exist (infinity is
not a reportable number).

Monte Carlo (`math.montecarlo`) resamples the observed trade P&L with
replacement; the same seed always produces identical output. Terminal equity
is order-invariant under additive compounding - the resampling order shows
up in the drawdown ladder, which is stated in the output. Kelly
(`math.kelly`) is capped (default 0.25), fractioned, and labelled
assumption-sensitive; it is never a default sizing input (`risk.sizing` is
percentage-based).

## Technical analysis

- **Candles are caller-supplied.** No tool fetches market data; the
  Eurelia `market.candles` seam stays the single future source. Every TA
  output carries `"source": "caller-supplied candles (no provider
  configured)"` plus the observation window.
- Validation is strict on what breaks computation (ascending unique
  timestamps, OHLC relations, positive prices, incomplete candles only at
  the end) and honest on quality (incomplete last candle, missing/zero
  volume, irregular spacing are reported, not fabricated away). The
  incomplete last candle is excluded from every computation.
- Indicators are causal: values at index i use data up to i; appending
  future candles cannot change past values (tested). Warmup positions are
  `null`. Definitions are pinned by tests: Wilder RSI/ATR, SMA-seeded EMA,
  population-std Bollinger, TR[0] = high - low.
- Structure: swings are strict fractals (ties disqualify) and confirm only
  `strength` candles later - recency lag is documented. Trend follows the
  last two swing highs/lows (up/down/ranging/insufficient). S/R zones use
  0.25 x ATR tolerance; supply/demand uses the documented base+impulse
  simplification, not the full drop-base-rally taxonomy. Breakouts close
  through zones; retests touch the zone and hold; failures close back
  through. Volatility regime is the ATR percentile (30/70 thresholds);
  momentum is the EMA slope normalised by ATR. Multi-timeframe agreement
  is computed only when the caller supplies higher-timeframe candles.
- Fibonacci levels derive from phi; anchors are explicit or auto-derived
  from the latest confirmed swings. Levels are hypothesis-generating
  reference prices, never measured facts.

## Strategy framework

Four versioned baselines (1.0.0) with stated regime fit, data requirements,
validated parameter bounds and evaluation criteria:

| Kind | Designed regime | Entry | Exit |
|---|---|---|---|
| `trend_following` | up / down | EMA alignment + structure + momentum agree | invalidation (no fixed target) |
| `mean_reversion` | ranging | Bollinger pierce + RSI extreme agree | middle band, stop beyond buffer |
| `momentum_breakout` | ranging (any possible) | zone break + volume expansion | stop beyond zone, target = R multiple |
| `breakout_retest` | any | breakout + held retest within lookback | stop beyond zone, target = R multiple |

Outcomes are BUY / SELL / WAIT. WAIT is a first-class result with a reason:
insufficient data (below stated requirements), regime mismatch (conflicting
evidence), single-indicator confirmation (conflict), missing volume for
volume-requiring strategies, pending retest (a hypothesis, not a signal).
The evidence object separates observed facts, deterministic calculations,
interpretations, hypotheses, missing inputs and conflicts. Evidence strength
is qualitative (strong/moderate/weak); **no calibrated probability exists**
and every decision says so - no arbitrary confidence percentages.

## Backtesting

Binding execution assumptions (all tested):

1. Decisions at bar i's close use only candles[:i+1] - look-ahead is
   impossible by construction (a mutation test proves closed trades are
   unchanged when future candles change).
2. Entries fill at the NEXT bar's open, never the decision bar's close.
3. Every fill pays the adverse half-spread + slippage.
4. Intrabar stop/target use the bar's high/low; when both are touched the
   stop fills first (pessimistic). A bar that opens beyond a level fills at
   that open (gap honesty, both directions).
5. Sizing is fixed-fractional on the instrument grid; infeasible budgets
   become recorded REJECTED orders, never silent skips.
6. Financing accrues per bar held; commission per side; spread/slippage
   costs reported per trade.
7. Open positions are marked to the bar close; end-of-data exits are
   unrealized marks.
8. Opposite signals stop-and-reverse at the next open.

Validation: chronological IS/OOS split with fixed parameters (no optimiser
exists in v1 - the divergence is reported as an overfit warning, not
silently optimised); walk-forward out-of-sample folds that restart flat
with warmup context preserved; a bounded (<= 5) parameter sensitivity sweep
labelled descriptive - picking the best variant on the same data is
in-sample selection.

## Platform integration

- 19 tools registered in `tools/builtin/trading/` (`math.*`, `ta.*`,
  `strategy.*`, `backtest.run`, `risk.sizing`), all through the standard
  pipeline: pydantic input validation, permissions, honest statuses,
  recording, events. `strategy.register` and persistence inside
  `backtest.run` require the `demo:trade` tier.
- Agent `zhimski-quant` (capabilities `strategy`, `backtesting`) dispatches
  `{"tool": ..., "input": {...}}` task inputs to the whitelisted trading
  tools and emits the catalogue's `ANALYSIS_COMPLETED` event on analysis
  dispatches.
- Workflow `strategy_research` (POST /api/v1/missions): evaluates the
  signal, optionally re-evaluates it for a deterministic-consistency check,
  and backtests with the supplied cost model; failures surface as partial /
  failed missions with error codes.
- Persistence uses the existing schema only - `strategies` (registration,
  evidence updates) and `performance_metrics` (backtest metrics). **No
  migration was needed**; tool_executions/events/audit cover execution
  evidence automatically.
- One platform fix was required and is included: `events/store.py` no
  longer eagerly flushes ambient event inserts. Previously the
  `TOOL_EXECUTION_STARTED` flush held the SQLite write lock for the entire
  tool computation, which stalled failing tools ~5s in the independent
  audit writer and returned spurious `internal_error` mission outcomes for
  parallel tasks. Durability is unchanged - events still commit with the
  caller's transaction.

## Known limitations

- Prefix re-evaluation makes backtesting O(n^2); inputs are bounded
  (600 candles per backtest, 2000 per indicator call).
- No slippage model beyond the constant adverse adjustment; no partial
  fills; no order-book depth.
- Supply/demand zones use the simplified base+impulse definition.
- Walk-forward measures fixed-parameter stability, not optimisation bias.
- Kelly/Monte Carlo projections are assumption-sensitive by construction.
