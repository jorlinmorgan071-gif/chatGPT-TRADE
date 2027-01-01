"""Peer-contract compatibility checks (Mission 07 §3).

Two layers, per the integration-manifest design:

- RECORDED-layer verification (always runs, even in single-branch CI):
  the manifest's recorded interlock expectations are asserted against
  MY live implementation - every field MORGÆN consumes from my
  contracts must exist in my real schema/model/registry output; the
  consent interlock (research.chart vision_consent default == my
  vision default == false); file_id bounds; demo mission config; the
  F1 evidence-naming finding must stay accurately recorded (both
  producers emit observed_facts; the consumer key is the outlier).
- Peer-source verification (runs when peer refs are present; skips
  with a reason otherwise): recorded peer SHAs == actual remote refs;
  the peer facts (tool names, SSE v1.2 flags, consent alignment) are
  re-inspected read-only from source at the recorded SHA.

No peer branch is merged or modified anywhere in this suite.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
MANIFEST_PATH = ROOT / "docs" / "schemas" / "integration-manifest.json"
PEER_BRANCHES = [
    "agent/zhimski-intelligence",
    "agent/eurelia-market",
    "agent/morgaen-experience",
]


@pytest.fixture(scope="module")
def manifest() -> dict:
    return json.loads(MANIFEST_PATH.read_text())


def _peer_refs_available() -> bool:
    try:
        for branch in PEER_BRANCHES:
            subprocess.run(  # noqa: S603, S607 - fixed args, presence probe
                ["git", "rev-parse", "--verify", "--quiet", f"origin/{branch}"],
                capture_output=True, check=True, cwd=ROOT,
            )
        return True
    except subprocess.CalledProcessError:
        return False


def _git_show(ref: str, path: str) -> str | None:
    try:
        proc = subprocess.run(  # noqa: S603 - fixed binary, read-only
            ["git", "show", f"{ref}:{path}"],
            capture_output=True, text=True, check=True, cwd=ROOT,
        )
        return proc.stdout
    except subprocess.CalledProcessError:
        return None


# --------------------------------------------------------------------------- #
# Recorded layer vs MY live implementation (always runs)
# --------------------------------------------------------------------------- #


class TestManifestStructure:
    def test_every_surface_has_status_from_vocabulary(self, manifest):
        allowed = {
            "implemented", "absent_on_this_component", "absent",
            "unavailable", "unconfigured", "unverified",
        }
        for name, surface in manifest["surfaces"].items():
            assert surface["status"] in allowed, (
                f"{name}: status '{surface['status']}' not in the vocabulary"
            )
            assert surface["owner"], f"{name}: owner required"
            assert surface["evidence_class"] in manifest[
                "evidence_class_vocabulary"
            ], f"{name}: evidence_class must be classified"

    def test_component_layer_was_refreshed(self, manifest):
        component = manifest["component"]
        assert component["commit"] != "REGENERATED_BY_SCRIPT"
        assert component["migration_heads"] == [component["single_intended_head"]]

    def test_findings_record_owner_and_resolution(self, manifest):
        for finding in manifest["findings"]:
            assert finding["owner"]
            assert finding["status"]
            assert finding["expected_compatible_contract"]
            assert finding["resolution"]


class TestAIContractCompatibility:
    """Every field MORGÆN consumes from MY contracts exists in my real
    implementation - asserted against the live schema/model/registry,
    not against prose."""

    def test_agent_turn_response_fields_exist_in_openapi(self, manifest):
        import tempfile

        from moneypulator.app import create_app
        from moneypulator.config import Settings

        with tempfile.TemporaryDirectory() as tmp:
            app = create_app(Settings(
                _env_file=None, environment="test",
                database_url=f"sqlite:///{tmp}/compat.db",
                secret_key="compat-check-not-a-real-secret",
                run_migrations=True, log_level="error",
            ))
            schema = app.openapi()["components"]["schemas"]["AgentTurnResponse"]
        expected = manifest["surfaces"]["ai_agent_turn"]["interlocks"][
            "response_fields_consumed_by_morgaen"
        ]
        missing = [f for f in expected if f not in schema["properties"]]
        assert not missing, f"MORGÆN consumes fields my schema lacks: {missing}"

    def test_provenance_fields_exist_in_my_model(self, manifest):
        from moneypulator.db.models import AITurn

        expected = manifest["surfaces"]["ai_provenance"]["interlocks"][
            "fields_consumed_by_morgaen"
        ]
        columns = {c.name for c in AITurn.__table__.columns}
        missing = [f for f in expected if f not in columns]
        assert not missing, f"MORGÆN consumes AITurn fields I lack: {missing}"

    def test_roster_fields_exist_in_live_router_view(
        self, manifest, client, alice
    ):
        from .conftest import auth

        expected = manifest["surfaces"]["model_roster"]["interlocks"][
            "fields_consumed_by_morgaen"
        ]
        models = client.get(
            "/api/v1/ai/models", headers=auth(alice)
        ).json()
        assert models, "roster must not be empty"
        missing = [f for f in expected if f not in models[0]]
        assert not missing, f"MORGÆN consumes roster fields I lack: {missing}"


class TestConsentInterlock:
    """The consent chain: Zhimski's research.chart (consumer of my file
    intake) declares vision_consent default false, aligned to MY
    contract - and my live registry actually defaults false."""

    def test_my_vision_default_is_false(self, client):
        image = client.app.state.tools.get("file.image.analyze")
        schema = image.input_model.model_json_schema()
        assert schema["properties"]["vision"]["default"] is False

    def test_manifest_records_the_aligned_defaults(self, manifest):
        interlock = manifest["surfaces"]["research_chart"]["interlocks"]
        assert interlock["vision_consent_default_expected"] is False
        assert interlock["lin_vision_default_actual"] is False

    def test_file_id_shape_fits_consumer_bounds(self, manifest):
        """My file ids (fil_ + 22 hex) satisfy research.chart's declared
        file_id bounds (min 4, max 44) - the intake interlock."""
        import re

        from moneypulator.common import new_id

        sample = new_id("fil")
        assert re.fullmatch(r"fil_[0-9a-f]{24}", sample), sample
        bounds = manifest["surfaces"]["research_chart"]["interlocks"][
            "file_id_bounds"
        ]
        assert 4 <= len(sample) <= 44, f"bounds say {bounds}, got {len(sample)}"


class TestDemoMissionConfigCompatibility:
    def test_recorded_required_fields_match_live_schema(
        self, manifest, client
    ):
        tool = client.app.state.tools.get("demo.mission.create")
        schema = tool.input_model.model_json_schema()
        recorded = manifest["surfaces"]["demo_mission_config"]["interlocks"][
            "required_input_fields_recorded"
        ]
        assert sorted(schema.get("required", [])) == sorted(recorded)


class TestFindingF1:
    """The evidence-naming mismatch must stay accurately recorded: BOTH
    producers emit observed_facts; the consumer's 'observed' key is the
    outlier. My live evidence model proves the producer side."""

    def test_my_evidence_fields_match_the_manifest(self, manifest):
        from moneypulator.agents.ai_runtime import SpecialistEvidence

        recorded = manifest["surfaces"]["ai_agent_turn"]["interlocks"][
            "evidence_fields_emitted_by_lin"
        ]
        live = set(SpecialistEvidence.model_fields)
        assert live == set(recorded), (
            f"evidence contract drifted: live={sorted(live)} "
            f"recorded={sorted(recorded)}"
        )
        assert "observed_facts" in live, (
            "both producers agree on observed_facts - the F1 finding "
            "depends on this"
        )

    def test_finding_names_the_outlier_not_the_producers(self, manifest):
        """Historical record: the finding preserved the accurate defect
        description and is now RESOLVED-BY-PEER with evidence."""
        finding = next(
            f for f in manifest["findings"]
            if f["id"] == "F1-evidence-field-naming"
        )
        assert finding["owner"] == "agent/morgaen-experience"
        assert "'observed' key matches NEITHER producer" in finding["description"]
        assert finding["status"] == "resolved-by-peer"
        assert "810e616" in finding["resolution_evidence"]

    def test_f2_market_runner_head_assertion_resolved_by_peer(
        self, manifest
    ):
        """F2 (Mission 10): Eurelia's market regression runner replaced
        the exact-head assertion with graph-aware ANCESTRY validation.
        The resolution must be pinned with her evidence commit, and the
        fix must be described as ancestry (never a weakening)."""
        finding = next(
            f for f in manifest["findings"]
            if f["id"] == "F2-market-runner-head-assertion"
        )
        assert finding["status"] == "resolved-by-peer"
        evidence = finding["resolution_evidence"]
        assert "b37b6b0" in evidence, (
            "her resolution commit must be pinned (full-SHA evidence)"
        )
        assert "ancestry" in evidence.lower()
        # The fix must NOT be described as a removal/weakening:
        assert "weaken" not in evidence.lower()
        assert "remov" not in evidence.lower()

    def test_f2_fix_is_pinned_at_the_peer_tip(self, manifest):
        """Executable read-only pin: at her RECORDED tip, the runner
        actually implements ancestry validation (the source contains
        the ancestry function and no exact-head equality assertion)."""
        import subprocess as sp

        peer_sha = manifest["peers"]["agent/eurelia-market"]["sha"]
        available = sp.run(  # noqa: S603 - fixed args, read-only
            ["git", "rev-parse", "--verify", "--quiet",
             f"{peer_sha}^{{commit}}"],
            capture_output=True, cwd=str(ROOT),
        ).returncode == 0
        if not available:
            pytest.skip("eurelia tip not present (single-branch CI)")
        source = sp.run(  # noqa: S603 - fixed args, read-only
            ["git", "show", f"{peer_sha}:scripts/market_regression.py"],
            capture_output=True, text=True, check=True, cwd=str(ROOT),
        ).stdout
        assert "def validate_alembic_ancestry" in source, (
            "her recorded tip must carry the ancestry validation"
        )
        assert "multiple effective heads" in source, (
            "multiple-head refusal must be implemented"
        )
        assert '!= REQUIRED_HEAD' not in source, (
            "the exact-head equality assertion must be GONE"
        )
        # and the five mandatory test scenarios exist in her suite:
        tests = sp.run(  # noqa: S603 - fixed args, read-only
            ["git", "show",
             f"{peer_sha}:tests/test_market_regression_runner.py"],
            capture_output=True, text=True, check=True, cwd=str(ROOT),
        ).stdout
        for scenario in (
            "pre_m09_head_rejected", "accepted", "unrelated_branch_rejected",
            "multiple_heads_rejected", "drift_rejected",
        ):
            assert scenario in tests, (
                f"mandatory F2 test scenario missing: {scenario}"
            )


# --------------------------------------------------------------------------- #
# Peer-source verification (conditional on refs being present)
# --------------------------------------------------------------------------- #


@pytest.mark.skipif(
    not _peer_refs_available(),
    reason="peer branch refs not present in this checkout (single-branch CI)",
)
class TestPeerSourceVerification:
    def test_recorded_peer_shas_match_remote_refs(self, manifest):
        for branch in PEER_BRANCHES:
            proc = subprocess.run(  # noqa: S603 - fixed args, read-only
                ["git", "rev-parse", f"origin/{branch}"],
                capture_output=True, text=True, check=True, cwd=ROOT,
            )
            assert proc.stdout.strip() == manifest["peers"][branch]["sha"], (
                f"{branch} drifted from the recorded SHA - update the "
                "manifest deliberately (scripts/export_manifest.py exits 1)"
            )

    def test_zhimski_research_tools_at_recorded_sha(self, manifest):
        sha = manifest["peers"]["agent/zhimski-intelligence"]["sha"]
        source = _git_show(sha, "src/moneypulator/tools/builtin/trading/"
                                "research_tools.py")
        assert source and 'name = "research.chart"' in source
        assert 'name = "documents.research"' in source
        assert "vision_consent" in source and "Default" in source
        assert "false" in source.split("vision_consent")[1][:400], (
            "research.chart vision_consent must default false"
        )

    def test_zhimski_dataset_and_verify_tools_at_recorded_sha(self, manifest):
        sha = manifest["peers"]["agent/zhimski-intelligence"]["sha"]
        source = _git_show(
            sha, "src/moneypulator/tools/builtin/trading/dataset_tools.py"
        )
        assert source
        for tool in ("dataset.csv", "dataset.xlsx", "documents.verify"):
            assert f'name = "{tool}"' in source

    def test_eurelia_sse_v12_facts_at_recorded_sha(self, manifest):
        sha = manifest["peers"]["agent/eurelia-market"]["sha"]
        source = _git_show(sha, "src/moneypulator/api/routes/market_stream.py")
        assert source
        assert '"schema_version": 2' in source, (
            "machine schema_version must stay 2 (human contract v1.2)"
        )
        assert '"true" if manager.health.connected else "false"' in source, (
            "v1.2: connected flag emitted lowercase"
        )

    def test_morgaen_consumes_my_ai_contracts_at_recorded_sha(self, manifest):
        sha = manifest["peers"]["agent/morgaen-experience"]["sha"]
        source = _git_show(sha, "frontend/src/api/ai.ts")
        assert source
        for route in ("/ai/models", "/ai/turns", "agent-turn"):
            assert route in source
        # B8 RESOLVED BY PEER (verified at his recorded SHA): the
        # consumer now uses the CANONICAL producer keys.
        assert "observed_facts?: string[]" in source, (
            "the consumer must use the canonical observed_facts key"
        )
        assert "deterministic_calculations?: string[]" in source
        assert "observed?: string[]" not in source, (
            "the old outlier key must not return"
        )
