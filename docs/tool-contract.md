# Tool Interface Contract

Tools are the **only** sanctioned way for agents and workflows to reach
platform internals or the outside world. The registry enforces the same
pipeline for every call — direct handler access is not possible through
the API or the engine.

## Pipeline (in order, every invocation)

1. **Existence** — unknown tool ⇒ `404 not_found`.
2. **Honest status** — the tool's live `status()` must be `operational`;
   otherwise `503 tool_unconfigured` and the attempt is recorded and
   audited. A tool is never invoked and never advertised as operational
   when unavailable.
3. **Permissions** — every permission in `required_permissions` must be
   granted to the calling principal, else `403 forbidden` (+ audit).
4. **Input validation** — payload validated against the tool's Pydantic
   model, else `422 validation_failed` with per-field errors (+ audit).
5. **Execution** — inline for fast tools; under a wall-clock timeout when
   the tool declares `timeout_seconds` (timeout ⇒ recorded `timed_out` +
   `TOOL_EXECUTION_FAILED` event).
6. **Recording** — a `tool_executions` row (input, status, output/error,
   duration, trace/mission ids), `TOOL_EXECUTION_STARTED/COMPLETED/FAILED`
   events, and an audit entry; all joined to the caller's transaction.

## Implementing a tool

```python
from pydantic import BaseModel, Field
from moneypulator.tools.types import Tool, ToolContext, ToolStatus
from moneypulator.errors import InvalidInputError


class RsiInput(BaseModel):
    closes: list[float] = Field(min_length=2, max_length=10_000)
    period: int = Field(default=14, ge=2, le=500)


class RsiTool(Tool[RsiInput]):          # generic => invoke() fully typed
    name = "ta.rsi"                     # required: "<domain>.<action>"
    description = "Relative Strength Index over a close series."
    input_model = RsiInput
    required_permissions = frozenset({"tools:invoke"})
    timeout_seconds = None              # or a number to enforce a timeout
    external = False                    # True marks external dependencies

    def status(self) -> ToolStatus:
        return ToolStatus.OPERATIONAL   # report the TRUE state only

    def invoke(self, payload: RsiInput, ctx: ToolContext) -> dict:
        if len(payload.closes) < payload.period + 1:
            raise InvalidInputError("not enough closes for the period")
        # ... deterministic computation ...
        return {"rsi": value}
```

Registration: `app.state.tools.register(RsiTool())` at wiring time
(built-ins in `tools/builtin/__init__.py`).

Rules:

- **Never fabricate data.** If an external dependency is missing, return
  `ToolStatus.UNCONFIGURED`/`UNAVAILABLE` from `status()` — the registry
  does the rest. Fake success responses are prohibited.
- Raise `AppError` subclasses for expected failures; unexpected exceptions
  are recorded as `failed` and surfaced as `tool_execution_failed`.
- Output must be a JSON-serializable dict.
- Derive identity from `ctx.user_id` — never from the payload.

## Built-in tools

| Tool | Status | Permissions | Notes |
|---|---|---|---|
| `math.evaluate` | operational | `tools:invoke` | Safe evaluator (no eval): `+ - * / % ** ^`, unary ±, `pi/e/tau`, `sqrt/cbrt/ln/log/log2/exp/abs/floor/ceil/round/sin/cos/tan/min/max/pow`, variables. Python-compatible precedence (`-2**2 == -4`). |
| `time.now` | operational | `tools:invoke` | UTC + any IANA timezone. |
| `memory.recall` | operational | `memory:read`, `tools:invoke` | Search the **caller's own** memories. |
| `memory.note` | operational | `memory:write`, `tools:invoke` | Store a memory for the caller. |
| `market.quote` | unconfigured (no provider) / unavailable (no driver) | `market:read` | Provider seam reserved for Eurelia; refuses to serve otherwise. |
| `market.candles` | same | `market:read` | Same policy as `market.quote`. |

### Zhimski trading-intelligence tools (branch `agent/zhimski-intelligence`)

All deterministic and operational; see `docs/trading-intelligence.md` for
formulas, assumptions and limitations. Money math is Decimal-based.

| Tool | Permissions | Notes |
|---|---|---|
| `math.pips` | `tools:invoke` | Pip/tick distance and value; requires full contract metadata. |
| `math.trade` | `tools:invoke` | Single-trade arithmetic: P&L, RR, notional, margin, costs. |
| `math.stats` | `tools:invoke` | Performance statistics; minimum-sample enforced, undefined -> null + reason. |
| `math.montecarlo` | `tools:invoke` | Seeded, reproducible bootstrap; projection, not measurement. |
| `math.kelly` | `tools:invoke` | Capped, labelled assumption-sensitive; never a default sizing input. |
| `risk.sizing` | `tools:invoke` | Volume from equity + risk% + stop distance, snapped DOWN to the lot grid. |
| `ta.ohlcv` | `tools:invoke` | Candle series validation with honest quality issues. |
| `ta.sma` / `ta.ema` / `ta.rsi` / `ta.macd` / `ta.bollinger` / `ta.atr` | `tools:invoke` | Causal indicators over closed candles; warmup values are null. |
| `ta.structure` | `tools:invoke` | Swings, trend, zones, breakout/retest, regimes, optional MTF. |
| `ta.fibonacci` | `tools:invoke` | Retracement/extensions with explicit or auto anchors. |
| `strategy.list` | `tools:invoke` | Versioned catalog descriptors. |
| `strategy.evaluate` | `tools:invoke` | BUY/SELL/WAIT with separated evidence classes. |
| `strategy.register` | `tools:invoke`, `demo:trade` | Persists to the `strategies` table (user-scoped). |
| `backtest.run` | `tools:invoke`, `demo:trade` | No-look-ahead backtest; optional walk-forward, sweep, IS/OOS, persistence. |

## HTTP surface

| Method & path | Permission |
|---|---|
| `GET /api/v1/tools` | `tools:read` — descriptors with honest statuses + JSON schemas |
| `POST /api/v1/tools/{name}/invoke` | `tools:invoke` (+ any tool-specific permissions) |

Example:

```bash
curl -X POST http://127.0.0.1:8000/api/v1/tools/math.evaluate/invoke \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"input": {"expression": "entry * (1 + tp)", "variables": {"entry": 100, "tp": 0.02}}}'
# => {"tool":"math.evaluate","status":"succeeded","output":{"expression":"…","value":102.0}}
```

Unconfigured tool example:

```bash
curl -X POST .../api/v1/tools/market.quote/invoke -d '{"input": {"instrument":"EURUSD"}}'
# => 503 {"error":{"code":"tool_unconfigured",
#         "message":"tool 'market.quote' is not operational (status: unconfigured)",
#         "details":{"tool":"market.quote","status":"unconfigured",
#                     "hint":"configure MONEYPULATOR_MARKET_DATA_PROVIDER"}}}
```
