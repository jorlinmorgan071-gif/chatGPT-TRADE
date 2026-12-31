# Zhimski Mission 04 — Engineering Report

**Agent:** Zhimski (Quant & Visual Intelligence)
**Branch:** `agent/zhimski-intelligence` (only branch touched; `main` untouched)
**Date:** 2026-12-31
**Directive:** Moneypulator Mission 04 — quant correctness audit, strategy
breadth, backtest/forward-validation quality, chart screenshot intelligence,
documents & datasets.

---

## 1. Executive summary

Five commits on `agent/zhimski-intelligence`, each gated green immediately
after commit (`ruff && mypy && pytest` backend; frontend gates verified on
the final HEAD):

| # | SHA | Subject | Post-commit gate |
|---|-----|---------|------------------|
| 1 | `5162b08` | `fix(quant)` correctness audit fixes + deterministic portfolio risk engine | ruff 0 · mypy 0 · 600 passed |
| 2 | `42c16d6` | `feat(strategy)` volatility_squeeze + ema_pullback | ruff 0 · mypy 0 · 617 passed |
| 3 | `1882a68` | `feat(backtest)` drawdown duration, exposure, trade distribution, cost stress, per-fold benchmarks | ruff 0 · mypy 0 · 630 passed |
| 4 | `cccc5fb` | `feat(chart)` chart screenshot intelligence with real OCR pipeline | ruff 0 · mypy 0 · 659 passed + 4 skipped |
| 5 | `80e8f6b` | `feat(datasets)` CSV/XLSX OHLCV import validation + typed document evidence | ruff 0 · mypy 0 · 735 passed + 4 skipped |

Final-HEAD frontend gates: `npx eslint src` exit 0 · `npx tsc --noEmit`
exit 0 · `npx vitest run` 48/48 passed · `npx vite build` exit 0.

Total: **29 registered tools** in the Zhimski toolset (23 through M03 +
`portfolio.analyze`, `chart.parse`, `chart.analyze`, `dataset.csv`,
`dataset.xlsx`, `documents.verify` added by this mission).

---

## 2. Quant correctness audit (section 1) — gap matrix

Full matrix in [`docs/quant-audit-m04.md`](quant-audit-m04.md). Summary:

| Area | Verdict | Action |
|------|---------|--------|
| Instrument volume validation | **Defect** (min_volume=0 allowed zero-size positions) | Fixed: `validate_volume` rejects `value <= 0`; regression test |
| Instrument precision/grid coherence | **Defect** (price_precision 1 with tick 0.001 passed) | Fixed: `decimal_places` cross-checks vs tick/lot grids |
| Portfolio drawdown-at-last-point | **Self-bug** (reported max historical DD, not current) | Fixed: `peak = max(equity); peak - equity[-1]` |
| Portfolio quant capability | **Gap** (did not exist) | Closed: `trading/portfolio.py` + `portfolio.analyze` |
| Money/Decimal discipline, stats semantics, TA causality, backtest no-look-ahead, forward immutability, StrategyEngine adapter | Verified clean | Pinned semantics + hand-computed cross-class tests (EURUSD 20-pip stop = $200; USDJPY pip math with explicit rate; XAUUSD $10/pip/lot; US30 $1/point/lot) |

---

## 3. Strategy breadth (section 2)

- `volatility_squeeze` (v1.0.0): bandwidth percentile within lookback
  (excluding current bar) → squeeze → expansion-ratio → band break;
  no-squeeze → WAIT. ATR stop, R-multiple target.
- `ema_pullback` (v1.0.0): structure trend + EMA alignment + **real** pullback
  touch (bar low ≤ EMA) + resumption; otherwise WAIT.
- Both: versioned definitions in the catalog, OOS-safe tests (fixed
  parameters, walk-forward on fixture series — no in-sample tuning),
  fixture-construction assertions that verify the fixture genuinely exhibits
  the pattern (bandwidth actually in the lowest 20%, low actually ≤ EMA).

WAIT is first-class: every strategy evaluation path returns hold/buy/sell/
pause with a rationale; abstention is an explicit decision, never an
exception.

---

## 4. Backtest / forward-validation quality (section 3)

- `drawdown_duration`: longest + current consecutive bars below running peak,
  `currently_in_drawdown`.
- `exposure`: `position_bars / total_bars` (fraction-of-bars semantics,
  documented; no trades → statistics-undefined note).
- `trade_distribution`: count/wins/losses/breakeven/min/q25/median/q75/max.
- `run_cost_stress`: ≤5 CostModel override scenarios, unknown-field 422 with
  valid_fields, base costs reported, monotonicity tested (higher spread →
  net P&L never increases). Explicitly labelled descriptive stress,
  **not optimisation**.
