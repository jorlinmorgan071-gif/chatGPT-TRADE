"""Blocker register and candidate-aware gates tests (Mission 08 §5).

- the machine-readable blocker register is well-formed and every
  required blocker (B0, B7, R1, R2, strategy_name, observed_facts) is
  present with owner/evidence/severity/acceptance-test/state;
- B7's acceptance test is EXECUTABLE and green on this branch;
- integration_gates is candidate-aware: a valid candidate is
  identified by ONE full SHA; an invalid candidate FAILS CLOSED (no
  gates run, nothing fabricated).
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
REGISTER = ROOT / "docs" / "schemas" / "blocker-register.json"


@pytest.fixture(scope="module")
def register() -> dict:
    return json.loads(REGISTER.read_text())


class TestBlockerRegister:
    REQUIRED_IDS = {"B0", "B7", "B8", "R1", "R2", "R3"}

    def test_every_required_blocker_is_registered(self, register):
        ids = {b["id"] for b in register["blockers"]}
        assert ids >= self.REQUIRED_IDS, (
            f"missing required blockers: {self.REQUIRED_IDS - ids}"
        )

    def test_every_blocker_has_the_required_fields(self, register):
        for blocker in register["blockers"]:
            for field in ("id", "owner", "severity", "state",
                          "evidence", "acceptance_test"):
                assert blocker.get(field), (
                    f"{blocker['id']}: missing {field}"
                )
            assert blocker["state"] in register["vocabulary"], (
                f"{blocker['id']}: state not in vocabulary"
            )

    def test_b7_is_closed_with_reproducible_evidence(self, register):
        b7 = next(b for b in register["blockers"] if b["id"] == "B7")
        assert b7["state"] == "closed-on-lin-branch"
        assert "24.9" in b7["evidence"], (
            "the Eurelia-build reproduction measurement must be recorded"
        )
        assert "TestAdminRevokeUnderStorm" in b7["acceptance_test"]

    def test_b7_acceptance_test_is_green(self):
        """The register's acceptance test is EXECUTABLE and passes."""
        result = subprocess.run(  # noqa: S603 - fixed interpreter
            [sys.executable, "-m", "pytest",
             "tests/test_concurrency.py::TestAdminRevokeUnderStorm", "-q"],
            cwd=str(ROOT), capture_output=True, text=True, timeout=300,
        )
        assert result.returncode == 0, (
            f"B7 acceptance test failed:\n{result.stdout[-400:]}"
        )

    def test_r2_is_proven_with_an_executable_test(self, register):
        r2 = next(b for b in register["blockers"] if b["id"] == "R2")
        assert r2["state"] == "proven-not-a-blocker"
        assert "TestEvidenceHistoricalPersistence" in r2["acceptance_test"]

    def test_r1_is_proposal_only(self, register):
        r1 = next(b for b in register["blockers"] if b["id"] == "R1")
        assert r1["state"] == "proposal-published"
        assert not any(
            (ROOT / "alembic" / "versions").glob("*watchlist*")
        ), "R1: no watchlist migration may exist on this branch"

    def test_canonical_evidence_field_name_is_published(self, register):
        b8 = next(b for b in register["blockers"] if b["id"] == "B8")
        assert "observed_facts is the canonical field" in b8["canonical_rule"]


