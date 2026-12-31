"""Health endpoints - honest liveness and readiness."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from ...common import utcnow

router = APIRouter(tags=["health"])


@router.get("/health/live", summary="Process liveness (always cheap, never probes)")
async def live() -> dict:
    return {"status": "alive", "at": utcnow().isoformat(timespec="milliseconds")}


@router.get("/health/ready", summary="Readiness with per-component honest status")
async def ready(request: Request) -> JSONResponse:
    health = request.app.state.health
    http_status, payload = health.readiness()
    return JSONResponse(status_code=http_status, content=payload)
