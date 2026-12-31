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

    def test_capability_report_is_exact(self):
        """Mission 07: the harness emits the exact source SHAs,
        migration head count, registered tools, permission map and
        provider capabilities - from the live candidate, never assumed."""
        from scripts.integration_harness import run_harness

        report = run_harness()
        caps = report["capabilities"]
        # migration heads: exactly the one intended head
        assert caps["migration_head_count"] == 1
        assert caps["migration_heads"] == ["a7c94e2bd301"]
        # registered tools with a full permission map
        assert caps["registered_tools"] == 51
        assert len(caps["permission_map"]) == caps["registered_tools"]
        assert all(
            isinstance(perms, list)
            for perms in caps["permission_map"].values()
        )
        # provider capabilities: five-state roster view, free-only
        assert caps["provider_states"], "roster must be reported"
        for model in caps["provider_states"]:
            assert model["free_tier"] is True
            assert model["governance_state"] in (
                "reachable", "degraded", "unconfigured", "unavailable"
            )
            assert isinstance(model["verified_free"], bool)
        # frontend present (this candidate carries it) with opt-in gates
        assert caps["frontend"]["present"] is True
        assert "opt-in" in caps["frontend"]["gates"].lower()
        # e2e present on this candidate, still opt-in
        assert caps["e2e"]["present"] is True
        assert "NOT run" in caps["e2e"]["note"]
        # live providers explicitly opt-in and NEVER substituted
        assert "OPT-IN, NOT RUN" in caps["live_provider_checks"]
        assert "never" in caps["live_provider_checks"].lower()

    def test_harness_accepts_explicit_candidate(self, tmp_path):
        """--candidate: the harness runs against an explicit checkout -
        here the same repo via an absolute path (identity must match)."""
        from pathlib import Path

        root = Path(__file__).resolve().parents[1]
        from scripts.integration_harness import run_harness

        direct = run_harness(root)
        assert direct["identity"]["component"] == "moneypulator-backend"
        assert direct["summary"]["failed"] == 0

    def test_harness_is_reproducible(self):
        """Two consecutive runs agree on every check outcome."""
        from scripts.integration_harness import run_harness

        first = run_harness()
        second = run_harness()
        assert first["summary"] == second["summary"]
        assert [c["status"] for c in first["checks"]] == [
            c["status"] for c in second["checks"]
        ]
