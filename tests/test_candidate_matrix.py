"""One-backend capability matrix guards (Mission 10 · B1).

The committed matrix artifacts (`docs/schemas/candidate-matrix.json`,
`docs/candidate-capability-matrix.md`) are generated from the four
FROZEN branch tips. These tests enforce:

- the invalidation rule: if any recorded branch commit no longer
  matches the live remote tip, the committed matrix is STALE and the
  approval packet must be regenerated before the owner acts on it;
- the B1 co-residence invariants the directive asks to prove BEFORE
  approval: no tool-name registry collisions, no dependency constraint
  conflicts, no settings/env key collisions, and route conflict
  candidates confined to the lin+eurelia surface the proposal's step 3
  already documents;
- the additive tool families per branch (the "no missing registration
  is hidden by split services" evidence: every branch's unique surface
  is enumerated).

Skips honestly (with reason) when peer refs are absent from the
checkout (single-branch CI); the committed-artifact consistency checks
still run.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from scripts.candidate_matrix import BRANCHES, analyse, refs_available

ROOT = Path(__file__).resolve().parent.parent
MATRIX_JSON = ROOT / "docs/schemas/candidate-matrix.json"
MATRIX_MD = ROOT / "docs/candidate-capability-matrix.md"

_SKIP = pytest.mark.skipif(
    not refs_available(),
    reason="peer branch refs not present in this checkout (single-branch CI)",
)


def _committed() -> dict:
    return json.loads(MATRIX_JSON.read_text())


def _live() -> dict:
    return analyse(BRANCHES)


class TestCommittedArtifactConsistency:
    def test_artifacts_exist_and_parse(self) -> None:
        assert MATRIX_JSON.exists() and MATRIX_MD.exists()
        committed = _committed()
        assert committed["branches"], "matrix must record all branches"
        assert "One-backend capability matrix" in MATRIX_MD.read_text()

    def test_committed_markdown_agrees_with_committed_json(self) -> None:
        committed = _committed()
        md = MATRIX_MD.read_text()
        for name, data in committed["branches"].items():
            assert data["commit"][:12] in md, f"{name} commit missing in md"


@_SKIP
class TestMatrixMatchesFrozenTips:
    """The invalidation rule, machine-enforced."""

    def test_recorded_commits_match_live_refs(self) -> None:
        """PEERS must match exactly. Lin is the recording branch: the
        matrix's own commit advances its tip, so the lin guarantee is
        ANCESTRY (no rebase/rewrite), never tip equality — the same
        convention as the proposal freeze table and the freeze manifest."""
        committed, live = _committed(), _live()
        for name, data in committed["branches"].items():
            recorded = data["commit"]
            live_commit = live["branches"][name]["commit"]
            if name == "lin":
                have_objects = subprocess.run(  # noqa: S603 - fixed args
                    ["git", "rev-parse", "--verify", "--quiet",
                     f"{recorded}^{{commit}}"],
                    capture_output=True, cwd=str(ROOT),
                ).returncode == 0
                assert have_objects, (
                    "the recorded lin commit must exist in this checkout"
                )
                ancestor = subprocess.run(  # noqa: S603 - fixed args
                    ["git", "merge-base", "--is-ancestor",
                     recorded, live_commit],
                    cwd=str(ROOT),
                ).returncode == 0
                assert ancestor, (
                    f"agent/lin-platform tip {live_commit[:12]} no longer "
                    f"descends from the matrix's recorded commit "
                    f"{recorded[:12]} - history was rewritten; the matrix "
                    "and the approval packet are STALE"
                )
            else:
                assert recorded == live_commit, (
                    f"{name} moved since the matrix was generated "
                    f"({recorded[:12]} -> {live_commit[:12]}) - the matrix "
                    "and the approval packet are STALE; regenerate before "
                    "the owner acts on any approval"
                )

    def test_conflict_summary_matches_live_analysis(self) -> None:
        committed, live = _committed(), _live()
        assert committed["conflict_summary"] == live["conflict_summary"], (
            "the conflict analysis changed - regenerate the matrix"
        )


@_SKIP
class TestB1CoResidenceInvariants:
    """What must be TRUE for one-backend assembly to be approvable."""

    def test_no_tool_name_collisions_require_decisions(self) -> None:
        # Every divergent tool implementation is one-sided vs the merge
        # base (a single author's change merges cleanly); a tool changed
        # by BOTH lin and a peer would be a real registry collision.
        live = _live()
        candidates = [
            e for e in live["tool_findings"]["divergent"]
            if e["conflict_candidate"]
        ]
        assert candidates == [], (
            "tool implementations changed by both sides need explicit "
            f"merge decisions: {[e['tool'] for e in candidates]}"
        )

    def test_union_tool_names_are_distinct_per_family(self) -> None:
        live = _live()
        branches = live["branches"]
        all_tools = {
            name: sorted(data["tools"]) for name, data in branches.items()
        }
        # The additive families are exactly the documented ones:
        lin_unique = set(all_tools["lin"]) - (
            set(all_tools["zhimski"]) | set(all_tools["eurelia"])
        )
        assert lin_unique == {
            "file.document.extract", "file.image.analyze",
            "file.list", "file.pdf.extract",
        }
        zhimski_unique = set(all_tools["zhimski"]) - (
            set(all_tools["lin"]) | set(all_tools["eurelia"])
        )
        assert {"research.chart", "dataset.csv", "documents.verify"} <= (
            zhimski_unique
        )
        eurelia_unique = set(all_tools["eurelia"]) - (
            set(all_tools["lin"]) | set(all_tools["zhimski"])
        )
        assert {"market.stream.subscribe", "demo.mission.start"} <= (
            eurelia_unique
        )
        # MORGÆN adds no backend tools (frontend + e2e only):
        assert set(all_tools["morgaen"]) <= (
            set(all_tools["lin"]) | set(all_tools["zhimski"])
            | set(all_tools["eurelia"])
        ), "MORGÆN must not add backend tools (his E2E boots the candidate)"

    def test_no_dependency_constraint_conflicts(self) -> None:
        live = _live()
        assert live["dependency_conflicts"] == [], (
            "same package with different constraints across branches - "
            "the merged dependency plan must resolve these explicitly"
        )

    def test_no_settings_key_collisions(self) -> None:
        live = _live()
        divergent = live["settings_findings"]["divergent"]
        assert divergent == [], (
            "settings fields with divergent declarations: "
            f"{[e['field'] for e in divergent]}"
        )

    def test_route_conflicts_confined_to_the_lin_eurelia_surface(self) -> None:
        # The proposal's step 3 documents exactly this conflict surface;
        # if a NEW route conflict appears (e.g. Zhimski starts editing
        # route files), the proposal is incomplete and must be updated.
        live = _live()
        for entry in live["route_findings"]["divergent"]:
            if entry["conflict_candidate"]:
                assert "zhimski" not in entry["divergent_peers"], (
                    f"{entry['method']} {entry['path']}: Zhimski now "
                    "diverges on a route file - the proposal's step 2 "
                    "conflict surface is stale"
                )
                assert set(entry["divergent_peers"]) <= {"eurelia"}, (
                    "unexpected route conflict surface: "
                    f"{entry['divergent_peers']}"
                )

    def test_eurelia_agents_routes_converged_to_lin_content(self) -> None:
        # File-level B7 convergence evidence: her agents.py adopted
        # lin's exact content (no conflict from that file at assembly).
        live = _live()
        agents_routes = [
            e for e in live["route_findings"]["divergent"]
            if any("routes/agents.py" in f for f in e["files"])
        ]
        assert agents_routes, "agents.py routes must appear in the matrix"
        for entry in agents_routes:
            assert "eurelia" in entry["converged_peers"], (
                f"{entry['path']}: Eurelia's agents.py no longer matches "
                "lin's content - re-verify the B7 convergence claim"
            )
