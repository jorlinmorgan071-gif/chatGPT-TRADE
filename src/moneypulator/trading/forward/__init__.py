"""Forward observation and decision evaluation (Zhimski, Mission 03).

Purpose: measure what strategies ACTUALLY do on data that did not exist when
the decision was made. This is strictly separate from backtesting (in-sample
history) and from paper execution (demo accounts/orders): a forward record is
a pre-registered scenario evaluated later against observations that arrived
after the decision time.

Contracts enforced here:
- decisions are immutable (append-only rows, no mutable status column);
- only observations timestamped AFTER the decision time are used;
- evaluation happens at/after the pre-registered horizon end;
- evaluation is idempotent (unique constraint per decision);
- WAIT is an abstention baseline, never a phantom trade;
- raw hit rates are sample statistics, never calibrated probabilities.
"""
