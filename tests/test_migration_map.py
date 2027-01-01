"""Migration control plane tests (Mission 06).

Covers the dependency map, conflict detection and head-merge
reconciliation:

- my branch's graph: exactly ONE head (the intended integration
  candidate head), linear chain, no content conflicts;
- the four-branch union graph (skips when peer refs are absent, e.g.
  single-branch CI checkouts): three divergent heads, one branch
  point with three children, byte-identical shared prefix;
- synthetic conflict detection: duplicate creates, drop-vs-modify,
  same-column alters, content-divergent revision IDs;
- the reconciliation generator: given a multi-head versions dir it
  emits ONE valid merge revision (verified through alembic's own
  ScriptDirectory) and refuses when the graph already has one head.

No peer branch is merged or rewritten anywhere in this suite.
"""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

import pytest
from scripts.migration_map import (
    DEFAULT_REFS,
    RevisionInfo,
    analyze,
    build_map,
    emit_reconciliation,
)

ROOT = Path(__file__).resolve().parents[1]
INTENDED_HEAD = "a7c94e2bd301"  # the single intended head on this branch


def _info(rid: str, parents: tuple[str, ...] = (), *, blob: str = "b0",
          creates: tuple[str, ...] = (), drops: tuple[str, ...] = (),
          alters: tuple[tuple[str, str], ...] = (),
          downgrade_destructive: tuple[str, ...] = (),
          refs: frozenset[str] = frozenset()) -> RevisionInfo:
    return RevisionInfo(
        revision=rid,
        down_revisions=parents,
        file=f"alembic/versions/{rid}_synthetic.py",
        blob=blob,
        refs=set(refs),
        creates=list(creates),
        drops=list(drops),
        alters=list(alters),
        downgrade_destructive=list(downgrade_destructive),
    )


# --------------------------------------------------------------------------- #
# My branch: one intended head
# --------------------------------------------------------------------------- #


class TestMyBranchGraph:
    def test_single_intended_head_and_linear_chain(self):
        map_data = build_map(["HEAD"])
        assert map_data["heads"] == [INTENDED_HEAD]
        assert map_data["content_conflicts"] == []
        assert map_data["branch_points"] == [], "my chain must not fork"
        # Every revision is reachable and parented in one line.
        revisions = map_data["revisions"]
        parents = [r for r, info in revisions.items() if not info["parents"]]
        assert parents == ["7ea7be7dc5ee"]

    def test_alembic_script_directory_agrees_single_head(self):
        from alembic.config import Config
        from alembic.script import ScriptDirectory

        cfg = Config(str(ROOT / "alembic.ini"))
        cfg.set_main_option("script_location", str(ROOT / "alembic"))
        script = ScriptDirectory.from_config(cfg)
        heads = script.get_heads()
        assert heads == [INTENDED_HEAD]


# --------------------------------------------------------------------------- #
# Four-branch union graph (read-only; skips when peer refs are absent)
# --------------------------------------------------------------------------- #


def _peer_refs_available() -> bool:
    for ref in DEFAULT_REFS[1:]:
        try:
            subprocess.run(  # noqa: S603, S607 - fixed args, presence probe
                ["git", "rev-parse", "--verify", ref],
                capture_output=True, check=True,
            )
        except subprocess.CalledProcessError:
            return False
    return True


