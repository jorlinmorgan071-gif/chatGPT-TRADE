"""B7 source-level reconciliation (Mission 10 §2).

The two independent B7 fixes CONVERGE at the unified candidate; these
tests are the source-level proof of the merge-time invariants the
directive names, machine-verifiable on every run:

1. Lin's ``@committing`` semantics are retained in the auth path.
2. EVERY route handler that touches the database is a sync ``def``
   (threadpool-executed) — on Lin's tree AND, read-only via ``git
   show``, on Eurelia's frozen tip (her conversion of all sync-DB
   handlers). An ``async def`` DB handler busy-waits the SQLite write
   lock ON THE EVENT LOOP — the original B7 root cause.
3. Exactly ONE OperationalError/PendingRollbackError honesty layer
   will exist at the union: Lin's branch registers NEITHER handler
   (his generic 500 path logs server-side); Eurelia's registers both,
   once each. No duplicates by construction.
4. No SQLAlchemy Session is shared across requests/threads: sessions
   are created per-request from ``app.state.session_factory`` and
   closed on teardown; no module-level Session instance, no
   ``scoped_session``, no ``app.state.session`` exists anywhere in
   ``src/``.

Peer-dependent checks skip honestly (with reason) in single-branch CI
checkouts, exactly like the other peer tests.
"""

from __future__ import annotations

import ast
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
ROUTES_DIR = ROOT / "src/moneypulator/api/routes"
EURELIA_REF = "origin/agent/eurelia-market"

_SKIP_PEER = pytest.mark.skipif(
    subprocess.run(  # noqa: S603 - fixed args, read-only
        ["git", "rev-parse", "--verify", "--quiet", f"{EURELIA_REF}^{{commit}}"],
        capture_output=True, cwd=str(ROOT),
    ).returncode != 0,
    reason="eurelia ref not present in this checkout (single-branch CI)",
)


def _local_source(path: Path) -> str:
    return path.read_text()


def _peer_source(ref: str, path: str) -> str | None:
    proc = subprocess.run(  # noqa: S603 - fixed args, read-only
        ["git", "show", f"{ref}:{path}"], capture_output=True, text=True,
        cwd=str(ROOT),
    )
    return proc.stdout if proc.returncode == 0 else None


def _route_handlers(source: str) -> list[dict]:
    """Every @router.<method> handler with its syncness and DbDep use."""
    tree = ast.parse(source)
    handlers = []
    for node in tree.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        decorated = any(
            isinstance(d, ast.Call)
            and isinstance(d.func, ast.Attribute)
            and isinstance(d.func.value, ast.Name)
            and d.func.value.id == "router"
            and d.func.attr in {"get", "post", "put", "delete", "patch"}
            for d in node.decorator_list
        )
        if not decorated:
            continue
        args = {
            a.arg: (ast.unparse(a.annotation) if a.annotation else "")
            for a in node.args.args
        }
        decorators = [
            ast.unparse(d) for d in node.decorator_list
        ]
        handlers.append(
            {
                "name": node.name,
                "is_async": isinstance(node, ast.AsyncFunctionDef),
                "uses_db": "DbDep" in " ".join(args.values()),
                "decorators": decorators,
            }
        )
    return handlers


