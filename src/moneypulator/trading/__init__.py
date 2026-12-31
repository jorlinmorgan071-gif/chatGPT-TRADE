"""Zhimski trading intelligence: deterministic mathematics, technical
analysis, strategy evaluation and backtesting.

Layering contract:

- ``instruments``/``units``/``trade_math``/``stats``/``montecarlo``/``risk``
  are pure, dependency-light computation engines. They never fabricate data,
  never guess missing contract metadata or conversion rates, and raise typed
  platform errors (``InvalidInputError``) for invalid inputs.
- ``ta``, ``strategy`` and ``backtest`` build on those engines and are
  exposed to callers exclusively through registered platform tools (see
  ``tools/builtin/trading.py``), which add validation, permissions,
  timeouts, execution recording and events.

Precision policy: money, price and volume arithmetic uses ``Decimal``
(pydantic coerces JSON floats through their shortest string form, so
``0.1 + 0.2 == 0.3`` holds exactly). Statistical aggregates (means,
variances, Sharpe/Sortino, correlations) intentionally use binary floats,
the standard for such measures; they never re-enter money arithmetic.
"""
