"""Application factory: wiring, migrations, registries and graceful shutdown.

``create_app`` builds a fully functioning application instance from explicit
settings (used by production, tests and any future entrypoints alike).
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any

from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from fastapi import FastAPI

from . import __version__
from .agents.builtin import register_builtin_agents
from .agents.registry import AgentRegistry
from .api.errors import install_error_handlers
from .api.middleware import RateLimitMiddleware, RequestContextMiddleware
from .api.routes import api_router
from .config import Settings
from .db.session import build_engine, build_session_factory
from .events.bus import EventBus
from .events.store import EventStore, attach_default_subscribers
from .logging import configure_logging, get_logger
from .memory.service import MemoryService
from .observability.health import HealthService
from .orchestration.engine import Orchestrator
from .orchestration.workflows import WORKFLOWS
from .security.auth import SecurityService
from .security.rate_limit import RateLimiter
from .tools.builtin import register_builtin_tools
from .tools.registry import ToolRegistry

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

log = get_logger("moneypulator.app")

_PROJECT_ROOT = Path(__file__).resolve().parents[2]


def run_migrations(database_url: str) -> None:
    """Execute ``alembic upgrade head`` programmatically against the given URL."""
    alembic_ini = _PROJECT_ROOT / "alembic.ini"
    if not alembic_ini.exists():
        # Editable install from a source checkout keeps both files together;
        # a missing alembic.ini means the deployment layout is broken.
        raise RuntimeError(f"alembic.ini not found at {alembic_ini}")
    cfg = AlembicConfig(str(alembic_ini))
    cfg.set_main_option("script_location", str(_PROJECT_ROOT / "alembic"))
    cfg.attributes["db_url"] = database_url
    alembic_command.upgrade(cfg, "head")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()

    # ---- Data layer ------------------------------------------------------- #
    engine = build_engine(settings.database_url)
    session_factory = build_session_factory(engine)
    if settings.run_migrations:
        run_migrations(settings.database_url)

    # Alembic's fileConfig reconfigures the root logger; install the platform's
    # JSON logging AFTER migrations so it wins.
    configure_logging(settings.log_level)

    # ---- Events ----------------------------------------------------------- #
    bus = EventBus()
    attach_default_subscribers(bus, session_factory)
    event_store = EventStore(session_factory)

    # ---- Registries & services -------------------------------------------- #
    tools = ToolRegistry(
        default_timeout_seconds=settings.tool_timeout_seconds,
        session_factory=session_factory,
    )
    register_builtin_tools(tools, settings)

    agents = AgentRegistry(session_factory, bus)
    register_builtin_agents(agents, tools)

    security = SecurityService(bus)
    memory = MemoryService()
    orchestrator = Orchestrator(
        workflows=WORKFLOWS,
        agents=agents,
        tools=tools,
        session_factory=session_factory,
        bus=bus,
        settings=settings,
    )
    health = HealthService(
        engine=engine, settings=settings, tools=tools, agents=agents
    )
    rate_limiter = RateLimiter(settings)

    # ---- Bootstrap -------------------------------------------------------- #
    if settings.bootstrap_admin_token:
        with session_factory() as session:
            principal = security.bootstrap_admin(session, settings.bootstrap_admin_token)
            session.commit()
        log.info("bootstrap admin ready", extra={"admin_user_id": principal.user_id})

    # ---- HTTP application -------------------------------------------------- #
    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        log.info(
            "moneypulator starting",
            extra={"config": settings.summary(), "version": __version__},
        )
        yield
        engine.dispose()
        log.info("moneypulator stopped (database connections disposed)")

    app = FastAPI(
        title=settings.app_name,
        version=__version__,
        description=(
            "Core platform services for Moneypulator: agent registry, tool "
            "registry, orchestration, memory engine, events and security."
        ),
        lifespan=lifespan,
        docs_url="/docs",
        openapi_url="/openapi.json",
    )

    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = session_factory
    app.state.bus = bus
    app.state.event_store = event_store
    app.state.tools = tools
    app.state.agents = agents
    app.state.security = security
    app.state.memory = memory
    app.state.orchestrator = orchestrator
    app.state.health = health
    app.state.rate_limiter = rate_limiter

    app.add_middleware(RateLimitMiddleware)
    app.add_middleware(RequestContextMiddleware)
    # CORS is strictly opt-in: with no configured origins no middleware is
    # installed and cross-origin browser requests behave exactly as before.
    # Added last so it wraps the stack (preflight OPTIONS is answered before
    # rate limiting and auth, which is what browser clients require).
    if settings.cors_origin_list:
        from fastapi.middleware.cors import CORSMiddleware

        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origin_list,
            allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
            # Bearer-token API: no cookies, so credentials stay off.
            allow_credentials=False,
        )
    install_error_handlers(app)
    app.include_router(api_router)

    return app


def config_summary_for_docs() -> dict[str, Any]:  # pragma: no cover - dev helper
    return Settings().summary()