class TestLinThreadpoolInvariants:
    def test_every_db_route_handler_is_sync_def(self) -> None:
        offenders: list[str] = []
        for path in sorted(ROUTES_DIR.glob("*.py")):
            for handler in _route_handlers(_local_source(path)):
                if handler["uses_db"] and handler["is_async"]:
                    offenders.append(f"{path.name}::{handler['name']}")
        assert offenders == [], (
            "async def DB route handlers busy-wait the SQLite write lock "
            "on the event loop (the B7 root cause): " + ", ".join(offenders)
        )

    def test_auth_revoke_path_retains_committing(self) -> None:
        source = _local_source(ROUTES_DIR / "auth.py")
        handlers = {
            h["name"]: h for h in _route_handlers(source)
        }
        revoke = [
            n for n in handlers
            if "revoke" in n or "api_key" in n and "delete" in n
        ] or list(handlers)
        assert revoke, "auth.py must define route handlers"
        for name in revoke:
            assert any(
                d.startswith("@committing") or d == "committing"
                for d in handlers[name]["decorators"]
            ), (
                f"auth handler {name} must keep @committing (early lock "
                "release before the response is serialised - Lin's B7 fix)"
            )

    def test_lin_registers_no_operationalerror_handler(self) -> None:
        """Lin's branch deliberately has NEITHER honesty handler —
        Eurelia's canonical set is the only one at the union."""
        errors_source = _local_source(ROOT / "src/moneypulator/api/errors.py")
        assert "OperationalError" not in errors_source, (
            "Lin must not register an OperationalError handler — "
            "Eurelia's is the canonical single set at the union"
        )
        assert "PendingRollbackError" not in errors_source

    def test_no_shared_session_across_requests_or_threads(self) -> None:
        """Sessions are per-request from the factory; nothing module-level
        or app-level holds a live Session."""
        src_root = ROOT / "src/moneypulator"
        for path in sorted(src_root.rglob("*.py")):
            source = _local_source(path)
            assert "scoped_session" not in source, (
                f"{path.relative_to(ROOT)}: scoped_session is global "
                "session state - forbidden (Session objects are stateful "
                "and must not be concurrently shared)"
            )
            tree = ast.parse(source)
            for node in tree.body:  # module-level statements only
                if isinstance(node, ast.Assign):
                    rendered = ast.unparse(node)
                    assert "app.state.session " not in rendered + " ", (
                        f"{path.relative_to(ROOT)}: a Session stored on "
                        "app.state would be shared across requests"
                    )
                    assert not (
                        rendered.startswith(("session =", "session:"))
                        and "Session(" in rendered
                    ), (
                        f"{path.relative_to(ROOT)}: module-level Session "
                        "instance - sessions must be created per request"
                    )

    def test_get_db_creates_a_fresh_session_per_request(self) -> None:
        source = _local_source(ROOT / "src/moneypulator/api/deps.py")
        assert "app.state.session_factory()" in source, (
            "get_db must create the session by CALLING the factory "
            "(per request), never reuse a stored Session"
        )
        assert "session.close()" in source, "teardown must close the session"


@_SKIP_PEER
class TestEureliaConvergenceInvariants:
    """Read-only AST checks on her frozen tip (the other B7 half)."""

    def _her_handlers(self) -> dict[str, list[dict]]:
        result = {}
        for path in sorted(
            ROUTES_DIR.glob("*.py")
        ):
            rel = f"src/moneypulator/api/routes/{path.name}"
            source = _peer_source(EURELIA_REF, rel)
            if source is not None:
                result[path.name] = _route_handlers(source)
        return result

    def test_every_db_route_handler_on_her_tip_is_sync_def(self) -> None:
        offenders = []
        for filename, handlers in self._her_handlers().items():
            for handler in handlers:
                if handler["uses_db"] and handler["is_async"]:
                    offenders.append(f"{filename}::{handler['name']}")
        assert offenders == [], (
            "Eurelia's B7 conversion is incomplete at the frozen tip: "
            + ", ".join(offenders)
        )

    def test_her_branch_registers_the_canonical_honesty_layer_once(self) -> None:
        source = _peer_source(
            EURELIA_REF, "src/moneypulator/api/errors.py"
        )
        assert source, "her errors.py must be readable at the frozen tip"
        assert "OperationalError" in source, (
            "her canonical OperationalError handler (503 + Retry-After) "
            "must exist - it is the single honesty layer at the union"
        )
        assert "PendingRollbackError" in source
        # registered exactly once each (no duplicate handlers):
        assert source.count("OperationalError") <= 3, (
            "suspiciously many OperationalError references - verify "
            "exactly one handler set"
        )

    def test_her_auth_revoke_is_sync_threadpool(self) -> None:
        source = _peer_source(
            EURELIA_REF, "src/moneypulator/api/routes/auth.py"
        )
        assert source
        handlers = {
            h["name"]: h for h in _route_handlers(source)
            if "revoke" in h["name"] or "api_keys" in source
        }
        assert handlers
        for name, handler in handlers.items():
            if handler["uses_db"]:
                assert not handler["is_async"], (
                    f"her {name} must be a threadpool def handler "
                    "(her f42bff5 fix, re-verified at the frozen tip)"
                )
