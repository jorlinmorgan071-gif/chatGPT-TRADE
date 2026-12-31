"""Migration control plane (Mission 06): dependency map, conflict
detection and head-merge reconciliation for the integration candidate.

The four agent branches fork the Alembic chain from a common parent.
This tool inspects every branch READ-ONLY (via ``git show``) and
answers, from actual source rather than report prose:

- the union migration graph: nodes, edges, shared prefix, branch
  points and the divergent HEADS;
- duplicate revision IDs whose CONTENT differs across refs (a real
  conflict - shared history is not one);
- conflicting table/column changes across divergent branches
  (drop vs. modify, double-create, same-column alter in two forks);
- data-loss risks: destructive operations in downgrade() paths
  (drop_table/drop_column), with guarded downgrades called out;
- an optional, generated head-merge RECONCILIATION revision
  (``--emit-reconciliation``) that ties the divergent heads into ONE
  head via Alembic's multi-parent support - for the lead architect to
  run AFTER merging the peer branches. Nothing here rewrites or merges
  peer histories.

Usage:
    python scripts/migration_map.py                     # human summary
    python scripts/migration_map.py --json              # machine map
    python scripts/migration_map.py --markdown out.md   # snapshot doc
    python scripts/migration_map.py --emit-reconciliation DIR
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_REFS = [
    "HEAD",                                 # agent/lin-platform (this branch)
    "origin/agent/zhimski-intelligence",
    "origin/agent/eurelia-market",
    "origin/agent/morgaen-experience",
]

_REVISION_RE = re.compile(r"^revision(?::\s*str)?\s*=\s*['\"]([^'\"]+)['\"]", re.M)
_DOWN_RE = re.compile(
    r"^down_revision(?::[^=]*)?\s*=\s*(.+)$", re.M
)
_PARENT_ID_RE = re.compile(r"['\"]([^'\"]+)['\"]")

# DDL operations extracted from migration bodies (regex - migrations
# are never executed for analysis).
_OP_TABLE_RE = re.compile(
    r"op\.(?:batch_alter_table|create_table|drop_table)\(\s*['\"]([^'\"]+)['\"]"
)
_OP_TABLE_COL_RE = re.compile(
    r"op\.(?:add_column|drop_column|alter_column)\(\s*['\"]([^'\"]+)['\"]"
    r"\s*,\s*(?:sa\.Column\()?\s*['\"]?([a-zA-Z_][a-zA-Z0-9_]*)"
)
_OP_CREATE_TABLE_RE = re.compile(
    r"op\.create_table\(\s*['\"]([^'\"]+)['\"]"
)
_OP_DROP_TABLE_RE = re.compile(r"op\.drop_table\(\s*['\"]([^'\"]+)['\"]")
_OP_EXECUTE_RE = re.compile(r"op\.execute\(")


@dataclass
class RevisionInfo:
    revision: str
    down_revisions: tuple[str, ...]
    file: str
    blob: str                      # git blob hash (content identity)
    refs: set[str] = field(default_factory=set)
    creates: list[str] = field(default_factory=list)
    drops: list[str] = field(default_factory=list)
    alters: list[tuple[str, str]] = field(default_factory=list)
    has_raw_sql: bool = False
    downgrade_destructive: list[str] = field(default_factory=list)


def _git(args: list[str]) -> str:
    result = subprocess.run(  # noqa: S603 - fixed binary, controlled args
        ["git", *args], capture_output=True, text=True, check=True
    )
    return result.stdout


def _git_ok(args: list[str]) -> str | None:
    try:
        return _git(args)
    except subprocess.CalledProcessError:
        return None


def _parse_parents(down_line: str) -> tuple[str, ...]:
    if "None" in down_line:
        return ()
    ids = _PARENT_ID_RE.findall(down_line)
    return tuple(dict.fromkeys(ids))


def _split_body(source: str, fn: str) -> str:
    """Best-effort split of a migration file into upgrade()/downgrade()
    bodies by simple brace matching (files are small and regular)."""
    marker = f"def {fn}(self)" if "def upgrade(self)" in source else f"def {fn}()"
    start = source.find(marker)
    if start == -1:
        return ""
    brace = source.find(":", start)
    if brace == -1:
        return ""
    depth = 0
    for i in range(brace, len(source)):
        if source[i] == ":" and depth == 0:
            continue
        if source[i] in "{([":
            depth += 1
        elif source[i] in "})]":
            depth -= 1
            if depth < 0:
                return source[brace + 1 : i]
    return source[brace + 1 :]


def collect_revision(ref: str, path: str, blob: str) -> RevisionInfo | None:
    source = _git_ok(["show", f"{ref}:{path}"])
    if source is None:
        return None
    revision_match = _REVISION_RE.search(source)
    down_match = _DOWN_RE.search(source)
    if not revision_match or not down_match:
        return None
    upgrade_body = _split_body(source, "upgrade")
    downgrade_body = _split_body(source, "downgrade")

    creates = sorted(set(_OP_CREATE_TABLE_RE.findall(upgrade_body)))
    drops = sorted(set(_OP_DROP_TABLE_RE.findall(upgrade_body)))
    alters = []
    for table, column in _OP_TABLE_COL_RE.findall(upgrade_body):
        alters.append((table, column))
    # batch_alter_table('t') blocks alter table t without a column name.
    for table in _OP_TABLE_RE.findall(upgrade_body):
        if (table, "") not in alters and table not in creates:
            alters.append((table, ""))
    downgrade_destructive = sorted(
        set(_OP_DROP_TABLE_RE.findall(downgrade_body))
        | {f"alter:{t}" for t in _OP_TABLE_RE.findall(downgrade_body)}
    )
    return RevisionInfo(
        revision=revision_match.group(1),
        down_revisions=_parse_parents(down_match.group(1)),
        file=path,
        blob=blob,
        creates=creates,
        drops=drops,
        alters=alters,
        has_raw_sql=bool(_OP_EXECUTE_RE.search(upgrade_body)),
        downgrade_destructive=downgrade_destructive,
    )


def build_map(refs: list[str]) -> dict:
    """Union migration graph across refs, with conflict analysis."""
    revisions: dict[str, RevisionInfo] = {}
    content_conflicts: list[dict] = []

    for ref in refs:
        listing = _git_ok(["ls-tree", "-r", "--format=%(objectname) %(path)", ref])
        if listing is None:
            continue  # ref absent (e.g. CI single-branch checkout)
        for line in listing.splitlines():
            blob, path = line.split(" ", 1)
            if not path.startswith("alembic/versions/") or not path.endswith(".py"):
                continue
            info = collect_revision(ref, path, blob)
            if info is None:
                continue
            info.refs.add(ref)
            existing = revisions.get(info.revision)
            if existing is None:
                revisions[info.revision] = info
            else:
                existing.refs.add(ref)
                if existing.blob != info.blob:
                    content_conflicts.append(
                        {
                            "revision": info.revision,
                            "files": [existing.file, info.file],
                            "blobs": [existing.blob, info.blob],
                            "refs": sorted(existing.refs | info.refs),
                        }
                    )

    map_data = analyze(revisions, refs)
    map_data["content_conflicts"] = content_conflicts
    map_data["refs"] = {
        ref: _git_ok(["rev-parse", ref]) or "absent" for ref in refs
    }
    return map_data


def analyze(revisions: dict[str, RevisionInfo], refs: list[str]) -> dict:
    """Pure graph/conflict analysis over collected revisions (testable
    without git)."""
    children: dict[str, set[str]] = defaultdict(set)
    for info in revisions.values():
        for parent in info.down_revisions:
            children[parent].add(info.revision)

    heads = sorted(
        rid for rid in revisions
        if not children.get(rid)
    )
    branch_points = sorted(
        (rid, sorted(children[rid]))
        for rid in revisions if len(children.get(rid, ())) > 1
    )

    # Divergent branch analysis: revisions reachable from each head but
    # NOT in the shared prefix (the common ancestor chain).
    shared = set(revisions)
    for rid in heads:
        reachable = set()
        stack = [rid]
        while stack:
            node = stack.pop()
            if node in reachable:
                continue
            reachable.add(node)
            stack.extend(revisions[node].down_revisions)
        shared &= reachable

    divergent = {
        ref: {
            rid for rid in revisions
            if ref in revisions[rid].refs and rid not in shared
        }
        for ref in refs if ref in {r for i in revisions.values() for r in i.refs}
    }

    # Conflicting DDL across divergent branches.
    table_alterers: dict[str, list[tuple[str, str]]] = defaultdict(list)
    table_creators: dict[str, list[tuple[str, str]]] = defaultdict(list)
    table_droppers: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for ref, rids in divergent.items():
        for rid in rids:
            info = revisions[rid]
            for table in info.creates:
                table_creators[table].append((ref, rid))
            for table in info.drops:
                table_droppers[table].append((ref, rid))
            for table, _col in info.alters:
                table_alterers[table].append((ref, rid))

    conflicts: list[dict] = []
    seen_conflict: set[tuple] = set()

    def _add_conflict(kind: str, table: str, detail: dict) -> None:
        key = (kind, table, json.dumps(detail, sort_keys=True))
        if key not in seen_conflict:
            seen_conflict.add(key)
            conflicts.append({"kind": kind, "table": table, **detail})

    for table, creators in table_creators.items():
        refset = {ref for ref, _ in creators}
        if len(refset) > 1:
            _add_conflict("duplicate_create", table, {"branches": sorted(refset)})
    for table, droppers in table_droppers.items():
        for ref, _dropping_rid in droppers:
            for other_ref in divergent:
                if other_ref == ref:
                    continue
                for rid in divergent[other_ref]:
                    info = revisions[rid]
                    if table in info.creates or any(
                        t == table for t, _ in info.alters
                    ):
                        _add_conflict("drop_vs_modify", table, {
                            "dropping_branch": ref, "dropping_revision": rid,
                            "modifying_branch": other_ref,
                        })
    column_alterers: dict[tuple[str, str], set[str]] = defaultdict(set)
    for ref, rids in divergent.items():
        for rid in rids:
            for table, col in revisions[rid].alters:
                if col:
                    column_alterers[(table, col)].add(ref)
    for (table, col), refset in column_alterers.items():
        if len(refset) > 1:
            _add_conflict("same_column_altered", f"{table}.{col}",
                          {"branches": sorted(refset)})

    # Data-loss risks: destructive downgrade paths (guarded ones noted).
    data_loss: list[dict] = []
    for rid, info in revisions.items():
        if info.downgrade_destructive:
            guarded = "RuntimeError" in _split_body(
                _git_ok(["show", f"{sorted(info.refs)[0]}:{info.file}"]) or "",
                "downgrade",
            )
            data_loss.append({
                "revision": rid,
                "drops": info.downgrade_destructive,
                "guarded": guarded,
                "note": (
                    "downgrade refuses when unsafe" if guarded
                    else "downgrade drops data unconditionally"
                ),
            })

    return {
        "revisions": {
            rid: {
                "parents": list(info.down_revisions),
                "file": info.file,
                "refs": sorted(info.refs),
                "creates": info.creates,
                "drops": info.drops,
                "alters": [f"{t}.{c}" if c else t for t, c in info.alters],
                "has_raw_sql": info.has_raw_sql,
            }
            for rid, info in sorted(revisions.items())
        },
        "heads": heads,
        "shared_prefix": sorted(shared),
        "branch_points": [
            {"revision": rid, "children": kids} for rid, kids in branch_points
        ],
        "divergent_by_branch": {
            ref: sorted(rids) for ref, rids in divergent.items() if rids
        },
        "ddl_conflicts": conflicts,
        "data_loss_risks": data_loss,
    }


def render_markdown(map_data: dict) -> str:
    lines = [
        "# Migration dependency map (integration candidate)",
        "",
        f"Generated read-only from actual refs on {map_data['refs'].get('HEAD', '')}",
        "",
        "## Union graph",
        "",
        "```",
    ]
    revisions = map_data["revisions"]
    children: dict[str, list[str]] = {}
    for rid, info in revisions.items():
        for parent in info["parents"]:
            children.setdefault(parent, []).append(rid)
    rendered = set()

    def _walk(rid: str, prefix: str) -> None:
        while True:
            kids = sorted(children.get(rid, []))
            lines.append(f"{prefix}{rid}")
            rendered.add(rid)
            if len(kids) > 1:
                for kid in kids[:-1]:
                    lines.append(f"{prefix}├─▶")
                    _walk(kid, prefix + "    ")
                rid = kids[-1]
                lines.append(f"{prefix}└─▶")
                prefix += "    "
            elif kids:
                rid = kids[0]
                prefix += "    "
            else:
                return

    roots = [rid for rid, info in revisions.items() if not info["parents"]]
    for root in roots:
        _walk(root, "")
    lines += ["```", "", f"**Heads ({len(map_data['heads'])}):** "
              + ", ".join(map_data["heads"]), ""]
    if map_data["content_conflicts"]:
        lines += ["## Duplicate revision IDs with differing content", ""]
        for c in map_data["content_conflicts"]:
            lines.append(f"- `{c['revision']}` differs across {c['refs']}")
    else:
        lines += [
            "## Duplicate revision IDs with differing content", "",
            "None - shared-prefix revisions are byte-identical across branches.",
        ]
    lines += ["", "## Divergent revisions by branch", ""]
    for ref, rids in map_data["divergent_by_branch"].items():
        lines.append(f"- `{ref}`: {', '.join(rids)}")
    lines += ["", "## DDL conflicts across divergent branches", ""]
    if map_data["ddl_conflicts"]:
        for c in map_data["ddl_conflicts"]:
            lines.append(f"- `{c['kind']}` on `{c['table']}`: {c}")
    else:
        lines.append("None detected at the table/column level.")
    lines += ["", "## Data-loss risks (downgrade paths)", ""]
    for d in map_data["data_loss_risks"]:
        lines.append(
            f"- `{d['revision']}` drops {d['drops']} - {d['note']}"
        )
    lines += [
        "",
        "## Reconciliation",
        "",
        "After the lead architect merges the peer branches, run:",
        "",
        "    python scripts/migration_map.py --emit-reconciliation alembic/versions",
        "",
        "which generates ONE head-merge revision whose down_revision is the",
        "tuple of all current heads (Alembic multi-parent), yielding a single",
        "intended head for the integration candidate. Nothing in this tool",
        "rewrites or merges peer histories.",
        "",
    ]
    return "\n".join(lines)


def emit_reconciliation(versions_dir: Path, *, message: str = "merge heads") -> Path:
    """Generate a head-merge revision for the CURRENT graph in
    ``versions_dir`` (run by the lead AFTER merging peer branches)."""
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    # Conventional layout: versions_dir is <script_location>/versions
    # and alembic.ini sits at the repository root (two levels up).
    script_dir = versions_dir.parent
    repo_root = script_dir.parent
    ini = repo_root / "alembic.ini"
    cfg = Config(str(ini)) if ini.exists() else Config()
    cfg.set_main_option("script_location", str(script_dir))
    script = ScriptDirectory.from_config(cfg)
    heads = sorted(script.get_heads())
    if len(heads) < 2:
        raise SystemExit(
            f"nothing to reconcile: the graph already has one head ({heads})"
        )
    new_id = f"mrg{abs(hash(tuple(heads))) % 100000:05d}heads"
    parents = ", ".join(repr(h) for h in heads)
    docstring = (
        f'"""Integration reconciliation: merge the {len(heads)} divergent heads\n'
        f"\nRevision ID: {new_id}\n"
        f"Revises: {', '.join(heads)}\n"
        f'Create Date: generated by scripts/migration_map.py\n"""\n'
    )
    content = (
        f"{docstring}\n"
        f"revision: str = '{new_id}'\n"
        f"down_revision: str | None = ({parents})\n"
        f"branch_labels = None\n"
        f"depends_on = None\n\n\n"
        f"def upgrade() -> None:\n"
        f"    \"\"\"Pure head-merge revision: no DDL. Its purpose is to give\n"
        f"    the merged graph ONE head so 'alembic upgrade head' is\n"
        f"    unambiguous after integrating the peer branches.\"\"\"\n"
        f"    pass\n\n\n"
        f"def downgrade() -> None:\n"
        f"    \"\"\"Removing the merge point re-exposes the divergent heads.\"\"\"\n"
        f"    pass\n"
    )
    out = versions_dir / f"{new_id}_integration_head_merge.py"
    out.write_text(content)
    # Verify: the graph must now have exactly one head.
    script = ScriptDirectory.from_config(cfg)
    if len(script.get_heads()) != 1:
        out.unlink()
        raise SystemExit("emitted revision did not yield a single head")
    print(f"reconciliation revision written: {out} (heads merged: {heads})")
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="machine-readable map")
    parser.add_argument("--markdown", metavar="PATH", help="write a markdown snapshot")
    parser.add_argument(
        "--emit-reconciliation", metavar="DIR",
        help="generate a head-merge revision for DIR's current graph",
    )
    parser.add_argument(
        "--refs", nargs="*", default=None,
        help="git refs to inspect (default: HEAD + three peer branches)",
    )
    args = parser.parse_args(argv)

    if args.emit_reconciliation:
        emit_reconciliation(Path(args.emit_reconciliation))
        return 0

    refs = args.refs if args.refs else DEFAULT_REFS
    map_data = build_map(refs)
    if args.json:
        print(json.dumps(map_data, indent=1, sort_keys=True))
    else:
        print(f"heads ({len(map_data['heads'])}): {', '.join(map_data['heads'])}")
        print(
            f"content conflicts: {len(map_data['content_conflicts'])}, "
            f"ddl conflicts: {len(map_data['ddl_conflicts'])}, "
            f"data-loss risks: {len(map_data['data_loss_risks'])}"
        )
        for ref, rids in map_data["divergent_by_branch"].items():
            print(f"  divergent on {ref}: {', '.join(rids)}")
    if args.markdown:
        Path(args.markdown).write_text(render_markdown(map_data))
        print(f"markdown map written to {args.markdown}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
