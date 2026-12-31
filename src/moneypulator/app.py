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
from .agents.ai_runtime import AgentRuntime
from .agents.builtin import register_builtin_agents
from .agents.registry import AgentRegistry
from .ai.providers import build_providers
from .ai.roster import load_roster
from .ai.router import AIRouter
from .ai.service import AIService
from .api.errors import install_error_handlers
from .api.middleware import RateLimitMiddleware, RequestContextMiddleware
from .api.routes import api_router
from .config import Settings
from .db.session import build_engine, build_session_factory
from .events.bus import EventBus
from .events.store import EventStore, attach_default_subscribers
from .files.intake import FileIntake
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

    from sqlalchemy.engine import Engine
    from sqlalchemy.orm import Session, sessionmaker

    from .agents.registry import AgentRegistry
    from .ai.router import AIRouter
    from .ai.service import AIService
    from .events.bus import EventBus
    from .events.store import EventStore
    from .files.intake import FileIntake
    from .memory.service import MemoryService
    from .observability.health import HealthService
    from .orchestration.engine import Orchestrator
    from .security.auth import SecurityService
    from .security.rate_limit import RateLimiter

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


class PlatformServices:
    """Fully wired platform services, independent of the HTTP layer.

    ``create_app`` wraps this in FastAPI; the mission worker uses it
    directly. Field types match ``app.state.*`` one-to-one.
    """

    def __init__(
        self,
        *,
        settings: Settings,
        engine: Engine,
        session_factory: sessionmaker[Session],
        bus: EventBus,
        event_store: EventStore,
        tools: ToolRegistry,
        agents: AgentRegistry,
        security: SecurityService,
        memory: MemoryService,
        orchestrator: Orchestrator,
        health: HealthService,
        rate_limiter: RateLimiter,
        ai_router: AIRouter,
        ai_service: AIService,
        file_intake: FileIntake,
        agent_runtime: AgentRuntime,
    ) -> None:
        self.settings = settings
        self.engine = engine
        self.session_factory = session_factory
        self.bus = bus
        self.event_store = event_store
        self.tools = tools
        self.agents = agents
        self.security = security
        self.memory = memory
        self.orchestrator = orchestrator
        self.health = health
        self.rate_limiter = rate_limiter
        self.ai_router = ai_router
        self.ai_service = ai_service
        self.file_intake = file_intake
        self.agent_runtime = agent_runtime


def build_platform(settings: Settings) -> PlatformServices:
    """Wire the full platform WITHOUT the HTTP layer.

    Used by ``create_app`` (API server) and by the mission worker CLI -
    one wiring, two processes.
    """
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
    ai_router = AIRouter(
        load_roster(settings.ai_roster_file),
        build_providers(settings),
        settings=settings,
    )
    ai_service = AIService(ai_router, bus)

    file_intake = FileIntake(settings, bus)

    tools = ToolRegistry(
        default_timeout_seconds=settings.tool_timeout_seconds,
        session_factory=session_factory,
    )
    register_builtin_tools(
        tools, settings, file_intake=file_intake, ai_service=ai_service
    )

    agent_runtime = AgentRuntime(
        settings=settings,
        ai_service=ai_service,
        tools=tools,
        session_factory=session_factory,
        memory=MemoryService(),
        bus=bus,
    )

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
        engine=engine, settings=settings, tools=tools, agents=agents,
        session_factory=session_factory, ai_router=ai_router,
    )
    rate_limiter = RateLimiter(settings)

    platform = PlatformServices(
        settings=settings,
        engine=engine,
        ai_router=ai_router,
        ai_service=ai_service,
        file_intake=file_intake,
        agent_runtime=agent_runtime,
        session_factory=session_factory,
        bus=bus,
        event_store=event_store,
        tools=tools,
        agents=agents,
        security=security,
        memory=memory,
        orchestrator=orchestrator,
        health=health,
        rate_limiter=rate_limiter,
    )

    # ---- Bootstrap -------------------------------------------------------- #
    if settings.bootstrap_admin_token:
        with session_factory() as session:
            principal = security.bootstrap_admin(session, settings.bootstrap_admin_token)
            session.commit()
        log.info("bootstrap admin ready", extra={"admin_user_id": principal.user_id})

    return platform


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    platform = build_platform(settings)
    engine = platform.engine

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

    app.state.settings = platform.settings
    app.state.engine = platform.engine
    app.state.session_factory = platform.session_factory
    app.state.bus = platform.bus
    app.state.event_store = platform.event_store
    app.state.tools = platform.tools
    app.state.agents = platform.agents
    app.state.security = platform.security
    app.state.memory = platform.memory
    app.state.orchestrator = platform.orchestrator
    app.state.health = platform.health
    app.state.rate_limiter = platform.rate_limiter
    app.state.ai_router = platform.ai_router
    app.state.ai_service = platform.ai_service
    app.state.file_intake = platform.file_intake
    app.state.agent_runtime = platform.agent_runtime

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
