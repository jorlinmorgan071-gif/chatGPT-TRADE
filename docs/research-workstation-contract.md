# Strategy-research workstation contract packet (Mission 08 §1)

**From:** Zhimski (`agent/zhimski-intelligence`)
**To:** MORGÆN (workstation UI) and Lin (platform catalogue owner)
**Verified at:** branch HEAD (this commit); peer facts recorded read-only
at Lin `5c5b768` and MORGÆN `a4e8911`.
**Purpose:** surface the real strategy-research tools in the workstation
with exact schemas, permission scopes, failure states and examples —
nothing inferred, nothing guessed. No frontend UI is built on this
branch (per directive); this packet is the integration input.

## 1. Tools surfaced for the workstation

| Tool | Purpose | Permission scope | Status |
|---|---|---|---|
| `strategy.list` | catalog discovery (six strategies, versions, parameters, regime fit, data requirements) | `tools:invoke` | operational |
| `strategy.evaluate` | one strategy decision over candles (BUY/SELL/WAIT + evidence) | `tools:invoke` | operational |
| `research.strategy` | the research workflow: data quality → regime → candidates → evidence → verdict (WAIT when no setup) | `tools:invoke` | operational |
| `research.strategies` | robust multi-strategy report: OOS walk-forward folds (regime-labelled), cost stress, quality metrics, sample-size-refusing ranking | `tools:invoke` | operational |
| `research.chart` | chart-image vertical slice through the file-intelligence layer | `tools:invoke` + `files:read` (enforced NESTED on the caller's principal) | operational when the file layer is registered; honestly `unavailable` otherwise |
| `documents.research` | document → anchored claims → optional verification | `tools:invoke` + `files:read` (nested) | same availability rule |
| `backtest.run` | full backtest (walk-forward folds, sweeps, IS/OOS) | `tools:invoke` + `demo:trade` | operational |

MORGÆN today consumes `strategy.list` and the `strategy_research`
mission workflow; `demo.mission.create` requires **`strategy_name`
(required, `strategy_version` optional)** — unchanged, and the
ZhimskiStrategyEngine answers `strategy_name: "zhimski"`. None of the
`research.*` tools are consumed yet; this packet is the additive step.

## 2. Exact input schemas

All inputs are strict (`extra="forbid"` → unknown fields are 422).
`*` = required.

### `research.strategy` — workflow verdict (the workstation's main card)
- `candles*`: array 70..600 of `{opened_at, open, high, low, close,
  volume?, complete?}` (open/high/low/close > 0; strictly ascending
  timestamps; `complete=false` only on the last candle).
- `instrument*`: full InstrumentSpec (all 16 validated fields;
  impossible specs rejected 422 with `problems` list).
- `min_trades_for_setup`: int 2..100 (default 5) — evidence validity.
- `initial_equity`: decimal > 0 (default 1,000,000); `risk_pct`:
  fraction 0<r≤1 (default 0.01).

Output: `workflow: "strategy-research-v1"`, `trace_id`,
`steps[5]` (each: step name, producing tool, step trace id, result),
`data_quality`, `regime{trend_state, volatility_regime}`, `candidates`
(from each catalog definition's own `regime_fit`), `evidence[]` (per
candidate: trades, expectancy, profit factor, `viable_setup`),
`verdict{action: "setups"|"WAIT", setup_candidates, reason, note}`,
`guarantees[4]` (WAIT first-class; no order fields; no invented
suitability). **`verdict.action` never contains order fields** — the UI
must not render a trade button from it.

### `research.strategies` — robust comparison report
- `candles*` (70..600), `instrument*`, `kinds` (≤8 catalog kinds;
  default all six), `folds` 2..5 (default 3),
  `initial_equity`, `risk_pct`, `cost_stress` (≤3
  `{spread|slippage|...}` override dicts — descriptive, never
  optimisation), `min_trades_for_ranking` int 5..200 (default 12).

Output: `reports[]` per strategy with `catalog_version`, `sample`
(candles, oos_folds, oos_trades, full_sample_trades,
`sufficient_for_ranking`), `full_sample` (net_pnl_total + metrics:
`trade_count`, `win_rate`, `expectancy`, `profit_factor`,
`max_drawdown_absolute`, `max_drawdown_pct`, `drawdown_duration`,
`exposure`, `trade_distribution`), `oos_folds_report[]` (regime per
fold, net_pnl_sum, benchmark), `failing_folds`, `cost_stress`
(base_costs, runs, sensitivity), `verdict`. Top level: `series_regime`,
`series_summary` (includes observed `median_spacing_seconds` — the
timeframe EVIDENCE; candles carry no timeframe field and none is
inferred), `oos_ranking` (only sufficient-sample strategies;
`ranking_note`: descriptive, not a recommendation, not a probability),
`limitations[4]`.

**Unavailable-vs-zero semantics (UI must render null as unavailable):**
with zero trades, `win_rate/expectancy/profit_factor/max_drawdown_*`
are **null** (statistics undefined — never 0), and
`cost_stress.sensitivity` is `{"unavailable": true, note}` (a 0.0 delta
would read as "cost-insensitive" evidence). Strategies below the sample
minimum get `verdict: "insufficient_sample..."` and are excluded from
the ranking.

### `strategy.evaluate` — single decision
- `kind*` (catalog kind; unknown → 422 with `available` list),
  `candles*` (2..600), `params` (bounds-checked), `symbol`,
  `timeframe` (canonical e.g. `"1h"`).

Output: `action` ∈ BUY/SELL/WAIT (WAIT is valid — never render an
error), `strategy_kind`, `strategy_version`, `regime_assessment`,
entry/stop/target when actionable, `evidence` (observed_facts,
calculations, interpretations, hypotheses, conflicting_evidence,
missing_inputs, strength), `limitations`, `invalidation`,
`no_calibrated_probability` note. **No probabilities anywhere; no
profitability claims.**

### `strategy.list`
Input: `{}`. Output: catalog entries (kind, name, version,
description, regime_fit, data_requirements, parameters with
bounds/defaults, costs_assumption, evaluation_criteria, tags).

### `research.chart` / `documents.research`
See `docs/chart-research-workflow.md` (contract pinned, drift log).
`research.chart`: `file_id*` + optional declared_instrument /
declared_timeframe / candles (user-confirmed estimates) /
match_market_data / run_structure / run_ta / ta_bars (24..1000) /
**`vision_consent` (default FALSE — the image is routed to the vision
model ONLY on explicit consent; `routing_disclosure` is surfaced
verbatim)**. `documents.research`: `file_id*` + optional file_sha256 /
verify / instrument / account_leverage / max_pages / max_rows.

## 3. Failure states (distinct, tested)

| State | HTTP | `error.code` | Meaning |
|---|---|---|---|
| unauthenticated | 401 | `unauthenticated` | no/invalid bearer token |
| forbidden | 403 | `forbidden` | authenticated, missing scope (e.g. `files:read` for the nested file tools) |
| not found | 404 | `not_found` | unknown tool name OR unknown/unowned file id |
| malformed input | 422 | `validation_failed` | schema violation (unknown field, bad candle, impossible instrument spec — `details.problems`) |
| configured-but-unavailable | 503 | `tool_unconfigured` | tool registered but its dependency absent (e.g. no file-intelligence layer) |
| rate limited | 429 | `rate_limited` | per-credential token bucket exhausted; `Retry-After` header |

## 4. Pagination/limits and compatibility rules

- Candle inputs are capped (600 for evaluate/backtest; 70..600 for the
  research tools; 500 candle estimates for research.chart) — the UI must
  chunk longer series by design; there is no server-side pagination of
  candles.
- `research.strategies` output is not paginated (≤ 8 strategies × ≤ 5
  folds — bounded by construction). `strategy.list` returns the whole
  catalog (six entries).
- Compatibility: additive-only evolution (proven against Lin's
  catalogue by `tests/test_platform_catalogue_compat_m07.py`);
  removed fields would be breaking — none removed.
- `strategy_name` requiredness: `demo.mission.create` (MORGÆN type)
  keeps `strategy_name` required, `strategy_version` optional — matches
  the engine adapter; `research.*` tools never take a `strategy_name`.

## 5. Worked examples (copy-paste against a running server)

```jsonc
// strategy discovery
POST /api/v1/tools/strategy.list/invoke  {"input": {}}

// one decision
POST /api/v1/tools/strategy.evaluate/invoke
{"input": {"kind": "trend_following", "candles": [...], "instrument": {...}}}

// the workflow verdict (UI's main research card)
POST /api/v1/tools/research.strategy/invoke
{"input": {"candles": [...], "instrument": {...}}}
// → {"output": {"verdict": {"action": "WAIT", "reason": "no candidate carries ..."}}}

// robust comparison
POST /api/v1/tools/research.strategies/invoke
{"input": {"candles": [...], "instrument": {...}, "folds": 3}}
// → reports[] with per-fold regime labels; insufficient_sample strategies never ranked
```

## 6. Claims the tools never make

No strategy claims profitability; no unvalidated confidence or
probability of success (strength is qualitative evidence grading; any
future probability requires a pinned calibration methodology); WAIT is
a first-class result; ranking is descriptive only; model hypotheses
stay separate from deterministic calculations.

## 7. Evidence vocabulary (Zhimski vs Lin specialist layer — Mission 09 §2)

Two evidence vocabularies exist by design; they are **distinguished, not
aliased**:

| Concept | Zhimski tools emit | Lin's SpecialistEvidence expects |
|---|---|---|
| what tools returned | `observed_facts` | `observed_facts` (same name) |
| computed results | `calculations` | `deterministic_calculations` |
| model reasoning | `interpretations` | `interpretations` (same) |
| unverified statements | `hypotheses` | `hypotheses` (same) |
| absent inputs | `missing_inputs` | `missing_inputs` (same) |

Verified read-only at Lin `9cb2e85` (`agents/ai_runtime.py`
`SpecialistEvidence`). **No global alias exists or is introduced**: Zhimski
tools keep the `calculations` field name (their contract since Mission 02;
the platform catalogue pins it). The `calculations →
deterministic_calculations` translation is an explicit integration-adapter
step for the unified candidate — a deliberate mapping the lead controls,
never a silent rename in either codebase. Tests
(`tests/test_candidate_pack_m09.py::TestEvidenceVocabulary`) pin BOTH
vocabularies so drift in either direction is detected.

`strategy_name` requiredness (verified): required for
`demo.mission.create` (its input schema) and **never** a field of any
`research.*` / `strategy.evaluate` / `dataset.*` tool.