- Per-fold `benchmark_buy_hold_pct` = `closed[end]/closed[start] - 1`,
  equality-tested against the closed-candle series.
- Forward layer (M03) unchanged: Wilson 95% CI explicitly "not a calibrated
  probability", WAIT=abstention, post-decision observations only.

---

## 5. Chart screenshot intelligence (section 4)

`trading/chart_intelligence.py` (557 lines) + two tools:

- **Typed contract** — `ChartIntake` / `ChartObservation`: provenance, image
  info (format, sha256, dimensions parsed from PNG IHDR / JPEG SOF markers),
  OCR text, deterministic extraction (instrument/timeframe candidates, axis
  price labels, chart type, indicators, drawings, broker-UI flags), ambiguity
  → `needs_confirmation`, `unreadable_fields`, uncertainty level.
- **Real OCR** — pytesseract + system tesseract 5.5.0 (present in this build
  environment). Tests render genuinely labelled candlestick PNGs with
  matplotlib and read "EURUSD"/"H1" back out through the real engine.
  Deployments without the engine: `chart.analyze` is honestly UNCONFIGURED
  (monkeypatch-tested).
- **Never inferred from pixels** — OHLC is never guessed from geometry;
  candles arrive as caller-typed *estimates* with quality flags
  (legible/estimated/unreadable), `needs_confirmation` when ambiguous, and
  structure over estimates is a flagged HYPOTHESIS only.
- **Never traded** — no tool produces executable order fields; guarantee is
  part of every output.
- **Market-data match** — optional comparison against persisted
  observations (real DB queries, 1% tolerance, honest "nothing to compare"
  result).

---

## 6. Documents and datasets (section 5)

`trading/dataset_import.py` (954 lines) + `trading/document_evidence.py`
(331 lines) + three tools:

### CSV/XLSX OHLCV import validation
- Column alias mapping (header variants, ignored-extras reported, duplicates
  and missing columns rejected with accepted-alias lists).
- Timezone: naive timestamps interpreted in the **declared** IANA timezone
  → naive UTC (real zoneinfo, DST-verified: July London 08:00 → 07:00 UTC);
  explicit offsets in values are honoured and counted; slash dates rejected
  as ambiguous (never guessed); numeric timestamps rejected as ambiguous
  (Excel serial vs epoch).
- Duplicates / out-of-order / gaps: precise row numbers; missing-bar runs
  vs declared timeframe; session/weekend gaps reported, not fatal.
- Decimal precision: observed price decimals vs instrument
  `price_precision`; off-tick / off-lot-grid prices **reported, never
  snapped or rounded**.
- Volume units: declared unit recorded ("unknown" → unscaled counts, never
  reinterpreted; "lots" → contract-size conversion *reported*, never
  silently rescaled); zero/missing volume flagged.
- Provenance: format, sha256, size, source kind, declared vs observed
  fields, sheets ignored, captured_at.
- **Unlabelled files are not live market data** — enforced in the type
  system: `Classification` model validator rejects LIVE; results are always
  `historical`; unlabelled → `identified: false`, analysis-only note;
  importing persists nothing.
- Rejections carry file/row/column/value/reason — precise, never bare
  "validation failed".

### Typed document evidence
- `DocLocator` (page/sheet/row/line — claims without location are rejected:
  unauditable), `ContractTermClaim`, `StrategyRuleClaim`, `FormulaClaim`,
  `DocumentEvidence`.
- `documents.verify`: deterministic comparison of contract claims against
  the authoritative `InstrumentSpec` (+ caller-supplied account leverage).
  Sizing gate **blocks** on mismatch, ambiguity, conflicting claims, missing
  sizing-critical terms, or unverifiable critical terms. Guarantees encoded
  in every output: sizing is computed only from authoritative metadata;
  documents never contribute values; verification compares, never imports;
  unverifiable terms are reported, never defaulted.
- Strategy rules inventoried as *untested* (require backtest/forward
  evidence); formulae *not symbolically verified* — no symbolic engine
  exists and none is faked.

---

## 7. Honest classification of every feature

