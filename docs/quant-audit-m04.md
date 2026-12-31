# Quant Correctness Audit — Mission 04 Gap Matrix

Auditor: Zhimski. Method: adversarial probing of every Mission 02/03 engine
with edge-case inputs BEFORE new feature work; each finding classified as
defect / pinned-semantics / gap / verified-clean.

## Matrix

| Area | Finding | Class | Action |
|---|---|---|---|
| InstrumentSpec volume grid | With `min_volume=0`, a snapped-down raw volume could become **0** — a meaningless zero-size position carrying zero risk slipped through the `value < min` check | **Defect** | Fixed: `validate_volume` rejects non-positive volumes; regression tests |
| InstrumentSpec precision | `price_precision`/`volume_precision` were unvalidated vs the tick/lot grids — a spec claiming 1-decimal price precision with a 3-decimal tick was accepted | **Defect** | Fixed: coherence validator requires precisions to express the grids; tests |
| pip/tick/point conversions | Explicit per-spec (`pip_size`, `tick_size`, `contract_size`, conversion) — no universal pip assumption anywhere; FX majors, JPY-style 0.01 pip, metals (XAU 0.1 pip / 100 contract), indices (1-point), crypto all compute from explicit metadata | Verified clean | Pinned by new per-class tests (`test_quant_audit_m04.py`) |
| base/quote/account conversion | `quote != account` requires `quote_to_account_rate` (rejected otherwise); `quote == account` requires rate 1/absent | Verified clean | Already tested (M02); re-pinned |
| Leverage/margin | Bounds 1..500 enforced; margin = notional/leverage | Verified clean | Already tested |
| Sizing | Risk-derived volume, snap-DOWN, infeasible-budget rejection, cap notes | Verified clean | Already tested; zero-volume defect fixed upstream |
| Decimal discipline | Money/price/volume Decimal; statistical aggregates float (documented policy) | Verified clean | — |
| Stats semantics | Breakeven trades count as non-wins (win = pnl > 0); max-drawdown percentage may exceed 100% when equity crosses below zero (correct peak-to-trough semantics); Sharpe rf math verified; Sortino divides downside deviation by total N (documented) | Pinned semantics | New pinning tests |
| TA / indicators | Causality, lookback, warmup-nulls — verified in M02 | Verified clean | Existing suites |
| Backtest engine | No-look-ahead (mutation-tested), stop-first, gap fills, costs, rejections, unrealised end marks | Verified clean | Existing suites; parity tests (M03) |
| Forward engine | Immutability, horizon guard, idempotency, post-decision-only observations | Verified clean | Existing suites |
| StrategyEngine adapter | Protocol conformance, data honesty paths, sizing gates | Verified clean | Existing suites |
| **Portfolio quant** | Exposure, per-instrument/per-currency concentration, aggregate risk, correlation-adjusted risk, daily loss, drawdown, margin utilisation — **did not exist** | **Gap** | New deterministic module `trading/portfolio.py` + `portfolio.analyze` tool + 24 tests. Explicitly analysis-only: order-submission gating stays Eurelia's RiskGuardian |

## Representative cross-class verification values

- EURUSD 1 lot, 20-pip stop → risk exactly $200 (quote == account).
- USDJPY pip value = 0.01 × 100000 × quote→account rate (explicit rate).
- XAUUSD pip (0.1) × contract (100) → $10/pip/lot — explicit, not assumed.
- US30 1-point tick × contract 1 → $1/point/lot — explicit.

## Not-audit-defects (explicitly NOT changed)

- Correlation inputs to `aggregate_risk` are caller assumptions, reported as
  assumptions — never measurements.
- Breakeven-as-non-win is a documented convention, not a bug.

## Section 5 — documents & datasets (commit 5)

| Area | Status | Evidence |
|---|---|---|
| CSV/XLSX OHLCV import | Implemented + tested | `trading/dataset_import.py`: column alias mapping, timezone conversion (naive→declared tz→naive UTC; explicit offsets honoured; DST verified), duplicate/out-of-order/gap detection with row numbers, decimal-precision + tick/lot-grid reports, volume-unit handling, typed provenance (sha256, declared vs observed) |
| "Unlabelled files are not live market data" | Enforced in types | `Classification` model validator rejects LIVE quality; result always `historical`; unlabelled → `identified: false`, analysis-only note; import persists nothing |
| Precise rejections | Implemented + tested | Every rejection carries file/row/column/value/reason (ambiguous slash dates, locale commas, currency symbols, numeric timestamps, OHLC violations, symbol mismatch/mixing, caps) |
| XLSX seam honesty | Implemented + tested | `dataset.xlsx` tool UNCONFIGURED without openpyxl (undeclared optional dep; installed+tested here), `dataset.csv` always operational (stdlib) — the market-data-provider seam pattern |
| Typed document evidence | Implemented + tested | `trading/document_evidence.py`: claims with page/sheet/row/line locators, contract terms verified against authoritative `InstrumentSpec` + account leverage; strategy rules inventoried untested; formulae not symbolically verified (nothing faked); sizing gate blocks on mismatch/ambiguity/conflict/missing/unverifiable-critical terms |
