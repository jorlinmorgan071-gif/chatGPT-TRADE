"""Agent registry endpoints: discovery, registration, lifecycle, heartbeat."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from ...security.permissions import Permission
from ..deps import DbDep, PrincipalDep, require
from ..schemas import AgentOut, RegisterAgentRequest

router = APIRouter(
    prefix="/api/v1/agents",
    tags=["agents"],
    dependencies=[Depends(require(Permission.AGENTS_READ))],
)


@router.get("", response_model=list[AgentOut])
async def list_agents(request: Request) -> list[AgentOut]:
    registry = request.app.state.agents
    return [_out(a.descriptor()) for a in registry.list_agents()]


@router.get("/{agent_id}", response_model=AgentOut)
async def get_agent(agent_id: str, request: Request) -> AgentOut:
    registry = request.app.state.agents
    agent = registry.get(agent_id)
    return _out(agent.descriptor())


@router.post(
    "",
    status_code=201,
    summary="Register an agent descriptor (no execution client: status will be 'unavailable').",
    dependencies=[Depends(require(Permission.AGENTS_WRITE))],
)
async def register_agent(body: RegisterAgentRequest, request: Request) -> AgentOut:
    registry = request.app.state.agents
    agent = registry.register(body)
    return _out(agent.descriptor())


@router.delete(
    "/{agent_id}",
    status_code=204,
    dependencies=[Depends(require(Permission.AGENTS_WRITE))],
)
async def deregister_agent(agent_id: str, request: Request) -> None:
    request.app.state.agents.deregister(agent_id)


@router.post(
    "/{agent_id}/heartbeat",
    status_code=204,
    summary="Signal agent liveness; stale heartbeats degrade status.",
)
async def heartbeat(agent_id: str, request: Request, principal: PrincipalDep, db: DbDep) -> None:
    request.app.state.agents.heartbeat(agent_id)


def _out(descriptor: dict) -> AgentOut:
    return AgentOut(
        agent_id=descriptor["agent_id"],
        name=descriptor["name"],
        description=descriptor["description"],
        capabilities=descriptor["capabilities"],
        version=descriptor["version"],
        status=descriptor["status"],
        is_builtin=descriptor["is_builtin"],
        execution_count=descriptor["execution_count"],
        failure_count=descriptor["failure_count"],
        registered_at=descriptor["registered_at"],
        last_heartbeat_at=descriptor["last_heartbeat_at"],
    )
