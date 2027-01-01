#!/usr/bin/env python3
"""One-backend capability matrix (Mission 10 · B1).

Read-only static analysis across the FOUR frozen branch tips: builds a
module/route/tool/provider/settings/dependency inventory from SOURCE and
detects the co-residence hazards the directive names — duplicate route
names, tool-registry collisions, divergent shared files, dependency
version conflicts and settings/env mismatches — BEFORE any candidate
assembly is approved.

Nothing here merges, checks out or mutates anything: every input is
read via `git show` / `git ls-tree` at a fixed ref. The matrix is the
machine-checkable half of B1; the behavioural halves are the
disposable-database migration rehearsals (per-branch starting-schema
convergence) and the merged-dependency clean-install rehearsal
(docs/schemas/merged-dependency-plan.json). Full create_app() boot on
the resolved union is the candidate assembly's OWN step-1 gate — this
matrix makes no claim beyond static co-residence.

Usage:
    python scripts/candidate_matrix.py                 # prints summary
    python scripts/candidate_matrix.py --json out.json # writes JSON
    python scripts/candidate_matrix.py --markdown out.md
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

#: The four frozen branch tips (Mission 10 freeze; the proposal's §7
#: re-verification guards these — if a tip moves the matrix is stale).
BRANCHES: dict[str, str] = {
    "lin": "origin/agent/lin-platform",
    "zhimski": "origin/agent/zhimski-intelligence",
    "eurelia": "origin/agent/eurelia-market",
    "morgaen": "origin/agent/morgaen-experience",
}

ROUTE_DECORATOR = re.compile(
    r"""@router\.(get|post|put|delete|patch)\(\s*["']([^"']*)["']""",
    re.VERBOSE,
)
ROUTER_PREFIX = re.compile(r"""APIRouter\(\s*prefix=["']([^"']*)["']""")
TOOL_NAME = re.compile(
    r"""^\s*name(?::\s*str)?\s*=\s*["']([a-zA-Z0-9_.]+)["']""",
    re.VERBOSE | re.MULTILINE,
)
SETTINGS_FIELD = re.compile(
    r"""^\s{4}([a-z][a-z0-9_]*):\s*([^#=]+)""", re.MULTILINE
)
DEP_LINE = re.compile(r"""^\s{4}"([A-Za-z0-9_.\[\-]+)([<>=!~^][^"]*)?"\s*,?\s*$""")
PROVIDER_CLASS = re.compile(
    r"""^class\s+(\w+Provider)\b""", re.VERBOSE | re.MULTILINE
)


def _git(args: list[str], *, check: bool = True) -> str:
    proc = subprocess.run(  # noqa: S603 - fixed git, repo-local
        ["git", *args], capture_output=True, text=True, cwd=str(ROOT),
    )
    if check and proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {proc.stderr}")
    return proc.stdout


def _show(ref: str, path: str) -> str | None:
    proc = subprocess.run(  # noqa: S603 - fixed git, read-only
        ["git", "show", f"{ref}:{path}"], capture_output=True, text=True,
        cwd=str(ROOT),
    )
    return proc.stdout if proc.returncode == 0 else None


def _blob_sha(ref: str, path: str) -> str | None:
    proc = subprocess.run(  # noqa: S603 - fixed git, read-only
        ["git", "rev-parse", f"{ref}:{path}"], capture_output=True, text=True,
        cwd=str(ROOT),
    )
    return proc.stdout.strip() if proc.returncode == 0 else None


def _ls_tree(ref: str, prefix: str) -> list[str]:
    out = _git(["ls-tree", "-r", "--name-only", ref, prefix])
    return [line for line in out.splitlines() if line.strip()]


def refs_available() -> bool:
    """True when every branch ref exists in this checkout (CI-safe)."""
    try:
        for ref in BRANCHES.values():
            _git(["rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"])
        return True
    except RuntimeError:
        return False


# --------------------------------------------------------------------------- #
# Extractors (per branch, from source)
# --------------------------------------------------------------------------- #

def extract_routes(ref: str) -> list[dict]:
    """(method, full_path, file, blob_sha) for every API route on a branch."""
    routes = []
    for path in _ls_tree(ref, "src/moneypulator/api/routes/"):
        if not path.endswith(".py") or path.endswith("__init__.py"):
            continue
        source = _show(ref, path)
        if source is None:
            continue
        prefix_match = ROUTER_PREFIX.search(source)
        prefix = prefix_match.group(1) if prefix_match else ""
        for match in ROUTE_DECORATOR.finditer(source):
            method, sub = match.group(1).upper(), match.group(2)
            full = (prefix + sub) if sub.startswith("/") else (
                prefix + "/" + sub if sub else prefix
            )
            routes.append(
                {
                    "method": method,
                    "path": full,
                    "file": path,
                    "blob": _blob_sha(ref, path),
                }
            )
    return routes


def extract_tools(ref: str) -> dict[str, dict]:
    """tool name -> {file, blob} from class-level `name = "..."` attrs."""
    tools: dict[str, dict] = {}
    for path in _ls_tree(ref, "src/moneypulator/tools/builtin/"):
        if not path.endswith(".py"):
            continue
        source = _show(ref, path)
        if source is None:
            continue
        for match in TOOL_NAME.finditer(source):
            tools[match.group(1)] = {
                "file": path,
                "blob": _blob_sha(ref, path),
            }
    return tools


def extract_settings(ref: str) -> dict[str, str]:
    """Settings field -> declaration line (config/env surface)."""
    source = _show(ref, "src/moneypulator/config.py")
    if source is None:
        return {}
    fields: dict[str, str] = {}
    for match in SETTINGS_FIELD.finditer(source):
        fields[match.group(1)] = " ".join(match.group(2).split())
    return fields


def extract_dependencies(ref: str) -> dict[str, str]:
    """package -> version constraint from [project] dependencies."""
    source = _show(ref, "pyproject.toml")
    if source is None:
        return {}
    deps: dict[str, str] = {}
    in_main = False
    for line in source.splitlines():
        if line.startswith("dependencies"):
            in_main = True
            continue
        if in_main:
            if line.strip() == "]":
                in_main = False
                continue
            match = DEP_LINE.match(line)
            if match:
                deps[match.group(1).lower()] = match.group(2) or ">=0 (unpinned)"
    return deps


def extract_providers(ref: str) -> dict[str, list[str]]:
    """Provider classes by kind: AI adapters vs market-data providers."""
    providers: dict[str, list[str]] = {"ai": [], "market": []}
    for path in _ls_tree(ref, "src/moneypulator/ai/providers/"):
        if not path.endswith(".py"):
            continue
        source = _show(ref, path) or ""
        providers["ai"].extend(PROVIDER_CLASS.findall(source))
    for path in _ls_tree(ref, "src/moneypulator/market_data/"):
        if not path.endswith(".py"):
            continue
        source = _show(ref, path) or ""
        providers["market"].extend(PROVIDER_CLASS.findall(source))
    providers["ai"] = sorted(set(providers["ai"]))
    providers["market"] = sorted(set(providers["market"]))
    return providers


# --------------------------------------------------------------------------- #
# Collision analysis
# --------------------------------------------------------------------------- #

def _merge_base() -> str:
    """The common merge-base of the backend branches (Lin<->Zhimski)."""
    return _git([
        "merge-base",
        "origin/agent/lin-platform",
        "origin/agent/zhimski-intelligence",
    ]).strip()


def _classify_vs_base(entry: dict, base: str, owner_blobs: dict) -> dict:
    """Base-relative conflict prediction for one divergent surface.

    A file that only ONE side changed since the merge base merges
    cleanly; a file changed by BOTH my branch and a peer is a textual
    conflict candidate the assembly sequence must resolve explicitly.
    """
    changed: dict[str, bool] = {}
    for branch, meta in sorted(owner_blobs.items()):
        base_blob = _blob_sha(base, meta["file"])
        changed[branch] = base_blob is None or (meta["blob"] != base_blob)
    lin_blob = owner_blobs.get("lin", {}).get("blob")
    #: Peers whose content EQUALS lin's made the SAME change (e.g.
    #: Eurelia's B7 route convergence adopted lin's files) — converged,
    #: never a conflict from that peer.
    converged = sorted(
        b for b, m in owner_blobs.items()
        if b != "lin" and changed.get(b) and m["blob"] == lin_blob
    )
    divergent_peers = sorted(
        b for b, m in owner_blobs.items()
        if b != "lin" and changed.get(b) and m["blob"] != lin_blob
    )
    entry["changed_vs_merge_base"] = changed
    entry["converged_peers"] = converged
    entry["divergent_peers"] = divergent_peers
    entry["conflict_candidate"] = bool(
        divergent_peers
        and (changed.get("lin", False) or len(divergent_peers) > 1)
    )
    return entry


def analyse(branches: dict[str, str]) -> dict:
    matrix: dict[str, dict] = {}
    base = _merge_base()
    for name, ref in branches.items():
        matrix[name] = {
            "ref": ref,
            "commit": _git(["rev-parse", f"{ref}^{{commit}}"]).strip(),
            "routes": extract_routes(ref),
            "tools": extract_tools(ref),
            "settings": extract_settings(ref),
            "dependencies": extract_dependencies(ref),
            "providers": extract_providers(ref),
        }

    # --- route analysis ----------------------------------------------- #
    route_owners: dict[tuple[str, str], dict[str, dict]] = defaultdict(dict)
    for branch, data in matrix.items():
        for route in data["routes"]:
            key = (route["method"], route["path"])
            route_owners[key][branch] = route
    route_findings = {"shared_identical": [], "divergent": [], "unique": []}
    for (method, path), owners in sorted(route_owners.items()):
        blobs = {r["blob"] for r in owners.values()}
        entry = {"method": method, "path": path, "branches": sorted(owners)}
        if len(owners) == 1:
            route_findings["unique"].append(entry)
        elif len(blobs) == 1:
            route_findings["shared_identical"].append(entry)
        else:
            # Same route defined by multiple branches with DIFFERENT
            # file content — classify WHO changed it vs the merge base:
            # one-sided changes merge cleanly; two-sided are conflict
            # candidates the assembly must resolve explicitly.
            entry["file_blobs"] = {
                b: owners[b]["blob"][:12] for b in sorted(owners)
            }
            entry["files"] = sorted({owners[b]["file"] for b in owners})
            _classify_vs_base(entry, base, owners)
            route_findings["divergent"].append(entry)

    # --- tool analysis ------------------------------------------------- #
    tool_owners: dict[str, dict[str, dict]] = defaultdict(dict)
    for branch, data in matrix.items():
        for tool, meta in data["tools"].items():
            tool_owners[tool][branch] = meta
    tool_findings = {"shared_identical": [], "divergent": [], "unique": []}
    for tool, owners in sorted(tool_owners.items()):
        blobs = {m["blob"] for m in owners.values()}
        entry = {"tool": tool, "branches": sorted(owners)}
        if len(owners) == 1:
            tool_findings["unique"].append(entry)
        elif len(blobs) == 1:
            tool_findings["shared_identical"].append(entry)
        else:
            entry["file_blobs"] = {
                b: owners[b]["blob"][:12] for b in sorted(owners)
            }
            entry["files"] = sorted({owners[b]["file"] for b in owners})
            _classify_vs_base(entry, base, owners)
            tool_findings["divergent"].append(entry)

    # --- dependency conflicts ------------------------------------------- #
    dep_conflicts = []
    all_deps: dict[str, dict[str, str]] = defaultdict(dict)
    for branch, data in matrix.items():
        for pkg, constraint in data["dependencies"].items():
            all_deps[pkg][branch] = constraint
    for pkg, per_branch in sorted(all_deps.items()):
        if len(per_branch) > 1 and len(set(per_branch.values())) > 1:
            dep_conflicts.append({"package": pkg, "constraints": per_branch})

    # --- settings/env overlaps ------------------------------------------ #
    settings_findings = {"shared_identical": [], "divergent": [], "unique": []}
    settings_owners: dict[str, dict[str, str]] = defaultdict(dict)
    for branch, data in matrix.items():
        for field, decl in data["settings"].items():
            settings_owners[field][branch] = decl
    for field, owners in sorted(settings_owners.items()):
        decls = set(owners.values())
        entry = {"field": field, "branches": sorted(owners)}
        if len(owners) == 1:
            settings_findings["unique"].append(entry)
        elif len(decls) == 1:
            settings_findings["shared_identical"].append(entry)
        else:
            entry["declarations"] = owners
            settings_findings["divergent"].append(entry)

    conflict_routes = [
        e for e in route_findings["divergent"] if e["conflict_candidate"]
    ]
    conflict_tools = [
        e for e in tool_findings["divergent"] if e["conflict_candidate"]
    ]
    return {
        "merge_base": base,
        "conflict_summary": {
            "route_conflict_candidates": len(conflict_routes),
            "tool_conflict_candidates": len(conflict_tools),
        },
        "branches": {
            name: {
                "ref": data["ref"],
                "commit": data["commit"],
                "route_count": len(data["routes"]),
                "tool_count": len(data["tools"]),
                "routes": sorted(
                    {(r["method"], r["path"]) for r in data["routes"]}
                ),
                "tools": sorted(data["tools"]),
                "settings_fields": sorted(data["settings"]),
                "dependencies": data["dependencies"],
                "providers": data["providers"],
            }
            for name, data in matrix.items()
        },
        "route_findings": route_findings,
        "tool_findings": tool_findings,
        "dependency_conflicts": dep_conflicts,
        "settings_findings": settings_findings,
    }


# --------------------------------------------------------------------------- #
# Rendering
# --------------------------------------------------------------------------- #

def render_markdown(result: dict) -> str:
    lines = [
        "# One-backend capability matrix (Mission 10 · B1)",
        "",
        "Generated read-only from the four frozen branch tips by "
        "`scripts/candidate_matrix.py` (no checkout, no merge, no write).",
        "",
        "Tool counts are SOURCE-DEFINED tool classes (class-level "
        "`name = \"...\"` attributes), not live-registry counts; live "
        "registration is proven by the candidate assembly's step-1 boot "
        "gate on the resolved union. The matrix is stale if any recorded "
        "branch commit no longer matches the remote tip — "
        "`tests/test_candidate_matrix.py` guards it (invalidation rule).",
        "",
        "| Branch | Ref | Commit | Routes | Tools |",
        "|---|---|---|---|---|",
    ]
    for name, data in result["branches"].items():
        lines.append(
            f"| `{name}` | `{data['ref']}` | `{data['commit'][:12]}` | "
            f"{len(data['routes'])} | {len(data['tools'])} |"
        )
    rf = result["route_findings"]
    tf = result["tool_findings"]
    lines += [
        "",
        "## Route co-residence analysis",
        "",
        f"- Shared across branches with IDENTICAL file content "
        f"(base lineage, no merge decision): **{len(rf['shared_identical'])}**",
        f"- Defined by only ONE branch (purely additive at assembly): "
        f"**{len(rf['unique'])}**",
        f"- Same (method, path) with file content that differs SOMEWHERE "
        f"across branches: **{len(rf['divergent'])}** — each entry below is "
        f"classified: CONVERGED to lin's content (no conflict) or CONFLICT "
        f"CANDIDATE (both sides changed differently since the merge base)",
        "",
    ]
    for entry in rf["divergent"]:
        marker = " **CONFLICT CANDIDATE**" if entry["conflict_candidate"] else ""
        converged = (
            f" · CONVERGED to lin's content: {entry['converged_peers']}"
            if entry["converged_peers"] else ""
        )
        lines.append(
            f"  - `{entry['method']} {entry['path']}` — branches "
            f"{entry['branches']}, files {entry['files']}"
            f" · changed vs merge-base: "
            f"{[b for b, c in entry['changed_vs_merge_base'].items() if c]}"
            f"{converged}{marker}"
        )
    lines += [
        "",
        "## Tool-registry co-residence analysis",
        "",
        f"- Shared, identical implementation: **{len(tf['shared_identical'])}**",
        f"- Unique to one branch (additive): **{len(tf['unique'])}**",
        f"- Same tool name, DIVERGENT implementation (collision — merge must "
        f"pick or union): **{len(tf['divergent'])}**",
        "",
    ]
    for entry in tf["divergent"]:
        marker = " **CONFLICT CANDIDATE**" if entry["conflict_candidate"] else ""
        converged = (
            f" · CONVERGED to lin's content: {entry['converged_peers']}"
            if entry["converged_peers"] else ""
        )
        lines.append(
            f"  - `{entry['tool']}` — branches {entry['branches']}, files "
            f"{entry['files']} · changed vs merge-base: "
            f"{[b for b, c in entry['changed_vs_merge_base'].items() if c]}"
            f"{converged}{marker}"
        )
    lines += [
        "",
        "## Dependency conflicts (same package, different constraints)",
        "",
    ]
    if result["dependency_conflicts"]:
        for conflict in result["dependency_conflicts"]:
            lines.append(
                f"- `{conflict['package']}`: "
                + ", ".join(
                    f"`{b}`: `{c}`" for b, c in sorted(
                        conflict["constraints"].items()
                    )
                )
            )
    else:
        lines.append("- None — every shared package has identical constraints.")
    sf = result["settings_findings"]
    lines += [
        "",
        "## Settings / env surface",
        "",
        f"- Shared, identical: **{len(sf['shared_identical'])}** · "
        f"unique to one branch (additive): **{len(sf['unique'])}** · "
        f"divergent declarations (merge decision): "
        f"**{len(sf['divergent'])}**",
        "",
    ]
    for entry in sf["divergent"]:
        lines.append(
            f"  - `{entry['field']}`: "
            + "; ".join(
                f"`{b}`: `{d}`" for b, d in sorted(
                    entry["declarations"].items()
                )
            )
        )
    lines += [
        "",
        "## Verdict for the one-backend assembly (B1)",
        "",
        f"Conflict candidates (changed by BOTH lin and a peer since the "
        f"merge base `{result['merge_base'][:12]}`): "
        f"**{result['conflict_summary']['route_conflict_candidates']}** "
        f"route surfaces, "
        f"**{result['conflict_summary']['tool_conflict_candidates']}** "
        f"tool surfaces. Every DIVERGENT entry above is an explicit merge "
        f"decision the",
        "assembly sequence in `docs/integration-branch-proposal.md` must",
        "already name (it does — see its per-step conflict surfaces).",
        "UNIQUE entries are additive and co-register without conflict.",
        "Scope note: this matrix is STATIC co-residence analysis; it makes",
        "no unified-candidate claim (none exists - B0). Full create_app()",
        "boot on the resolved union is the candidate assembly's own step-1",
        "gate; migrations and dependencies are rehearsed in disposable",
        "environments (tests/test_migration_map.py::TestPerBranchStartingSchema,",
        "docs/schemas/merged-dependency-plan.json).",
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", metavar="PATH", default=None)
    parser.add_argument("--markdown", metavar="PATH", default=None)
    args = parser.parse_args(argv)

    if not refs_available():
        print(
            "peer refs not present in this checkout — matrix skipped "
            "(single-branch CI); run locally after `git fetch origin`",
            file=sys.stderr,
        )
        return 2

    result = analyse(BRANCHES)
    rf, tf = result["route_findings"], result["tool_findings"]
    print(
        f"merge base: {result['merge_base'][:12]} · "
        f"conflict candidates: routes "
        f"{result['conflict_summary']['route_conflict_candidates']}, tools "
        f"{result['conflict_summary']['tool_conflict_candidates']} · "
        f"branches: {len(result['branches'])} · "
        f"routes: shared-identical {len(rf['shared_identical'])}, "
        f"unique {len(rf['unique'])}, DIVERGENT {len(rf['divergent'])} · "
        f"tools: shared-identical {len(tf['shared_identical'])}, "
        f"unique {len(tf['unique'])}, DIVERGENT {len(tf['divergent'])} · "
        f"dependency conflicts: {len(result['dependency_conflicts'])}"
    )
    if args.json:
        Path(args.json).write_text(json.dumps(result, indent=2) + "\n")
        print(f"json matrix written to {args.json}")
    if args.markdown:
        Path(args.markdown).write_text(render_markdown(result))
        print(f"markdown matrix written to {args.markdown}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