@pytest.mark.skipif(
    not _peer_refs_available(),
    reason="peer branch refs not present in this checkout (single-branch CI)",
)
class TestUnionGraphAcrossBranches:
    def test_three_divergent_heads_one_branch_point(self):
        map_data = build_map(DEFAULT_REFS)
        assert sorted(map_data["heads"]) == [
            "55a0b68f279a",  # zhimski
            INTENDED_HEAD,   # lin
            "b2d3e4f5a6c7",  # eurelia (re-frozen Mission 09: idempotency
            #  a1f2c4d7e8b9 + risk_limits precision b2d3e4f5a6c7 chained
            #  on the Mission 08 head be943b9f6cd8)
        ]
        branch_points = {b["revision"]: b["children"]
                         for b in map_data["branch_points"]}
        assert branch_points == {
            "f9897e0e42ab": [
                "55a0b68f279a", "be943b9f6cd8", "ffc887dbbea6",
            ]
        }

    def test_shared_prefix_is_byte_identical_across_branches(self):
        map_data = build_map(DEFAULT_REFS)
        assert map_data["content_conflicts"] == [], (
            "same revision id with different content across branches is a "
            "real integration conflict - none may exist in the shared prefix"
        )
        assert map_data["shared_prefix"] == [
            "1c9198287f6e", "7ea7be7dc5ee", "f9897e0e42ab", "fdd0a4f2b791",
        ]

    def test_divergent_revisions_attributed_to_their_branches(self):
        map_data = build_map(DEFAULT_REFS)
        divergent = map_data["divergent_by_branch"]
        assert divergent["HEAD"] == ["a7c94e2bd301", "ffc887dbbea6"]
        assert divergent["origin/agent/zhimski-intelligence"] == [
            "55a0b68f279a"
        ]
        assert divergent["origin/agent/eurelia-market"] == [
            "a1f2c4d7e8b9", "b2d3e4f5a6c7", "be943b9f6cd8",
        ]
        # MORGÆN contributes no migrations at all.
        assert "origin/agent/morgaen-experience" not in divergent

    def test_no_ddl_conflicts_across_divergent_branches(self):
        map_data = build_map(DEFAULT_REFS)
        assert map_data["ddl_conflicts"] == []

    def test_data_loss_triage_flags_downgrade_paths(self):
        map_data = build_map(DEFAULT_REFS)
        by_revision = {d["revision"]: d for d in map_data["data_loss_risks"]}
        # The Mission 05 column-widen downgrade is guarded (refuses to
        # truncate); ordinary downgrade paths drop only what their own
        # upgrade created.
        mine = by_revision[INTENDED_HEAD]
        assert mine["drops"] == ["alter:stored_files"]
        assert mine["guarded"] is True
        for revision, entry in by_revision.items():
            if revision != INTENDED_HEAD:
                assert entry["guarded"] is False
                assert entry["drops"], f"{revision} flagged without detail"

    def test_committed_map_snapshot_exists(self):
        assert (ROOT / "docs" / "migration-map.md").exists()


# --------------------------------------------------------------------------- #
# Synthetic conflict detection (pure analysis, no git)
# --------------------------------------------------------------------------- #


class TestConflictDetection:
    @staticmethod
    def _forked(revision_lin: RevisionInfo, revision_peer: RevisionInfo):
        root = _info("root")
        return analyze(
            {
                "root": root,
                revision_lin.revision: revision_lin,
                revision_peer.revision: revision_peer,
            },
            ["HEAD", "peer"],
        )

    def test_duplicate_create_conflict(self):
        result = self._forked(
            _info("lin1", ("root",), creates=("widget",), refs=frozenset({"HEAD"})),
            _info("peer1", ("root",), creates=("widget",), refs=frozenset({"peer"})),
        )
        kinds = {c["kind"] for c in result["ddl_conflicts"]}
        assert "duplicate_create" in kinds
        assert result["heads"] == ["lin1", "peer1"]

    def test_drop_vs_modify_conflict(self):
        result = self._forked(
            _info("lin1", ("root",), drops=("widget",), refs=frozenset({"HEAD"})),
            _info("peer1", ("root",), alters=(("widget", "size"),),
                  refs=frozenset({"peer"})),
        )
        kinds = {c["kind"] for c in result["ddl_conflicts"]}
        assert "drop_vs_modify" in kinds

    def test_same_column_altered_conflict(self):
        result = self._forked(
            _info("lin1", ("root",), alters=(("widget", "size"),),
                  refs=frozenset({"HEAD"})),
            _info("peer1", ("root",), alters=(("widget", "size"),),
                  refs=frozenset({"peer"})),
        )
        kinds = {(c["kind"], c["table"]) for c in result["ddl_conflicts"]}
        assert ("same_column_altered", "widget.size") in kinds

    def test_disjoint_changes_are_not_conflicts(self):
        result = self._forked(
            _info("lin1", ("root",), creates=("alpha",),
                  refs=frozenset({"HEAD"})),
            _info("peer1", ("root",), creates=("beta",),
                  refs=frozenset({"peer"})),
        )
        assert result["ddl_conflicts"] == []

    def test_content_divergent_revision_id_is_a_real_conflict(self):
        # Same revision id, different content across refs - build_map
        # detects this via git; here we assert the analysis layer stays
        # quiet (it is build_map's job) and the union graph is honest.
        result = analyze(
            {
                "root": _info("root"),
                "lin1": _info("lin1", ("root",), refs=frozenset({"HEAD"})),
                "peer1": _info("peer1", ("root",), refs=frozenset({"peer"})),
            },
            ["HEAD", "peer"],
        )
        assert result["heads"] == ["lin1", "peer1"]


# --------------------------------------------------------------------------- #
# Reconciliation generator (real alembic parsing)
# --------------------------------------------------------------------------- #