| Feature | Classification | Evidence |
|---------|----------------|----------|
| Audit fixes (volume, precision, drawdown) | implemented + tested | regression tests, hand-computed values |
| Portfolio quant (`portfolio.analyze`) | implemented + tested; analysis-only by design; not live-tested (no broker positions feed; positions are caller-supplied) | 24 tests |
| `volatility_squeeze`, `ema_pullback` | implemented + tested (fixture OOS); not live-tested | 17 tests |
| Backtest quality metrics | implemented + tested (fixture series); not live-tested | 13 tests |
| Chart typed contract + deterministic extraction | implemented + tested | 29 chart tests |
| Chart OCR (pytesseract/tesseract) | implemented + tested **with the real engine in this environment**; deployments without tesseract: intentionally unavailable (UNCONFIGURED, monkeypatch-tested) | real rendered-image OCR tests |
| Chart market-data match | implemented + tested against persisted **fixture** observations through the real persistence layer; not tested against live provider data | fixture DB tests |
| Structure from chart estimates | implemented + tested; explicitly hypothesis-only | gating tests |
| Pixel-to-price OHLC recovery | **not implemented — by design, never** | guarantee in every output |
| Trading from screenshots | **not implemented — by design, never** | guarantee in every output |
| CSV import (`dataset.csv`) | implemented + tested (real CSV bytes, stdlib — always available) | 46 tests |
| XLSX import (`dataset.xlsx`) | implemented + tested **with real openpyxl 3.1.5 in this environment**; deployments without openpyxl: intentionally unavailable (UNCONFIGURED, monkeypatch-tested) | real workbook tests |
| Timezone/DST conversion | implemented + tested (real zoneinfo data) | BST test |
| Document claims contract + verification | implemented + tested; the upstream producer (Lin's PDF/document extraction tool) does not exist yet — the typed contract is the consumption seam, fed via validated JSON until that tool lands | 30 tests |
| Formula symbolic verification | interface-honest: **not implemented, explicitly reported as such** (no fake verification) | status strings tested |
| Live market data from files | **forbidden by type** (Classification validator) | model-validator test |
| Document values in sizing | **forbidden by gate** | blocking-reason tests |

---

## 8. Stubs / TODOs / placeholders / mocks inventory

`grep -rn "TODO|FIXME|XXX|placeholder|not implemented"` over `src/`: **zero
hits**. Every "fake/mock/stub" string occurrence in `src/` is honesty
documentation (e.g. "NOT fake AI", "none is faked", "nothing is faked"), not
code. No production stubs, no fake success, no fabricated data.

Test doubles (all in `tests/` only, all clearly named):
- `monkeypatch` in `test_dataset_import.py` (xlsx seam unconfigured) and
  `test_chart_intelligence.py` (OCR seam unconfigured) — patching the
  availability probe only, to prove the honest-UNCONFIGURED statuses.
- `vi.mock` in `frontend/src/App.test.tsx` (pre-existing, platform frontend
  tests — unchanged by this mission).

Optional dependencies used by production code and **declared** in the
`[intake]` extra of `pyproject.toml`: `pytesseract` (chart OCR) and
`openpyxl` (XLSX import). Both are present in this build environment and
exercised for real in tests; both degrade to honest UNCONFIGURED statuses
where absent. Pre-existing platform seams not in Zhimski's scope and left
untouched: market-data providers (Binance adapter), broker adapter,
RiskGuardian, LLM providers.

---

## 9. Files (this mission)

New: `trading/portfolio.py`, `trading/chart_intelligence.py`,
`trading/dataset_import.py`, `trading/document_evidence.py`,
`tools/builtin/trading/portfolio_tools.py`, `chart_tools.py`,
`dataset_tools.py`, `tests/test_quant_audit_m04.py`,
`test_new_strategies_m04.py`, `test_backtest_quality_m04.py`,
`test_chart_intelligence.py`, `test_dataset_import.py`,
`test_document_evidence.py`, `docs/quant-audit-m04.md`, this report.

Modified: `trading/instruments.py`, `trading/strategy/catalog.py`,
`trading/strategy/engine.py`, `trading/backtest/engine.py`,
`trading/backtest/validation.py`, `tools/builtin/trading/__init__.py`,
`agents/zhimski.py`, `pyproject.toml`.

---

## 10. Limitations (stated plainly)

- No live market data was used in any Zhimski test: all candle series are
  deterministic fixtures; market-data matching runs against persisted
  fixture observations via the real persistence layer. Live-provider
  behaviour is Eurelia's seam, verified there.
- OCR is genuine but bounded: tesseract reads labels and axis text from real
  rendered charts in these tests; it does not and must not recover OHLC from
  pixels, and candle estimates remain caller-supplied with quality flags.
- Cost stress is descriptive, not an optimiser; correlation inputs to
  aggregate risk are caller assumptions, reported as assumptions.
- The document-evidence seam awaits Lin's extraction tool; until then
  claims arrive as validated JSON (the typed contract is ready).
- `dataset.xlsx` / `chart.analyze` availability depends on the optional
  `intake` extra and a system tesseract binary respectively — honest
  UNCONFIGURED statuses where absent.

**Handoff:** branch `agent/zhimski-intelligence` pushed; remote HEAD SHA
verified equal to local HEAD; working tree clean; `main` untouched.
