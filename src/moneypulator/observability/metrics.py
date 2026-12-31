"""Structured process metrics (Mission 05 §5): provider latency and
outcomes, model selection, tool failures and worker lag.

Design constraints, deliberately:

- COUNTS AND TIMINGS ONLY - never user content, file content, prompts
  or secrets. A metric value is a number; a label is a tool name, model
  id or status string drawn from a fixed platform vocabulary.
- Thread-safe: the API server runs sync handlers in a threadpool and
  specialists run in parallel, so every mutation takes the lock.
- Bounded memory: latency observations keep a fixed-size ring plus
  running aggregates, not an unbounded history.
- Process-local: the API server and the mission worker are separate
  processes; each reports its own snapshot (documented in the runbook).

Exposure: GET /api/v1/telemetry/metrics (operator, TOOLS_READ).
"""

from __future__ import annotations

import threading
import time
from collections import deque
from typing import Any

#: Latency samples kept per series (ring buffer size).
_MAX_SAMPLES = 128


class _LatencySeries:
    __slots__ = ("count", "sum", "max", "min", "samples")

    def __init__(self) -> None:
        self.count = 0
        self.sum = 0.0
        self.max: float = 0.0
        self.min: float = 0.0
        self.samples: deque[float] = deque(maxlen=_MAX_SAMPLES)

    def add(self, value: float) -> None:
        self.count += 1
        self.sum += value
        if value > self.max:
            self.max = value
        self.min = value if self.count == 1 else min(self.min, value)
        self.samples.append(value)

    def view(self) -> dict[str, Any]:
        return {
            "count": self.count,
            "avg": round(self.sum / self.count, 2) if self.count else 0.0,
            "max": self.max,
            "min": self.min,
            "recent": list(self.samples)[-16:],
        }


class MetricsRegistry:
    """Thread-safe counters + latency series with bounded memory."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counters: dict[tuple[str, str, str], int] = {}
        self._latency: dict[tuple[str, str, str], _LatencySeries] = {}
        self._gauges: dict[str, float] = {}

    # ------------------------------------------------------------------ #
    # Recording
    # ------------------------------------------------------------------ #

    def incr(self, namespace: str, name: str, label: str = "") -> None:
        with self._lock:
            key = (namespace, name, label)
            self._counters[key] = self._counters.get(key, 0) + 1

    def observe_latency(
        self, namespace: str, name: str, value: float, label: str = ""
    ) -> None:
        with self._lock:
            series = self._latency.setdefault(
                (namespace, name, label), _LatencySeries()
            )
            series.add(value)

    def set_gauge(self, name: str, value: float) -> None:
        with self._lock:
            self._gauges[name] = value

    # ------------------------------------------------------------------ #
    # Platform-specific notes (fixed vocabulary labels only)
    # ------------------------------------------------------------------ #

    def note_provider_attempt(
        self, *, model_id: str, status: str, latency_ms: float | None,
        error_code: str | None,
    ) -> None:
        """One routing attempt outcome (status: selected|succeeded|failed)."""
        self.incr("ai", "provider_attempts", model_id)
        self.incr("ai", f"provider_{status}", model_id)
        if error_code:
            self.incr("ai", "provider_errors", f"{model_id}:{error_code}")
        if latency_ms is not None:
            self.observe_latency("ai", "provider_latency_ms", latency_ms, model_id)

    def note_model_selection(self, model_id: str) -> None:
        self.incr("ai", "model_selections", model_id)

    def note_tool_execution(self, *, tool: str, status: str) -> None:
        self.incr("tools", "executions", tool)
        if status != "succeeded":
            self.incr("tools", "failures", f"{tool}:{status}")

    def note_worker_poll(
        self, *, queue_depth_by_status: dict[str, int],
        oldest_pending_age_s: float | None,
    ) -> None:
        self.incr("worker", "polls", "")
        for status, depth in queue_depth_by_status.items():
            self.set_gauge(f"worker_queue_depth_{status}", float(depth))
        if oldest_pending_age_s is not None:
            self.set_gauge("worker_oldest_pending_age_s", oldest_pending_age_s)

    # ------------------------------------------------------------------ #
    # Snapshot
    # ------------------------------------------------------------------ #

    def snapshot(self) -> dict[str, Any]:
        """Flat, JSON-safe view (counts + timings only - see module doc)."""
        with self._lock:
            counters: dict[str, dict[str, dict[str, int]]] = {}
            for (ns, name, label), value in sorted(self._counters.items()):
                counters.setdefault(ns, {}).setdefault(
                    name, {}
                )[label or "_"] = value
            latency: dict[str, dict[str, dict[str, Any]]] = {}
            for (ns, name, label), series in sorted(self._latency.items()):
                latency.setdefault(ns, {}).setdefault(
                    name, {}
                )[label or "_"] = series.view()
            return {
                "counters": counters,
                "latency": latency,
                "gauges": dict(sorted(self._gauges.items())),
                "collected_at": time.time(),
            }


#: Process-wide registry (API server and worker each get their own).
METRICS = MetricsRegistry()
