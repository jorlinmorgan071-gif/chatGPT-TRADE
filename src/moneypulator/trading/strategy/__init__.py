"""Strategy framework: versioned definitions, evidence-aware evaluation.

Every evaluation returns a structured Decision that separates observed
facts, deterministic calculations, strategy interpretations, hypotheses,
conflicting evidence and missing inputs — so downstream consumers (AI, UI)
cannot present a hypothesis as a measured fact. Outcomes are BUY, SELL or
WAIT; WAIT is a first-class result (conflicting evidence, missing data,
regime mismatch or abnormal conditions), never a failure.
"""
