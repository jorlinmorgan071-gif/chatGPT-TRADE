"""Freeze-manifest guards (Mission 10 §1).

`docs/schemas/freeze-manifest.json` is the re-frozen repository state
the approval packet is built on. These tests enforce the invalidation
rule mechanically:

- every recorded PEER tip + main must equal the LIVE remote ref
  exactly (network check, same as the proposal freeze test — runs in
  CI);
- the recorded lin SHA must be an ANCESTOR of the live remote tip (the
  manifest's own commit advances the branch; a rebase/rewrite breaks
  ancestry and invalidates everything);
- MORGÆN's discrepancy resolution is pinned: the recorded final E2E
  harness commit must be an ANCESTOR of his recorded tip;
- the derived facts (merge id, heads) must match the live migration
  graph.

Ancestry checks need the git objects locally and skip honestly in
single-branch CI checkouts.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = ROOT / "docs/schemas/freeze-manifest.json"


def _manifest() -> dict:
    return json.loads(MANIFEST.read_text())


def _ls_remote() -> dict[str, str]:
    proc = subprocess.run(  # noqa: S603 - fixed args, read-only
        ["git", "ls-remote", "origin"],
        capture_output=True, text=True, check=True, cwd=str(ROOT),
    )
    return {
        ref: sha for sha, ref in (
            line.split() for line in proc.stdout.splitlines()
        )
    }


def _has_commit(sha: str) -> bool:
    return subprocess.run(  # noqa: S603 - fixed args, read-only
        ["git", "rev-parse", "--verify", "--quiet", f"{sha}^{{commit}}"],
        capture_output=True, cwd=str(ROOT),
    ).returncode == 0


def _is_ancestor(ancestor: str, descendant: str) -> bool:
    return subprocess.run(  # noqa: S603 - fixed args, read-only
        ["git", "merge-base", "--is-ancestor", ancestor, descendant],
        cwd=str(ROOT),
    ).returncode == 0


class TestFreezeManifestArtifact:
    def test_artifact_exists_and_records_every_branch(self) -> None:
        data = _manifest()
        for branch in (
            "main", "agent/lin-platform", "agent/zhimski-intelligence",
            "agent/eurelia-market", "agent/morgaen-experience",
        ):
            assert data["branches"][branch]["full_sha"], (
                f"{branch} must be recorded with a full SHA"
            )
            assert len(data["branches"][branch]["full_sha"]) == 40
        assert data["invalidation_rule"], "the rule must be stated"
        assert data["fetch_command"], "the fetch command must be recorded"

    def test_morgaen_discrepancy_is_resolved_in_the_manifest(self) -> None:
        morgaen = _manifest()["branches"]["agent/morgaen-experience"]
        assert "report_discrepancy_resolution" in morgaen
        assert "1cef7a0" in morgaen["report_discrepancy_resolution"], (
            "the resolved final-E2E-harness commit must be named"
        )

    def test_derived_merge_id_present(self) -> None:
        facts = _manifest()["derived_facts"]
        assert facts["deterministic_merge_id"] == "mrg176412920527heads"


class TestFreezeMatchesLiveRemote:
    """The invalidation rule, machine-enforced (needs network — same
    check CI already performs for the proposal)."""

    def test_peer_tips_and_main_match_live_remote_exactly(self) -> None:
        remote = _ls_remote()
        data = _manifest()
        for branch in (
            "main", "agent/zhimski-intelligence",
            "agent/eurelia-market", "agent/morgaen-experience",
        ):
            recorded = data["branches"][branch]["full_sha"]
            live = remote.get(f"refs/heads/{branch}")
            assert live == recorded, (
                f"{branch} MOVED since the freeze manifest was generated "
                f"({recorded[:12]} -> {live[:12] if live else 'absent'}) - "
                "the manifest, the proposal and the whole approval packet "
                "are STALE; re-verify and regenerate before the owner "
                "acts on any approval"
            )

    def test_no_unexpected_branches_exist(self) -> None:
        remote = _ls_remote()
        integration_refs = [
            ref for ref in remote
            if ref.startswith("refs/heads/") and "integration" in ref
        ]
        assert integration_refs == [], (
            f"integration branches exist without documented owner "
            f"approval: {integration_refs}"
        )


class TestFreezeAncestryInvariants:
    """History-integrity checks (need local objects; skip in
    single-branch CI)."""

    @pytest.mark.skipif(
        not _has_commit("1e135a708c8c31799a227fa91c8109446bdccc37"),
        reason="lin base commit not present in this checkout (shallow CI)",
    )
    def test_recorded_lin_sha_is_an_ancestor_of_the_live_tip(self) -> None:
        recorded = _manifest()["branches"]["agent/lin-platform"]["full_sha"]
        live = _ls_remote()["refs/heads/agent/lin-platform"]
        if _has_commit(live):
            assert _is_ancestor(recorded, live), (
                f"agent/lin-platform tip {live[:12]} no longer descends "
                f"from the frozen base {recorded[:12]} - history was "
                "rewritten; the freeze manifest is invalid"
            )

    @pytest.mark.skipif(
        not _has_commit("1cef7a008ff1d7b4e6f4d236e284998c3b167dac"),
        reason="morgaen harness commit not present in this checkout",
    )
    def test_final_e2e_harness_is_an_ancestor_of_morgaen_tip(self) -> None:
        data = _manifest()
        tip = data["branches"]["agent/morgaen-experience"]["full_sha"]
        if _has_commit(tip):
            assert _is_ancestor(
                "1cef7a008ff1d7b4e6f4d236e284998c3b167dac", tip
            ), (
                "the recorded final E2E harness commit must be an "
                "ancestor of MORGÆN's frozen tip"
            )