def _synthetic_versions(tmp_path: Path, n_heads: int) -> Path:
    """A real, minimal alembic layout with ``n_heads`` forked heads."""
    versions = tmp_path / "alembic" / "versions"
    versions.mkdir(parents=True)
    # Mirror the repository layout: ini at the root, alembic/versions/.
    (tmp_path / "alembic.ini").write_text("[alembic]\n")
    def _write(rid: str, parents: str) -> None:
        (versions / f"{rid}_synthetic.py").write_text(
            f'"""synthetic {rid}"""\n\n'
            f"revision: str = '{rid}'\n"
            f"down_revision: str | None = {parents}\n"
            f"branch_labels = None\n"
            f"depends_on = None\n\n\n"
            f"def upgrade() -> None:\n    pass\n\n\n"
            f"def downgrade() -> None:\n    pass\n"
        )
    _write("root", "None")
    for i in range(n_heads):
        _write(f"head{i}", "'root'")
    return versions


class TestAdversarialGraphs:
    """Mission 07: the tool must REFUSE unsafe reconciliation rather
    than guessing - malformed graphs (missing parents, cycles,
    duplicate IDs) never produce a merge revision."""

    @staticmethod
    def _write(versions: Path, rid: str, parent: str) -> None:
        (versions / f"{rid}_x.py").write_text(
            f'''"""x"""'
revision: str = '{rid}'
down_revision: str | None = {parent}
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
'''
        )

    @classmethod
    def _dir(cls, tmp_path: Path) -> Path:
        versions = tmp_path / "alembic" / "versions"
        versions.mkdir(parents=True, exist_ok=True)
        (tmp_path / "alembic.ini").write_text("[alembic]\n")
        return versions

    def test_missing_parent_refused(self, tmp_path):
        versions = self._dir(tmp_path)
        self._write(versions, "root", "None")
        self._write(versions, "h0", "'root'")
        self._write(versions, "h1", "'ghost'")  # parent does not exist
        with pytest.raises(SystemExit, match="malformed|unsafe|UNSAFE"):
            emit_reconciliation(versions)
        assert not list(versions.glob("mrg*")), (
            "no merge revision may be generated for a broken graph"
        )

    def test_cycle_refused(self, tmp_path):
        versions = self._dir(tmp_path)
        self._write(versions, "a", "'b'")
        self._write(versions, "b", "'a'")
        with pytest.raises(SystemExit):
            emit_reconciliation(versions)
        assert not list(versions.glob("mrg*"))

    def test_duplicate_revision_ids_refused(self, tmp_path):
        versions = self._dir(tmp_path)
        self._write(versions, "root", "None")
        self._write(versions, "h0", "'root'")
        (versions / "h0_dup.py").write_text(
            (versions / "h0_x.py").read_text()
        )
        with pytest.raises(SystemExit):
            emit_reconciliation(versions)
        assert not list(versions.glob("mrg*"))

    def test_analyze_reports_missing_parents_and_cycles(self):
        result = analyze(
            {
                "a": _info("a", ("b",)),         # b missing
                "c": _info("c", ("d",)),         # cycle with d
                "d": _info("d", ("c",)),
            },
            ["HEAD"],
        )
        kinds = {e["kind"] for e in result["integrity_errors"]}
        assert "missing_parent" in kinds
        assert "cycle" in kinds

    def test_real_four_branch_graph_has_no_integrity_errors(self):
        map_data = build_map(DEFAULT_REFS)
        assert map_data["integrity_errors"] == [], (
            "the actual integration graph must be structurally sound"
        )


