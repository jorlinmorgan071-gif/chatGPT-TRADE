# Agent tool selection & strategy-research workflow (Mission 05 §5)

## Rule: relevant tools only, never all 33

The free-model agent (Lin's agent runtime) selects tools from the
registry by description. The Zhimski toolset's descriptions now carry the
full contract: inputs, units, supported assets/timeframes, assumptions
and error conditions (upgraded in this mission: `risk.sizing`,
`ta.ohlcv`, `ta.structure`, `strategy.evaluate`, `backtest.run`, plus the
new research tools; the remainder already state them). The agent follows
the deterministic selection contract below — one tool family per question
type, not a spray of every tool:

| Question type | Tool family (in order) |
|---|---|
| "what is the pip value / trade math" | `math.pips` → `math.trade` |
| "how much should I risk / size" | `risk.sizing` (after `math.pips` for distances) |
| "validate this candle data" | `ta.ohlcv` |
| "what is the trend / structure" | `ta.structure` |
| "single indicator value" | `ta.sma` / `ta.ema` / `ta.rsi` / `ta.macd` / `ta.bollinger` / `ta.atr` / `ta.fibonacci` |
| "what does strategy X say now" | `strategy.evaluate` (+ `strategy.list` for kinds) |
| "test strategy X over history" | `backtest.run` (walk-forward when asked for OOS) |
| "compare strategies robustly" | `research.strategies` |
| "research workflow: is there any setup" | `research.strategy` (one call — see below) |
| "analyze this chart screenshot" | `research.chart` (or `chart.analyze` for raw bytes) |
| "what does this document say / verify terms" | `documents.research` → `documents.verify` |
| "import this CSV/XLSX" | `dataset.csv` / `dataset.xlsx` |
| "portfolio risk / exposure" | `portfolio.analyze` |
| "forward validation" | `forward.observe` → `forward.evaluate` → `forward.stats` |

Model outputs are hypotheses; every numeric value comes from the
deterministic tool. The agent executor (ZhimskiQuantAgent) rejects any
tool outside its whitelist with the available list — models cannot reach
unlisted tools; the registry re-checks permissions per invocation with
the caller's own principal.

## Strategy-research workflow (`research.strategy`)

One deterministic call implements the directed workflow —
data quality and regime FIRST, then candidates, then evidence, then
verdict:

1. `data_quality` — validated-series report (volume validity, spacing,
   incomplete-bar exclusion). Volume-dependent candidates are excluded
   when volume is invalid.
2. `regime` — `ta.structure` trend state + volatility regime.
3. `candidates` — from each catalog definition's own `regime_fit`
   (designed/possible), never invented suitability.
4. `evidence` — quick backtest per candidate: trades, expectancy,
   profit factor, net P&L; `viable_setup` only with ≥ `min_trades_for_setup`
   trades AND positive expectancy.
5. `verdict` — `setups` (candidate list) or **WAIT** with the precise
   reason. WAIT is a first-class result: no valid setup means no trade.

Every step carries `trace_id` (`<ctx.trace_id>:<step>`) and the producing
tool, so MORGÆN can render provenance. The output has NO order fields;
sizing (`risk.sizing`) and execution are separate deterministic stages
with their own validation.

## Anti-bypass guarantees (regression-tested)

- Tool whitelist: `{'tool': 'outside.list', ...}` → 422 with the
  available tool list.
- Registry permissions: a caller without the required permission gets
  403 — including for tools invoked NESTED by `research.chart` /
  `documents.research` (`file.image.analyze` enforces `files:read`
  against the caller's principal).
- Malformed sizing inputs (negative equity, zero stop distance,
  incomplete instrument specs) → 422 with precise reasons, through both
  the HTTP route and the agent executor.
- No tool produces executable order fields; screenshot/document analysis
  never triggers trades.
