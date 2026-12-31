# Zhimski Mission 05 — Engineering Report

**Agent:** Zhimski (Quant strategy, chart/document agent workflows, research integrity)
**Branch:** `agent/zhimski-intelligence` (only branch touched; `main` untouched)
**Starting SHA:** `730f6ce` (Mission 04 final; remote HEAD verified equal before editing)
**Date:** 2026-12-31
**Peer contracts consumed (read-only, never merged):** Lin
`origin/agent/lin-platform @ 29959cd` (file.image.analyze / file.pdf.extract /
file.document.extract / file.list; `FILES_READ="files:read"`).

---

## 1. Executive summary

Six commits on `agent/zhimski-intelligence`, each gated green immediately
after commit (backend `ruff && mypy && pytest`; frontend gates on the
final HEAD):

| # | SHA | Subject | Post-commit gate |
|---|-----|---------|------------------|
| 1 | `42bb565` | `feat(research)` chart vertical slice over the file-intelligence contract | ruff 0 · mypy 0 · 755 passed + 4 skipped |
| 2 | `487464c` | `feat(documents)` extraction adapter + formula engine | ruff 0 · mypy 0 · 786 passed + 4 skipped |
| 3 | `e135a82` | `feat(strategy)` robust report, review with evidence, leakage tests | ruff 0 · mypy 0 · 809 passed + 4 skipped |
| 4 | `5c73787` | `feat(portfolio)` currency exposure, labelled correlations, risk-summary schema | ruff 0 · mypy 0 · 846 passed + 4 skipped |
| 5 | `01ec245` | `feat(agent)` research workflow, tool-selection contract, anti-bypass | ruff 0 · mypy 0 · 865 passed + 4 skipped* |
| 6 | `68b69dc` | `fix(tests)` worker backoff race (pre-existing flake, see §8) | ruff 0 · mypy 0 · 869 passed + 4 skipped |

\* run 1: one pre-existing timing test (`test_mission_worker`) flaked
under full-suite load; passed in isolation and on immediate rerun; root
cause fixed in commit 6 with two subsequent clean full-suite runs.

Final-HEAD frontend gates: eslint 0 · tsc 0 · vitest 48/48 · vite build 0.

Toolset: **33 registered tools** (29 through M04 + `research.chart`,
`documents.research`, `research.strategies`, `research.strategy`).

---

## 2. Section 1 — chart analysis vertical slice (closed)

`research.chart` (new): stored chart image by `file_id` → **`file.image.analyze`
invoked through the ToolRegistry** (nested permission check with the
caller's own principal — `files:read` required; audited and recorded like
any execution) → typed ChartObservation contract → optional persisted-
market-data comparison → optional deterministic TA over PERSISTED
observations → structured evidence response.

- **Provenance classes kept separate** (directive): verbatim OCR text,
  vision-model observations (model id + provider uncertainty note,
  hypotheses, untrusted), caller-confirmed estimates, deterministic
  persisted values — each labelled in the output.
- **No duplication of Lin's engine**: his tools are resolved by NAME at
  runtime from the registry; his code is never imported. The contract is
  pinned at `29959cd` (docs/chart-research-workflow.md, with two additive
  proposals: sha256 in file tool outputs; FILES_READ value).
- **Ambiguity handling**: multiple instrument/timeframe candidates →
  confirmation list; cropped axes / missing price scale / unreadable
  images → `unreadable_fields`/`missing_inputs`; broker-UI text = interface
  text; declared-vs-OCR and OCR-vs-vision disagreements recorded
  deterministically; no OHLC recovery from pixels; estimates never
  authoritative.
- **Untrusted content**: instruction-like OCR/vision text reported, never
  obeyed; no executable order fields anywhere.
- **Agent workflow contract** `chart-research-v1` (chart_visual +
  quant_strategy + market_news + risk_guardian) rendered into every
  response with the required final-answer fact classes (observed facts,
  market-data facts, calculations, interpretations, hypotheses, missing
  inputs, disagreements).
