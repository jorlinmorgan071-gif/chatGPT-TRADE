"""Backtesting: time-ordered, look-ahead-free execution simulation.

Execution assumptions (documented, enforced and tested):
- decisions at bar i close use ONLY candles[:i+1];
- fills happen at the NEXT bar's open (never the decision bar's close);
- every fill pays the adverse half-spread plus slippage;
- intrabar stop/target use the bar's high/low; when both are touched the
  STOP is assumed hit first (pessimistic);
- a bar that OPENS beyond stop/target fills at that open (gap honesty);
- volume is snapped DOWN to the instrument grid; infeasible risk budgets
  produce REJECTED orders, not silently skipped entries;
- financing (swap) accrues per bar held.
"""
