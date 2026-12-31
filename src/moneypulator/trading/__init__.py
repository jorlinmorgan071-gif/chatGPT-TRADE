"""Trading domain: quantitative engines, broker seam, risk enforcement and
the demo-trading lifecycle.

Zhimski trading intelligence: deterministic mathematics, technical
analysis, strategy evaluation and backtesting.

Layering contract:

- ``instruments``/``units``/``trade_math``/``stats``/``montecarlo``/``risk``
  are pure, dependency-light computation engines. They never fabricate data,
  never guess missing contract metadata or conversion rates, and raise typed
  platform errors (``InvalidInputError``) for invalid inputs.
- ``ta``, ``strategy`` and ``backtest`` build on those engines and are
  exposed to callers exclusively through registered platform tools (see
  ``tools/builtin/trading/``), which add validation, permissions,
  timeouts, execution recording and events.

Eurelia market and demo-trading infrastructure:

- ``accounts``/``orders``/``broker``/``missions``/``alerts`` implement demo
  accounts, the order lifecycle, the broker adapter seam, persistent demo
  missions and observation-based alerts. ``risk_guardian`` enforces
  server-side risk limits on every order submission (409 + event +
  notification on breach). No production broker driver ships by default:
  the seam honestly reports unconfigured until a verified adapter exists.

Precision policy: money, price and volume arithmetic uses ``Decimal``
(pydantic coerces JSON floats through their shortest string form, so
``0.1 + 0.2 == 0.3`` holds exactly). Statistical aggregates (means,
variances, Sharpe/Sortino, correlations) intentionally use binary floats,
the standard for such measures; they never re-enter money arithmetic.
"""
