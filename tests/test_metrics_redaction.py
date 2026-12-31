"""Structured metrics and log redaction (Mission 05 §5).

- GET /api/v1/telemetry/metrics: provider latency/outcomes, model
  selections, tool failures - counts and timings only.
- Redaction: file CONTENT never appears in logs, even when extraction
  fails; metrics never carry user content.
"""

from __future__ import annotations

import logging


class TestMetricsRegistry:
    def test_counter_and_latency_aggregation(self):
        from moneypulator.observability.metrics import MetricsRegistry

        metrics = MetricsRegistry()
        metrics.incr("ai", "provider_attempts", "m1")
        metrics.incr("ai", "provider_attempts", "m1")
        metrics.incr("ai", "provider_failed", "m1")
        metrics.observe_latency("ai", "provider_latency_ms", 100.0, "m1")
        metrics.observe_latency("ai", "provider_latency_ms", 300.0, "m1")

        snapshot = metrics.snapshot()
        counters = snapshot["counters"]["ai"]
        assert counters["provider_attempts"]["m1"] == 2
        assert counters["provider_failed"]["m1"] == 1
        series = snapshot["latency"]["ai"]["provider_latency_ms"]["m1"]
        assert series["count"] == 2
        assert series["avg"] == 200.0
        assert series["max"] == 300.0
        assert series["min"] == 100.0

    def test_gauges_and_worker_notes(self):
        from moneypulator.observability.metrics import MetricsRegistry

        metrics = MetricsRegistry()
        metrics.note_worker_poll(
            queue_depth_by_status={"queued": 3, "running": 1},
            oldest_pending_age_s=12.5,
        )
        snapshot = metrics.snapshot()
        assert snapshot["gauges"]["worker_queue_depth_queued"] == 3.0
        assert snapshot["gauges"]["worker_queue_depth_running"] == 1.0
        assert snapshot["gauges"]["worker_oldest_pending_age_s"] == 12.5
        assert snapshot["counters"]["worker"]["polls"]["_"] == 1

    def test_latency_ring_is_bounded(self):
        from moneypulator.observability.metrics import (
            _MAX_SAMPLES,
            MetricsRegistry,
        )

        metrics = MetricsRegistry()
        for i in range(_MAX_SAMPLES * 3):
            metrics.observe_latency("t", "x", float(i))
        series = metrics.snapshot()["latency"]["t"]["x"]["_"]
        assert series["count"] == _MAX_SAMPLES * 3  # aggregate keeps all
        assert len(series["recent"]) <= _MAX_SAMPLES  # ring is bounded

    def test_endpoint_requires_permission_and_returns_shape(
        self, client, alice
    ):
        from .conftest import auth

        assert client.get("/api/v1/metrics").status_code == 401
        response = client.get(
            "/api/v1/metrics", headers=auth(alice)
        )
        assert response.status_code == 200
        payload = response.json()
        assert "counters" in payload and "latency" in payload
        assert "collected_at" in payload

    def test_real_tool_execution_updates_metrics(self, client, alice):
        from .conftest import auth

        before = client.get(
            "/api/v1/metrics", headers=auth(alice)
        ).json()
        baseline = (
            before["counters"].get("tools", {}).get("executions", {})
            .get("math.evaluate", 0)
        )
        response = client.post(
            "/api/v1/tools/math.evaluate/invoke",
            headers=auth(alice),
            json={"input": {"expression": "1+1"}},
        )
        assert response.status_code == 200
        after = client.get(
            "/api/v1/metrics", headers=auth(alice)
        ).json()
        assert (
            after["counters"]["tools"]["executions"]["math.evaluate"]
            == baseline + 1
        )


class TestLogRedaction:
    def test_file_content_never_reaches_logs(self, client, alice, caplog):
        """A corrupt 'PDF' whose bytes embed a unique marker: extraction
        fails honestly and the marker must not appear in any log line."""
        from .conftest import auth

        marker = "SECRET-MARKER-XY7Q-nothing-should-log-this"
        bogus = b"%PDF-1.4\n" + marker.encode() + b"\n" + b"\x00" * 64
        upload = client.post(
            "/api/v1/files", headers=auth(alice),
            files={"file": ("evil.pdf", bogus)},
        )
        if upload.status_code == 201:
            file_id = upload.json()["file_id"]
            with caplog.at_level(logging.DEBUG, logger="moneypulator"):
                response = client.post(
                    "/api/v1/tools/file.pdf.extract/invoke",
                    headers=auth(alice),
                    json={"input": {"file_id": file_id}},
                )
                assert response.status_code == 422  # honest failure
        assert marker not in caplog.text, (
            "file content leaked into logs"
        )

    def test_metrics_contain_no_user_content(self, client, alice):
        from .conftest import auth

        upload = client.post(
            "/api/v1/files", headers=auth(alice),
            files={"file": ("private.txt", b"TOPSECRET-PAYLOAD-123")},
        )
        assert upload.status_code == 201
        snapshot = client.get(
            "/api/v1/metrics", headers=auth(alice)
        ).json()
        dumped = repr(snapshot)
        assert "TOPSECRET-PAYLOAD-123" not in dumped
        assert "private.txt" not in dumped
