"""Regression tests for the integration runner's acceptance logic (F2 fix).

Mission 10: `scripts/market_regression.py` must accept a LEGITIMATE
MERGE DESCENDANT of the market-safety baseline `b2d3e4f5a6c7` (never
exact-head equality), and refuse every invalid shape. Required cases
(from the directive): correct merged descendant accepted; old pre-M09
head rejected; unrelated branch rejected; multiple heads rejected;
missing market table/index rejected; DB not upgraded rejected;
migration drift rejected. NO permissive string comparison is used
anywhere — the revision DAG is walked.

The validation functions are imported from the runner script itself
(the exact code the integration captain executes).
"""

from __future__ import annotations

import importlib.util
import pathlib
import shutil
import textwrap

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]

REV_TEMPLATE = textwrap.dedent('''\
    """test revision {rev}

    Revision ID: {rev}
    Revises: {down}
    """
    from __future__ import annotations
    revision: str = '{rev}'
    down_revision = {down}
    branch_labels = None
    depends_on = None


    def upgrade() -> None:
        pass


    def downgrade() -> None:
        pass
    ''')


@pytest.fixture(scope="module")
def mr():
    """The runner module itself, loaded from the exact file the captain runs."""
    path = REPO_ROOT / "scripts" / "market_regression.py"
    spec = importlib.util.spec_from_file_location("market_regression", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _make_script_dir(tmp_path: pathlib.Path, revisions: list[tuple]):
    """revisions: list of (rev_id, down) where down is None, a str, or a
    tuple of strs (merge revision). Builds `<tmp>/alembic/versions` —
    the layout `validate_alembic_ancestry(root)` expects."""
    root = tmp_path
    (root / "alembic" / "versions").mkdir(parents=True, exist_ok=True)
    for rev, down in revisions:
        if down is None:
            down_repr = "None"
        elif isinstance(down, tuple):
            inner = ", ".join(f"'{d}'" for d in down)
            down_repr = f"({inner},)"
        else:
            down_repr = f"'{down}'"
        (root / "alembic" / "versions" / f"{rev}_test.py").write_text(
            REV_TEMPLATE.format(rev=rev, down=down_repr))
    return root


def _chain() -> list[tuple]:
    """The real market-safety chain: initial -> ... -> b2d3e4f5a6c7."""
    return [
        ("fdd0a4f2b791", None),
        ("1c9198287f6e", "fdd0a4f2b791"),
        ("be943b9f6cd8", "1c9198287f6e"),
        ("a1f2c4d7e8b9", "be943b9f6cd8"),
        ("b2d3e4f5a6c7", "a1f2c4d7e8b9"),
    ]


class TestAncestryAcceptance:
    def test_correct_merged_descendant_accepted(self, mr, tmp_path):
        """THE F2 case: a legitimate merge revision (tuple down_revision)
        joining two branch heads, both descended from b2d3e4f5a6c7 —
        exactly the unified-candidate shape. ACCEPTED."""
        root = _make_script_dir(tmp_path, _chain() + [
            ("c3a4b5c6d7e8", "b2d3e4f5a6c7"),   # branch head A
            ("d4b5c6d7e8f9", "b2d3e4f5a6c7"),   # branch head B
            ("mrgtestmerge01", ("c3a4b5c6d7e8", "d4b5c6d7e8f9")),
        ])
        result = mr.validate_alembic_ancestry(str(root))
        assert result["ok"], result["problems"]
        assert result["effective_heads"] == ["mrgtestmerge01"]
        assert result["required_is_ancestor"] is True
        assert result["ancestry_proof"]["head"] == "mrgtestmerge01"
        assert result["ancestry_proof"]["required_distance"] == 2
        assert all(result["required_chain_present"].values())

    def test_linear_descendant_accepted(self, mr, tmp_path):
        """The common post-merge shape: one new head directly atop the
        baseline. ACCEPTED."""
        root = _make_script_dir(tmp_path, _chain() + [
            ("e5f6a7b8c9d0", "b2d3e4f5a6c7"),
        ])
        result = mr.validate_alembic_ancestry(str(root))
        assert result["ok"], result["problems"]
        assert result["effective_heads"] == ["e5f6a7b8c9d0"]

    def test_exact_head_self_accepted(self, mr, tmp_path):
        """The runner's own branch (head == the baseline itself) remains
        accepted — ancestry includes equality (distance 0)."""
        root = _make_script_dir(tmp_path, _chain())
        result = mr.validate_alembic_ancestry(str(root))
        assert result["ok"], result["problems"]
        assert result["ancestry_proof"]["required_distance"] == 0


class TestAncestryRefusals:
    def test_old_pre_m09_head_rejected(self, mr, tmp_path):
        """Head be943b9f6cd8 (pre-M09: no arbiter, no widening). The
        required ancestor is not in the graph at all — REFUSED."""
        root = _make_script_dir(tmp_path, [
            ("fdd0a4f2b791", None),
            ("1c9198287f6e", "fdd0a4f2b791"),
            ("be943b9f6cd8", "1c9198287f6e"),
        ])
        result = mr.validate_alembic_ancestry(str(root))
        assert not result["ok"]
        assert any("not in the candidate's revision graph" in p
                   for p in result["problems"])

    def test_unrelated_branch_rejected(self, mr, tmp_path):
        """A chain that never contains the baseline at all — REFUSED."""
        root = _make_script_dir(tmp_path, [
            ("aaa111", None),
            ("bbb222", "aaa111"),
        ])
        result = mr.validate_alembic_ancestry(str(root))
        assert not result["ok"]
        assert any("unrelated" in p for p in result["problems"])

    def test_divergent_branch_rejected(self, mr, tmp_path):
        """A divergent head (sibling chain not through the baseline):
        in a single-head DAG every revision is an ancestor of the head,
        so divergence necessarily leaves a SECOND effective head —
        REFUSED (this is the shape a permissive string comparison would
        wrongly accept: the baseline IS in the revision map)."""
        root = _make_script_dir(tmp_path, [
            ("be943b9f6cd8", None),
            ("a1f2c4d7e8b9", "be943b9f6cd8"),
            ("b2d3e4f5a6c7", "a1f2c4d7e8b9"),
            ("zzz_divergent", "be943b9f6cd8"),  # head NOT through baseline
        ])
        result = mr.validate_alembic_ancestry(str(root))
        assert not result["ok"]
        assert any("multiple effective heads" in p for p in result["problems"])
        # And the walk semantics themselves: the baseline is NOT
        # reachable from the divergent head.
        graph = mr.revision_graph(mr.load_script_directory(str(root)))
        assert "b2d3e4f5a6c7" not in mr.ancestor_walk(graph, "zzz_divergent")

    def test_multiple_heads_rejected(self, mr, tmp_path):
        """Two effective heads (a merge revision must join them first) —
        REFUSED."""
        root = _make_script_dir(tmp_path, _chain() + [
            ("c3a4b5c6d7e8", "b2d3e4f5a6c7"),
            ("d4b5c6d7e8f9", "b2d3e4f5a6c7"),
        ])
        result = mr.validate_alembic_ancestry(str(root))
        assert not result["ok"]
        assert any("multiple effective heads" in p for p in result["problems"])

    def test_broken_revision_graph_rejected(self, mr, tmp_path):
        """A revision file referencing an unknown down_revision —
        alembic cannot even build the graph — REFUSED with the honest
        reason (never papered over)."""
        root = _make_script_dir(tmp_path, [
            ("b2d3e4f5a6c7", "does_not_exist_anywhere"),
        ])
        result = mr.validate_alembic_ancestry(str(root))
        assert not result["ok"]
        assert any("unreadable" in p for p in result["problems"])


# --------------------------------------------------------------------------- #
# Database-level validation (real repo chain, real SQLite databases)
# --------------------------------------------------------------------------- #

def _alembic_cfg(db_url: str, script_dir: pathlib.Path | None = None) -> Config:
    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option(
        "script_location",
        str(script_dir or (REPO_ROOT / "alembic")))
    cfg.attributes["db_url"] = db_url
    return cfg


@pytest.fixture()
def fresh_db(tmp_path):
    return f"sqlite:///{tmp_path}/v.db"


class TestDatabaseValidation:
    def test_fresh_db_at_effective_head_accepted(self, mr, fresh_db):
        command.upgrade(_alembic_cfg(fresh_db), "head")
        result = mr.validate_database(fresh_db, str(REPO_ROOT))
        assert result["ok"], result["problems"]
        assert result["alembic_version"] == ["b2d3e4f5a6c7"]
        assert result["index_proof"]["unique"] is True
        assert result["index_proof"]["partial_where"] is True
        assert "8" in result["risk_limits_pct_precision"][
            "max_risk_per_trade_pct"]

    def test_db_not_upgraded_rejected(self, mr, fresh_db):
        """DB upgraded only to an intermediate revision: alembic_version
        is behind the effective head — REFUSED."""
        command.upgrade(_alembic_cfg(fresh_db), "a1f2c4d7e8b9")
        result = mr.validate_database(fresh_db, str(REPO_ROOT))
        assert not result["ok"]
        assert any("not upgraded to the effective head" in p
                   for p in result["problems"])

    def test_unknown_migration_id_rejected(self, mr, fresh_db):
        """alembic_version row references a revision that does not exist
        in the candidate's graph — REFUSED."""
        command.upgrade(_alembic_cfg(fresh_db), "head")
        engine = create_engine(fresh_db)
        with engine.connect() as conn:
            conn.execute(text(
                "UPDATE alembic_version SET version_num = 'deadbeefcafe'"))
            conn.commit()
        engine.dispose()
        result = mr.validate_database(fresh_db, str(REPO_ROOT))
        assert not result["ok"]
        assert any("UNKNOWN migration id" in p for p in result["problems"])

    def test_missing_market_table_rejected(self, mr, fresh_db):
        """DB at the initial schema revision: the market-safety tables
        (paper fills, risk limits, missions/alerts) do not exist yet —
        REFUSED with the missing tables named."""
        command.upgrade(_alembic_cfg(fresh_db), "7ea7be7dc5ee")
        result = mr.validate_database(fresh_db, str(REPO_ROOT))
        assert not result["ok"]
        assert result["missing_tables"], "market tables must be listed"
        assert "paper_fills" in result["missing_tables"]
        assert "risk_limits" in result["missing_tables"]

    def test_missing_partial_index_rejected(self, mr, fresh_db):
        """DB at head but the idempotency arbiter index was dropped —
        REFUSED (the arbiter is absent)."""
        command.upgrade(_alembic_cfg(fresh_db), "head")
        engine = create_engine(fresh_db)
        with engine.connect() as conn:
            conn.execute(text(
                "DROP INDEX uq_orders_user_idempotency"))
            conn.commit()
        engine.dispose()
        result = mr.validate_database(fresh_db, str(REPO_ROOT))
        assert not result["ok"]
        assert any("index" in p and "MISSING" in p
                   for p in result["problems"])

    def test_non_unique_index_rejected(self, mr, fresh_db):
        """A plain (non-unique, non-partial) index under the required
        name — the arbiter does not arbitrate — REFUSED."""
        command.upgrade(_alembic_cfg(fresh_db), "head")
        engine = create_engine(fresh_db)
        with engine.connect() as conn:
            conn.execute(text(
                "DROP INDEX uq_orders_user_idempotency"))
            conn.execute(text(
                "CREATE INDEX uq_orders_user_idempotency "
                "ON orders (user_id, idempotency_key)"))
            conn.commit()
        engine.dispose()
        result = mr.validate_database(fresh_db, str(REPO_ROOT))
        assert not result["ok"]
        assert any("NOT unique" in p for p in result["problems"])
        assert any("not partial" in p for p in result["problems"])


class TestMigrationDriftRejected:
    def test_migration_drift_rejected(self, mr, tmp_path):
        """A chain whose widening migration was neutered (no-op): the DB
        ends up with NUMERIC(6,4) columns while the models declare
        NUMERIC(8,4) — `alembic check` (drift) raises AND the precision
        proof refuses. Both layers must catch it."""
        script_dir = tmp_path / "alembic"
        shutil.copytree(REPO_ROOT / "alembic", script_dir)
        target = script_dir / "versions" / (
            "b2d3e4f5a6c7_eurelia_risk_limits_pct_precision_fo.py")
        target.write_text(textwrap.dedent('''\
            """neutered copy for the drift test

            Revision ID: b2d3e4f5a6c7
            Revises: a1f2c4d7e8b9
            """
            from __future__ import annotations
            revision: str = 'b2d3e4f5a6c7'
            down_revision = 'a1f2c4d7e8b9'
            branch_labels = None
            depends_on = None


            def upgrade() -> None:
                pass


            def downgrade() -> None:
                pass
            '''))
        db_url = f"sqlite:///{tmp_path}/drift.db"
        cfg = _alembic_cfg(db_url, script_dir)
        command.upgrade(cfg, "head")
        # Layer 1: the DB precision proof refuses (widening absent).
        result = mr.validate_database(db_url, str(REPO_ROOT))
        assert not result["ok"]
        assert any("precision widening is NOT present" in p
                   for p in result["problems"])
        # Layer 2: alembic check raises on models<->DB drift (the exact
        # call the runner payload makes).
        with pytest.raises(Exception):  # noqa: B017 - alembic raises
            command.check(cfg)


class TestDistanceWalksMergeRevisions:
    def test_distance_through_merge(self, mr, tmp_path):
        """The ancestor walk crosses merge revisions' tuple parents —
        distance from the merge head to the baseline is 2 via either
        branch, and the baseline is reachable from BOTH parents."""
        root = _make_script_dir(tmp_path, _chain() + [
            ("c3a4b5c6d7e8", "b2d3e4f5a6c7"),
            ("d4b5c6d7e8f9", "b2d3e4f5a6c7"),
            ("mrgtestmerge02", ("c3a4b5c6d7e8", "d4b5c6d7e8f9")),
        ])
        graph = mr.revision_graph(mr.load_script_directory(str(root)))
        ancestors = mr.ancestor_walk(graph, "mrgtestmerge02")
        assert "b2d3e4f5a6c7" in ancestors
        assert "c3a4b5c6d7e8" in ancestors and "d4b5c6d7e8f9" in ancestors
        assert mr._distance(graph, "mrgtestmerge02", "b2d3e4f5a6c7") == 2
