"""Durable async mission worker (Mission 03).

Packages:
- ``queue``: database-backed job queue semantics (idempotent enqueue,
  exactly-once claim, lease heartbeat, crash recovery, bounded retries,
  dead-letter).
- ``runner``: the worker process (poll loop, graceful shutdown, CLI
  entry ``python -m moneypulator.worker`` / ``moneypulator-worker``).
"""
