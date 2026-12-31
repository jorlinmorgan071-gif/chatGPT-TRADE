"""API router assembly (mounted at application root)."""

from __future__ import annotations

from fastapi import APIRouter

from . import (
    agents,
    ai,
    auth,
    conversations,
    files,
    health,
    memories,
    mission_jobs,
    missions,
    telemetry,
    tools,
)

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(conversations.router)
api_router.include_router(memories.router)
api_router.include_router(agents.router)
api_router.include_router(tools.router)
api_router.include_router(missions.router)
api_router.include_router(mission_jobs.router)
api_router.include_router(files.router)
api_router.include_router(ai.router)
api_router.include_router(telemetry.router)