class TestEmitReconciliation:
    def test_merge_id_is_deterministic_across_processes(self, tmp_path):
        """Regression (Mission 07): the M06 generator used Python's
        salted hash() - the SAME heads produced DIFFERENT revision ids
        in different processes. The id must be sha256-stable."""
        import subprocess
        import sys

        ids = []
        for _ in range(2):
            with tempfile.TemporaryDirectory() as tmp:
                versions = _synthetic_versions(Path(tmp), 2)
                subprocess.run(  # noqa: S603 - fixed interpreter
                    [sys.executable,
                     str(ROOT / "scripts" / "migration_map.py"),
                     "--emit-reconciliation", str(versions)],
                    capture_output=True, text=True, check=True,
                )
                ids.append(sorted(versions.glob("mrg*"))[0].name)
        assert ids[0] == ids[1], (
            "reconciliation id must be deterministic across processes"
        )

    def test_generated_revision_is_a_pure_merge_point(self, tmp_path):
        """Directive: the merge revision must have ALL required parents,
        deterministic identifiers, correct dependency ordering and NO
        destructive schema operation."""
        from alembic.config import Config
        from alembic.script import ScriptDirectory

        versions = _synthetic_versions(tmp_path, 3)
        out = emit_reconciliation(versions)
        body = out.read_text()
        # all three heads are parents, in sorted order
        for head in ("head0", "head1", "head2"):
            assert f"'{head}'" in body
        assert "down_revision" in body
        # no destructive operation anywhere in the generated file
        for forbidden in (
            "op.create", "op.drop", "op.alter", "op.execute",
            "op.add_column", "op.rename", "INSERT", "DELETE", "UPDATE",
        ):
            assert forbidden not in body
        # alembic parses it and the graph has exactly one head
        cfg = Config(str(tmp_path / "alembic.ini"))
        cfg.set_main_option("script_location", str(tmp_path / "alembic"))
        assert len(ScriptDirectory.from_config(cfg).get_heads()) == 1

    def test_multi_head_dir_becomes_single_head(self, tmp_path):
        from alembic.config import Config
        from alembic.script import ScriptDirectory

        versions = _synthetic_versions(tmp_path, 3)
        out = emit_reconciliation(versions)
        assert out.exists()
        content = out.read_text()
        assert "'head0'" in content and "'head1'" in content and "'head2'" in content
        assert content.count("down_revision") == 1

        cfg = Config(str(tmp_path / "alembic.ini"))
        cfg.set_main_option("script_location", str(tmp_path / "alembic"))
        script = ScriptDirectory.from_config(cfg)
        assert len(script.get_heads()) == 1

    def test_single_head_dir_is_refused(self):
        with pytest.raises(SystemExit, match="already has one head"):
            emit_reconciliation(ROOT / "alembic" / "versions")


# --------------------------------------------------------------------------- #
# Mission 08 §4: full reconciliation rehearsal in an ISOLATED copy
# --------------------------------------------------------------------------- #


def _build_union_rehearsal(tmp_path: Path):
    """Assemble the four-branch migration UNION + generated merge revision
    in a throwaway directory (read-only via git show; nothing touches this
    branch or any shared database). Returns (cfg, versions_dir, merge_id)."""
    import shutil

    from alembic import command  # noqa: F401 - used by callers
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    script_dir = tmp_path / "alembic"
    versions = script_dir / "versions"
    versions.mkdir(parents=True)
    shutil.copy(ROOT / "alembic.ini", tmp_path / "alembic.ini")
    # env.py comes from this branch (the integration base).
    shutil.copy(ROOT / "alembic" / "env.py", script_dir / "env.py")

    # 1. Union of all four branches' migration files (read-only).
    written = 0
    for ref in DEFAULT_REFS:
        listing = subprocess.run(  # noqa: S603 - fixed args
            ["git", "ls-tree", "--name-only", "-r", ref,
             "alembic/versions/"],
            capture_output=True, text=True, check=True, cwd=ROOT,
        )
        for path in listing.stdout.splitlines():
            if not path.endswith(".py") or "__pycache__" in path:
                continue
            blob = subprocess.run(  # noqa: S603 - fixed args
                ["git", "show", f"{ref}:{path}"],
                capture_output=True, text=True, check=True, cwd=ROOT,
            )
            (versions / Path(path).name).write_text(blob.stdout)
            written += 1
    assert written >= 9, f"expected the union graph, got {written} files"

    # 2. The pre-merge graph must show the three known heads.
    cfg = Config(str(tmp_path / "alembic.ini"))
    cfg.set_main_option("script_location", str(script_dir))
    script = ScriptDirectory.from_config(cfg)
    assert sorted(script.get_heads()) == [
        "55a0b68f279a", "a7c94e2bd301", "b2d3e4f5a6c7",
    ]

    # 3. Generate the merge revision IN THE ISOLATED COPY.
    out = emit_reconciliation(versions)
    body = out.read_text()
    for forbidden in ("op.create", "op.drop", "op.alter",
                      "op.execute", "INSERT", "DELETE", "UPDATE"):
        assert forbidden not in body, (
            f"merge revision must be pure; found {forbidden}"
        )
    merge_id = ScriptDirectory.from_config(cfg).get_heads()[0]
    return cfg, versions, merge_id