class TestIntegrationProposal:
    """Mission 09: the integration/mission-09 candidate proposal is
    published, approval-gated and BOUNDARY-ENFORCED - no integration
    branch may exist on the remote, and the proposal's frozen SHAs must
    match the actual remote tips."""

    PROPOSAL = ROOT / "docs" / "integration-branch-proposal.md"

    def test_proposal_exists_and_states_the_approval_gate(self):
        text = self.PROPOSAL.read_text()
        assert "PROPOSAL — AWAITING EXPLICIT OWNER APPROVAL" in text
        assert "integration/mission-09" in text
        # the boundary is explicit in the document itself
        assert "No branch has been created" in text

    #: The proposal pins the Lin BASE (the M08 final) deliberately -
    #: my branch may advance with proposal/docs commits ON TOP, so the
    #: exact-tip freeze applies to the four INPUT refs; my own branch is
    #: instead ancestor-checked (the pinned base must never be rewritten).
    _LIN_BASE = "9cb2e8543f6e8b62066c8102c5670169fdcb0f12"

    def test_proposal_frozen_shas_match_actual_remote_tips(self):
        """The freeze table must equal the real refs for every INPUT
        branch (main + the three peers) - if one moves, this fails and
        the proposal is invalid (the invalidation rule). My own branch
        is checked for history integrity instead: the pinned base must
        remain an ancestor of the current tip (no rebase/rewrite), when
        history is available in this checkout."""
        text = self.PROPOSAL.read_text()
        assert self._LIN_BASE in text, (
            "the proposal must pin the verified Lin integration base"
        )
        proc = subprocess.run(  # noqa: S603 - fixed args, read-only
            ["git", "ls-remote", "origin"],
            capture_output=True, text=True, check=True, cwd=str(ROOT),
        )
        input_refs = (
            "refs/heads/agent/zhimski-intelligence",
            "refs/heads/agent/eurelia-market",
            "refs/heads/agent/morgaen-experience",
            "refs/heads/main",
        )
        for line in proc.stdout.splitlines():
            sha, ref = line.split()
            if ref in input_refs:
                assert sha in text, (
                    f"{ref} tip {sha} missing from the proposal freeze "
                    "table - the proposal is stale/invalid"
                )
            if ref == "refs/heads/agent/lin-platform":
                # History integrity: the pinned base must be an ancestor
                # of the live tip. In a shallow CI checkout the base
                # object may be absent - that is an honest skip of THIS
                # sub-check (the exact-tip checks above still ran).
                have_base = subprocess.run(  # noqa: S603 - fixed args
                    ["git", "rev-parse", "--verify", "--quiet",
                     f"{self._LIN_BASE}^{{commit}}"],
                    capture_output=True, cwd=str(ROOT),
                ).returncode == 0
                if have_base:
                    ancestor = subprocess.run(  # noqa: S603 - fixed args
                        ["git", "merge-base", "--is-ancestor",
                         self._LIN_BASE, sha],
                        cwd=str(ROOT),
                    ).returncode == 0
                    assert ancestor, (
                        f"agent/lin-platform tip {sha} no longer descends "
                        f"from the pinned base {self._LIN_BASE} - history "
                        "was rewritten; the proposal is invalid"
                    )

    def test_no_integration_branch_exists_on_the_remote(self):
        """Hard boundary: until the owner approves, the candidate branch
        must NOT exist. (Read-only ls-remote; creation is forbidden.)"""
        proc = subprocess.run(  # noqa: S603 - fixed args, read-only
            ["git", "ls-remote", "--heads", "origin"],
            capture_output=True, text=True, check=True, cwd=str(ROOT),
        )
        refs = [line.split()[1] for line in proc.stdout.splitlines()]
        assert "refs/heads/integration/mission-09" not in refs, (
            "integration/mission-09 EXISTS on the remote - created "
            "without documented owner approval"
        )
        assert "refs/heads/main" in refs

    def test_proposal_merge_id_matches_the_deterministic_id(self):
        """The proposal's merge revision id must equal the deterministic
        sha256 id for the frozen three heads."""
        from scripts.migration_map import _deterministic_merge_id

        text = self.PROPOSAL.read_text()
        expected = _deterministic_merge_id(
            ["55a0b68f279a", "a7c94e2bd301", "b2d3e4f5a6c7"]
        )
        assert expected in text, (
            f"proposal must name the deterministic merge id {expected}"
        )

    def test_b0_state_is_awaiting_owner_approval(self, register):
        b0 = next(b for b in register["blockers"] if b["id"] == "B0")
        assert b0["state"] == "proposal-published-awaiting-owner-approval"
        assert "integration-branch-proposal.md" in b0["remedy"]

    def test_all_tracked_blockers_resolved_or_design_only(self, register):
        """At the frozen tips, every blocker except B0 is closed or
        design-only - the candidate request is unobstructed."""
        by_id = {b["id"]: b for b in register["blockers"]}
        assert by_id["B7"]["state"] == "closed-on-lin-branch"
        assert "f42bff5" in by_id["B7"]["evidence"], (
            "Eurelia's independent B7 fix must be recorded"
        )
        assert by_id["B8"]["state"] == "closed-by-peer"
        assert by_id["R3"]["state"] == "closed-by-peer"
        assert by_id["R2"]["state"] == "proven-not-a-blocker"
        assert by_id["R1"]["state"] == "proposal-published"
        # R8 (Mission 10): strict typed SpecialistOut.evidence at the
        # API boundary — closed on this branch, machine-verifiable.
        assert by_id["R8"]["state"] == "closed-on-lin-branch"
        assert "SpecialistEvidence" in by_id["R8"]["evidence"]
        assert "zhimski_evidence" in by_id["R8"]["evidence"], (
            "the register must name the clearly named integration "
            "adapter (no global alias)"
        )


class TestCandidateAwareGates:
    def test_valid_candidate_is_identified_by_one_full_sha(self):
        """One candidate = one full SHA + one database per gate. Uses the
        lightweight identity helper (the full battery is the CLI's job -
        running gates inside gates would double every gate)."""
        from scripts.integration_gates import (
            candidate_identity,
            validate_candidate,
        )

        root = Path(__file__).resolve().parents[1]
        assert validate_candidate(root) == []
        identity = candidate_identity(root)
        commit = identity["commit"]
        assert commit and len(commit) == 40, (
            "the candidate must be identified by ONE full SHA"
        )
        assert "single full SHA" in identity["one_sha_one_database"]
        assert "throwaway database" in identity["one_sha_one_database"]

    def test_invalid_candidate_fails_closed_without_running_gates(
        self, tmp_path
    ):
        """Proven via the CLI end-to-end (fast: fail-closed runs NOTHING):
        exit 1, no gates, exact missing modules."""
        bogus = tmp_path / "not-a-candidate"
        bogus.mkdir()
        (bogus / "readme.txt").write_text("not a moneypulator checkout")
        proc = subprocess.run(  # noqa: S603 - fixed interpreter+script
            [sys.executable, str(ROOT / "scripts" / "integration_gates.py"),
             "--candidate", str(bogus), "--json"],
            capture_output=True, text=True, timeout=120,
        )
        assert proc.returncode == 1
        report = json.loads(proc.stdout)
        assert report["candidate_valid"] is False
        assert report["ok"] is False
        assert report["gates"] == [], (
            "fail-closed: NO gates may run against an invalid candidate"
        )
        assert report["missing_modules"], "exact gaps must be named"

    def test_partial_candidate_fails_closed_naming_exact_gaps(
        self, tmp_path
    ):
        from scripts.integration_gates import validate_candidate

        partial = tmp_path / "partial"
        (partial / "src" / "moneypulator").mkdir(parents=True)
        (partial / "pyproject.toml").write_text("{}")
        missing = validate_candidate(partial)
        assert "alembic/versions" in missing
        assert "scripts/integration_harness.py" in missing
        assert "tests" in missing
        assert "src/moneypulator" not in missing
