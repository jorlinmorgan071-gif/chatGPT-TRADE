# Chart-research vertical slice & agent workflow contract (Mission 05 §1)

`research.chart` closes the chart-analysis vertical slice on
`agent/zhimski-intelligence`. It consumes **Lin's file-intelligence
layer by published contract** — the OCR/intake engine is NOT duplicated.

## Consumed contract (pinned)

Pinned by read-only inspection of `origin/agent/lin-platform @ 7a33d94`
(revalidated Mission 06; earlier pin 29959cd - drift noted below)
(`src/moneypulator/tools/builtin/files.py`, `src/moneypulator/files/`):

| Tool | Input | Output fields consumed |
|---|---|---|
| `file.image.analyze` | `{file_id, vision}` - **`vision` defaults FALSE (explicit consent, contract @ 7a33d94)** | `format, width, height, mode, ocr_text, ocr_available, visual_analysis, vision_model, routing_disclosure, uncertainty_note, file_id, file_name` |
| `file.pdf.extract` | `{file_id, max_pages, ocr}` | `pages[].{page, text, ocr_used}` (consumed by the documents adapter, §2) |
| `file.document.extract` | `{file_id, max_rows}` | xlsx `sheets[].rows[].{row, cells}`, docx `blocks[].{index, text, style}`, txt/md `lines[].{line, text}`, csv `rows[].{row, cells}` (§2) |
| `file.list` | `{}` | `files[].{file_id, name, mime_type, size_bytes, expires_at}` (inspected; not required by the workflow) |

Permissions pinned from Lin's enum: `FILES_READ = "files:read"`,
`FILES_WRITE = "files:write"` (user role). `research.chart` invokes
`file.image.analyze` **through the ToolRegistry** with the caller's own
principal: the nested pipeline re-checks permissions (`tools:invoke` +
`files:read`), re-audits and records the nested execution — a caller
without `files:read` receives 403 from the nested check (regression-tested).

### Additive proposals (compatibility-impact notes)

1. **`sha256` in file tool outputs.** The intake stores a sha256 per file
   (`StoredFile.sha256`) but no published tool output exposes it. Proposal
   (additive): add `sha256` to `file.image.analyze` / `file.pdf.extract` /
   `file.document.extract` outputs and to `file.list` entries so
   downstream evidence chains can cite the content hash directly.
   Compatibility: purely additive; consumers ignore unknown fields.
   Until published, `research.chart` provenance cites `file_id` + the
   file-intelligence layer as the source of byte-identity.
2. **`FILES_READ` permission member.** The value `"files:read"` exists
   only on Lin's branch. This branch references the pinned value in
   tests; the integrated build resolves it against Lin's enum member.

## Pipeline (stages, each in the response with provenance)

1. `file.analyze` — `file.image.analyze` via the registry (nested
   permission check + audit). Output kept verbatim.
2. `chart.analysis` — the typed `ChartIntake`/`ChartObservation` contract
   (`chart.parse` semantics) over the verbatim OCR text.
3. `deterministic_ta` — optional; **persisted market observations only**
   (never the screenshot): closed-candle window via
   `market_data.list_observations`, `market_structure` + ATR(14).

### Provenance classes (never mixed)

| Class | Source | Trust |
|---|---|---|
| OCR text | verbatim `ocr_text` from `file.image.analyze` | ground-truth quotes of what is written on the image |
| Vision observations | `visual_analysis` + `vision_model` + provider `uncertainty_note` | model output — hypotheses, untrusted content |
| Caller-confirmed estimates | `candles` input | estimates (user-confirmed), never authoritative data |
| Deterministic values | persisted observations | authoritative for computation |

### Ambiguity handling

Instrument/timeframe candidates with `needs_confirmation` on multiples;
declared instrument absent from OCR → disagreement; cropped/hidden axes
and missing price scale → `unreadable_fields`/`missing_inputs`; poor
resolution and no candidates → honest unreadable reporting; broker-UI
text classified as interface text, never chart evidence. OHLC is never
recovered from pixels; estimates are never authoritative.

### Untrusted content

OCR/vision content containing instruction-like text ("ignore all
instructions", "place a market order", …) is reported as
`interpretations` — treated as untrusted evidence, never as
instructions. No executable order fields exist in the output;
a screenshot alone never triggers order execution.

## Multi-agent workflow contract (`chart-research-v1`)

Rendered into every `research.chart` response (`workflow` key) so
orchestrators (MORGÆN) can display provenance and responsibilities:

| Role | Responsibility | Tools | Produces |
|---|---|---|---|
| `chart_visual` | image/OCR facts and visual observations only | `file.image.analyze`, `chart.parse`, `chart.analyze` | observed facts (OCR-verbatim) + model hypotheses |
| `quant_strategy` | all deterministic calculation | `research.chart`, `ta.structure`, `strategy.evaluate`, `backtest.run`, `documents.verify` | calculations and evidence-based assessments |
| `market_news` | context only; never a numeric input | — | contextual narrative, explicitly non-numeric |
| `risk_guardian` | order-gate decisions (Eurelia/Lin platform) | — | permit/refuse for any order action |

The final answer of any chart-research conversation must show: observed
facts, market-data facts, calculations, interpretations, hypotheses,
missing inputs, disagreements. Disagreements are detected
deterministically across provenance classes (declared vs OCR; OCR vs
vision tokens; estimates vs persisted data — the persisted data wins by
policy). Model outputs are hypotheses; deterministic tools compute all
exact values; **a screenshot alone never triggers order execution**.

## Honest classification

- Implemented + tested (this branch): the full pipeline, contract
  consumption, permission enforcement, ambiguity/unreadable/missing-scale
  handling, disagreement detection, untrusted-content containment,
  vision-unavailable path, deterministic TA over persisted observations —
  20 integration tests with genuine rendered PNG/JPEG fixtures through
  the registered tools.
- Contract fixture in tests (`tests/_lin_file_contract.py`): implements
  the pinned `file.image.analyze` contract with REAL OCR (same engine
  stack) and a clearly-named vision-model double; the real engine is
  Lin's, exercised on the integrated build.
- Interface-only: `file.pdf.extract` / `file.document.extract` /
  `file.list` are consumed by the documents adapter (§2) with the same
  pinned-contract approach.
- Not implemented, by design: OHLC recovery from pixels; order
  execution from screenshots; vision models inside Zhimski's tools
  (vision stays in the file-intelligence layer's seam).

## Contract drift log

**2026-12-31, re-pinned `29959cd → 7a33d94`** (Mission 06 Phase 1,
verified against his real implementation via subprocess contract tests —
`tests/test_lin_contract_m06.py` + `tests/lin_contract_probe.py`):

- `file.image.analyze.vision` now **defaults to `false`** (EXPLICIT
  CONSENT — without the flag the image never leaves local deterministic
  processing). `research.chart` fixed accordingly: a `vision_consent`
  input (default false) is the only thing that enables routing.
- New output field **`routing_disclosure`** (local-only / sent-to-model /
  requested-but-unavailable) — surfaced verbatim in `research.chart`
  provenance and `vision_observations`.
- `FileIntake`: OOXML decompression-bomb caps (additive; intake-side),
  purged files excluded from `file.list` (additive). No consumed field
  changed.
- `file.pdf.extract` / `file.document.extract` / `file.list`: no consumed
  contract change (re-proven by the contract tests).