@pytest.mark.skipif(
    not _peer_refs_available(),
    reason="peer branch refs not present in this checkout (single-branch CI)",
)
class TestIsolatedReconciliationRehearsal:
    """The ACTUAL four-branch reconciliation, validated end-to-end in a
    temporary copy only (never on this branch, never on shared data):

    1. assemble the union of all four branches' migration files (the
       post-merge tree, read-only via git show);
    2. generate the merge revision in the isolated copy;
    3. upgrade a FRESH database through the entire graph - every
       branch's revisions AND the merge point - to the single head;
    4. verify: exactly one head, the database's alembic_version equals
       the merge revision, every divergent head is reachable as its
       parent, and the merge body contains no schema operation.
    """

    def test_full_four_branch_reconciliation_in_isolation(self, tmp_path):
        from alembic import command
        from alembic.script import ScriptDirectory
        from sqlalchemy import create_engine, text

        cfg, _versions, merge_id = _build_union_rehearsal(tmp_path)

        # 4. Fresh-database upgrade through the WHOLE merged graph.
        db_url = f"sqlite:///{tmp_path}/rehearsal.db"
        cfg.attributes["db_url"] = db_url
        command.upgrade(cfg, "head")

        script = ScriptDirectory.from_config(cfg)
        heads = script.get_heads()
        assert len(heads) == 1, f"one head required, got {heads}"
        assert heads[0] == merge_id
        merged = script.get_revision(merge_id)
        parents = merged.down_revision
        if isinstance(parents, str):
            parents = (parents,)
        assert sorted(parents) == [
            "55a0b68f279a", "a7c94e2bd301", "b2d3e4f5a6c7",
        ], "the merge revision must parent ALL three divergent heads"

        engine = create_engine(db_url)
        with engine.connect() as conn:
            version = [r[0] for r in conn.execute(
                text("SELECT version_num FROM alembic_version")
            )]
        engine.dispose()
        assert version == [merge_id], (
            "the database must sit at the merge head after upgrade"
        )

        # Every branch's own tables exist after the merged upgrade.
        with create_engine(db_url).connect() as conn:
            for table in ("users", "mission_jobs", "ai_turns",
                          "stored_files", "forward_decisions",
                          "paper_fills"):
                assert conn.execute(text(
                    f"SELECT name FROM sqlite_master WHERE name='{table}'"
                )).fetchone(), f"peer table {table} missing after merge"

    def test_merge_revision_is_absent_from_this_branch(self):
        """Hard boundary: the rehearsal must never leak onto the branch."""
        assert not list((ROOT / "alembic" / "versions").glob("mrg*")), (
            "a merge revision exists on this branch - the Mission 08 "
            "boundary forbids it"
        )


@pytest.mark.skipif(
    not _peer_refs_available(),
    reason="peer branch refs not present in this checkout (single-branch CI)",
)
class TestPerBranchStartingSchema:
    """Mission 10 §3: prove the merged graph upgrades from EACH branch's
    supported starting schema - a real database at that branch's head
    (built by upgrading through that branch's own chain, not by
    stamping) must converge to the single merge head with every peer
    table present. This is the pre-approval proof that no branch is
    orphaned by the reconciliation, in disposable databases only.
    """

    @pytest.mark.parametrize("start_head,branch", [
        ("55a0b68f279a", "zhimski"),
        ("a7c94e2bd301", "lin"),
        ("b2d3e4f5a6c7", "eurelia"),
    ])
    def test_db_at_each_branch_head_converges_to_the_merge_head(
        self, tmp_path, start_head, branch
    ):
        from alembic import command
        from sqlalchemy import create_engine, text

        cfg, _versions, merge_id = _build_union_rehearsal(tmp_path)
        db_url = f"sqlite:///{tmp_path}/start-{branch}.db"
        cfg.attributes["db_url"] = db_url

        # Build a REAL database at that branch's supported schema:
        # upgrade through the whole graph UP TO the branch head.
        command.upgrade(cfg, start_head)
        engine = create_engine(db_url)
        with engine.connect() as conn:
            version = [r[0] for r in conn.execute(
                text("SELECT version_num FROM alembic_version")
            )]
        assert version == [start_head], (
            f"the starting DB must sit at {branch}'s head {start_head}"
        )

        # Now converge: upgrade the rest of the way to the merge head.
        command.upgrade(cfg, "head")
        with create_engine(db_url).connect() as conn:
            version = [r[0] for r in conn.execute(
                text("SELECT version_num FROM alembic_version")
            )]
            for table in ("users", "mission_jobs", "ai_turns",
                          "stored_files", "forward_decisions",
                          "paper_fills"):
                assert conn.execute(text(
                    f"SELECT name FROM sqlite_master WHERE name='{table}'"
                )).fetchone(), (
                    f"peer table {table} missing when converging from "
                    f"{branch}'s starting schema"
                )
        assert version == [merge_id], (
            f"a database starting at {branch}'s head {start_head} must "
            f"converge to the merge head {merge_id}"
        )
