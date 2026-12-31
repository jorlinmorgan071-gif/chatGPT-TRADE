"""Unified integration harness, pytest form (Mission 06).

Runs scripts/integration_harness.py against a fresh real candidate
(real migrations, real auth, real tools, real file bytes) and asserts
every check passed or was honestly absent. This is the CRITICAL
integration suite the directive requires to pass TWICE consecutively:

    python -m pytest tests/test_integration_harness.py -q
    python -m pytest tests/test_integration_harness.py -q

Deterministic: no live external provider is called.
"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.harness


class TestIntegrationHarness:
    def test_full_harness_passes(self):
        from scripts.integration_harness import run_harness

        report = run_harness()
        failed = [
            r for r in report["checks"] if r["status"] == "fail"
        ]
        assert not failed, f"harness failures: {failed}"
        absent = [
            r for r in report["checks"] if r["status"] == "absent"
        ]
        # Absent surfaces are permitted only with an honest reason.
        for entry in absent:
            assert entry["detail"], (
                f"absent check {entry['check']} must record WHY it is absent"
            )
        assert report["summary"]["passed"] >= 16, (
            "the harness must exercise the full scenario set"
        )

    def test_harness_reports_component_identity(self):
        from scripts.integration_harness import run_harness

        report = run_harness()
        identity = report["identity"]
        assert identity["component"] == "moneypulator-backend"
        assert identity["commit"] and len(identity["commit"]) >= 40
        assert identity["branch"]
        assert identity["dependency_versions"]["fastapi"]
        assert "peer branches are NOT part of this component" in (
            identity["note"]
        )

    def test_harness_is_reproducible(self):
        """Two consecutive runs agree on every check outcome."""
        from scripts.integration_harness import run_harness

        first = run_harness()
        second = run_harness()
        assert first["summary"] == second["summary"]
        assert [c["status"] for c in first["checks"]] == [
            c["status"] for c in second["checks"]
        ]
