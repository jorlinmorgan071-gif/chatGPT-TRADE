"""Technical analysis: OHLCV validation, indicators, market structure,
Fibonacci levels.

Precision policy (documented deviation): TA computations use binary
floats — smoothed averages, standard deviations and percentiles are standard
numerical analysis and are NOT boundary money values. Money-critical
arithmetic (sizing, P&L, costs) stays on ``Decimal`` in ``trade_math``.

Every public result carries its observation window, parameters and
limitations so downstream consumers cannot present partial evidence as
complete measurements.
"""