- **Evidence**: 20 integration tests with genuine matplotlib-rendered
  PNG/JPEG fixtures flowing through the registered tools (contract
  fixtures with REAL OCR — same engine stack — implementing Lin's
  published contract; clearly named test doubles for the vision-model
  seam only). Permission enforcement proven (403 without `files:read`;
  404 ownership isolation; 422 non-image; honest UNAVAILABLE status when
  the file-intelligence layer is absent).

## 3. Section 2 — document research → verified quant decisions

- **Actual adapter** (`trading/document_adapter.py`, no more JSON-seam-only):
  `documents.research` tool pipes stored document → `file.list` (mime) →
  `file.pdf.extract`/`file.document.extract` (nested registry invokes with
  the caller's permissions) → deterministic keyword adapter → typed
  `ContractTermClaim`/`StrategyRuleClaim`/`FormulaClaim` with
  page/sheet/row/line anchors, extraction method and source hash.
- **Formula verification is REAL** (`trading/formula.py`): whitelisted
  recursive-descent grammar (numbers, identifiers, `+ - * / ^`,
  parentheses; no `eval`, no attribute access, no name lookup), Decimal
  evaluation with authoritative bindings; verdicts `computable`,
  `matches_authoritative_value` (numeric cross-check against the spec,
  e.g. `pip_size * contract_size * volume` → 10 USD), `unverifiable_variables`,
  `unparseable`, `evaluation_error`. Unparseable/unbindable formulae stay
  explicitly unverified — never claimed from an LLM summary.
- **documents.verify stays comparison-only**: broker proposals never
  override the authoritative InstrumentSpec; conflicts/missing critical
  terms block sizing with reasons (unchanged from M04, re-proven).
- **Source-aware evidence**: every claim carries locator + extraction
  method + (when supplied) source hash; the file tools do not expose
  sha256 yet (additive proposal filed); prompt-injection passages marked
  `untrusted` per passage and reported, never obeyed.
- **Evidence**: 32 tests — real reportlab-generated PDFs through real
  pypdf extraction; XLSX (openpyxl), TXT, CSV, DOCX anchor formats;
  thousands-separator and `1:30` leverage normalisation; scanned-page
  marking; formula precedence/safety/authority-matching; full HTTP
  pipeline with permission/404/422 paths and injection containment.

## 4. Section 3 — strategy research and robustness

- **All six strategies reviewed BEFORE adding any new one — none added**
  (`docs/strategy-review-m05.md`, evidence pinned in
  `docs/m05-strategy-evidence.json`, generator
  `scripts/m05_strategy_evidence.py`). Material weaknesses with numbers:
  trend_following whipsaw (−82.5k, PF 0 on the whipsaw fixture);
  mean_reversion fighting genuine breakouts (−76.9k); momentum_breakout
  volume gating (0 trades without real relative-volume variation);
  breakout_retest rarity (1 trade, stopped); volatility_squeeze OOS
  sample size; ema_pullback trend losses (−6.4k designed-regime, −33.7k
  whipsaw).
- **Regime classification & multi-TF**: no new classifier invented — the
  existing structure module's data requirements are explicit; OOS folds
  in the robust report are now regime-labelled per fold slice.
- **`research.strategies`** (new): robust evaluation report across OOS
  walk-forward folds (regime-labelled), cost stress and full-sample
  metrics — sample size, trade count, drawdown, drawdown duration,
  exposure, expectancy, profit factor, cost sensitivity, failing folds.
  **No ranking below the minimum OOS trade count**; ranking labelled
  descriptive, not a recommendation, not a probability. Cross-instrument
  comparison = multiple calls sharing the schema (one call, one dataset).
- **Risk tests** (`tests/test_strategy_robustness_m05.py`): look-ahead
  mutation invariance for ALL six strategies + future-removal invariance;
  IS/OOS divergence visibility; session-boundary gap causality and
  reporting; duplicate/incomplete candles through the tool boundary (422);
  unknown-kind 422 with catalog; spread-widening monotonicity through the
  report; determinism; no-probability assertions; fold-entry boundaries.
  Pre-existing coverage (M02–M04) remains: mutation-tested no-look-ahead,
  prefix parity, stop-first ambiguity, gap fills, cost monotonicity.
- **No arbitrary AI-generated BUY/SELL probabilities** — asserted in
  tests; WAIT remains a valid result everywhere.

## 5. Section 4 — portfolio and risk mathematics

- **Instrument-aware currency exposure** (`currency_exposure`): FX pairs
  decomposed into base/quote legs (long EURUSD 1 lot = +100 000 EUR /
  −108 500 USD; short mirrored); non-FX instruments contribute their
  quote leg (XAUUSD carries its XAU base leg; US30 quote only).
  Aggregation per currency in NATIVE units — currencies never summed
  across; optional caller-supplied per-currency rates produce the
  account-currency view (labelled; missing rates listed, never defaulted).
- **Labelled correlations** (`CorrelationInput`): source/window/method
  REQUIRED per pair; `aggregate_risk_labelled` computes the
  variance-style aggregate, lists used pairs with labels, lists pairs
  defaulted to zero, rejects self-correlations; `portfolio.analyze`
  accepts only labelled inputs (unlabelled → precise 422). No
  fabricated correlation values anywhere.
- **Deterministic risk-summary schema** (`risk-summary/1.0`,
  `risk_summary()`): exposure, currency exposure, risk, margin, daily
  loss, drawdown, flags + consumer note — for Lin's Risk Guardian /
  Eurelia's server-side risk enforcement to render or forward;
  **analysis only — order gating never duplicated**.
- **Cross-checks across EURUSD, USDJPY, GBPJPY, XAUUSD, US30** (24 tests):
  hand-computed pip/tick values per lot ($10, 0.645161..., 1.2258064...,
  $10, $1), long/short risk SYMMETRY with mirrored stops, margin =
  notional/leverage, lot-grid snap-down (never up), min-volume
  enforcement, sizing round trips on the lot grid, incomplete specs
  rejected with reasons.

## 6. Section 5 — strategy agent and tool execution

- **`research.strategy` workflow** (new, `strategy-research-v1`):
  data quality FIRST (volume-dependent candidates excluded when volume
  is invalid) → regime (`ta.structure`) → candidates from each catalog
  definition's own `regime_fit` (never invented) → quick-backtest
  evidence per candidate → verdict: setups (≥ min trades AND positive
  expectancy) or **WAIT with the precise reason**. Every step carries
  `trace_id` + the producing tool for MORGÆN provenance; no order
  fields; sizing is a separate deterministic stage.
- **Tool-selection contract** (`docs/agent-tool-selection.md`): one tool
  family per question type (table), never all 33; tool descriptions
  upgraded to full contracts (inputs, units, supported assets/timeframes,
  assumptions, error conditions) for `risk.sizing`, `ta.ohlcv`,
  `ta.structure`, `strategy.evaluate`, `backtest.run` (+ all new research
  tools); description-contract assertions in tests.
- **Anti-bypass proven by integration tests**: agent-executor whitelist
  (422 with available list for out-of-whitelist tools), unauthenticated
  401, nested file-tool permission enforcement with the caller's
  principal (403 without `files:read` — also in §2), malformed sizing
  inputs (negative equity, zero stop distance, contradictory specs,
  infeasible budget) all 422 — including a fix so infeasible sizing now
  reports the **minimum viable risk budget** in the error details (the
  docstring's promise is finally kept).
- Model outputs are hypotheses; all exact values come from deterministic
  tools (encoded in the workflow contracts and asserted in tests).

---

## 7. Honest classification of every capability

| Capability | Classification |
|---|---|
| `research.chart` pipeline | implemented + tested through the pinned file contract with genuine PNG/JPEG + real OCR; not live-tested against Lin's real tool instance (his branch is not merged — parallel work) |
| File-contract fixtures in tests | test doubles implementing the pinned published contract with REAL OCR; clearly named |
| Vision-model observations | consumed only (his tool's seam); unavailable path disclosed; never faked |
| `documents.research` adapter | implemented + tested with real PDF/XLSX/TXT/CSV/DOCX bytes through real pypdf/openpyxl/python-docx extraction |
| Formula verification engine | implemented + tested (deterministic parse/bind/evaluate; authority cross-check); no symbolic proof of document formulae beyond computability and authority matches |
| `research.strategies` report | implemented + tested (fixtures; regime-labelled OOS; no-ranking-below-minimum) |
| Strategy review | evidence-pinned across six synthetic regime fixtures; fixtures state exactly what they represent; not live-market evidence |
| Currency exposure / labelled correlations / risk-summary | implemented + tested (hand-computed cross-class values incl. GBPJPY) |
| `research.strategy` workflow | implemented + tested (WAIT first-class; trace ids) |
| Live market data in any test | not used (deterministic fixtures; live-provider behaviour is Eurelia's seam) |
| Order execution from screenshots/documents | not implemented — by design, never (asserted in tests) |
| OHLC from pixels | not implemented — by design, never |
| AI-generated BUY/SELL probabilities | not implemented — forbidden; calibration prerequisites pinned in docs |

## 8. Stubs / TODOs / placeholders / mocks inventory

`grep TODO|FIXME|XXX` over `src/`: **0 hits**. No production stubs, no
fake success, no fabricated data. Test doubles (tests only, clearly
named): `tests/_lin_file_contract.py` — `LinFileImageAnalyzeContractFixture`,
`LinFileListContractFixture`, `LinPdfExtractContractFixture`,
`LinDocumentExtractContractFixture` over `ContractFixtureFileStore`
(contract fixtures with real extraction libraries; the vision-model
canned responses are the only stubbed seam, named `vision_responses`/
`fixture-vision-double`), monkeypatched permission resolver
(`grant_files_read`) and availability seams in chart/dataset tests.
Pre-existing frontend `vi.mock` in `App.test.tsx` untouched.

**Test-stability note (commit 6):** the pre-existing worker
retry/dead-letter test could flake under full-suite load (50ms backoff
window vs loaded-machine assertion time). Root-caused and fixed by
widening that test's window to 2s (it fast-forwards time explicitly, so
runtime/semantics are unchanged); two consecutive full-suite runs green
after the fix.

## 9. Files (this mission)

New: `trading/document_adapter.py`, `trading/formula.py`,
`tools/builtin/trading/research_tools.py`, `docs/chart-research-workflow.md`,
`docs/strategy-review-m05.md`, `docs/m05-strategy-evidence.json`,
`docs/agent-tool-selection.md`, `scripts/m05_strategy_evidence.py`,
`tests/_lin_file_contract.py`, `tests/test_chart_research_workflow.py`,
`tests/test_document_research.py`, `tests/test_strategy_robustness_m05.py`,
`tests/test_portfolio_risk_m05.py`, `tests/test_agent_execution_m05.py`,
this report.
Modified: `trading/document_evidence.py`, `trading/portfolio.py`,
`trading/risk/sizing.py`, `tools/builtin/trading/portfolio_tools.py`,
`tools/builtin/trading/math_tools.py`, `tools/builtin/trading/ta_tools.py`,
`tools/builtin/trading/strategy_tools.py`,
`tools/builtin/trading/__init__.py`, `agents/zhimski.py`,
`tests/test_mission_worker.py`, `tests/test_document_evidence.py`.

## 10. Limitations (stated plainly)

- The integrated build (with Lin's real file tools) is not exercised here:
  parallel-work rules forbid merging his moving branch. Consumption is by
  pinned contract + registry lookup; compatibility will be proven at the
  platform integration checkpoint with contract tests against his real
  implementation.
- Vision-model observation content is exercised through canned responses
  (the vision provider is Lin's seam; unavailable path is the tested
  default). OCR is real (pytesseract + tesseract 5.5.0) on real rendered
  images.
- The strategy-review evidence is synthetic-fixture evidence; the
  fixtures state exactly what they represent and none claim live-market
  representativeness. Robust-report rankings are descriptive only.
- The formula engine verifies parseability, bindings and authority
  matches — it does not (and does not claim to) prove document formulae
  semantically true.
- `files:read` is granted in tests through a clearly-named resolver seam
  because my branch's Permission enum predates Lin's member; the pinned
  value is used and an additive note is published.

**Handoff:** branch `agent/zhimski-intelligence` pushed; remote HEAD SHA
verified equal to local HEAD via `git ls-remote`; working tree clean;
`main` untouched; no peer branch merged.
