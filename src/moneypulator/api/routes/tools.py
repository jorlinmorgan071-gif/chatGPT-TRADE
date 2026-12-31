"""Tool discovery and direct invocation endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from ...common import new_trace_id
from ...errors import AppError
from ...security.auth import Principal
from ...security.permissions import Permission
from ...tools.types import ToolContext
from ..deps import DbDep, committing, require
from ..schemas import InvokeToolRequest, InvokeToolResponse, ToolOut

router = APIRouter(prefix="/api/v1/tools", tags=["tools"])


@router.get(
    "",
    response_model=list[ToolOut],
    summary="Discovery with honest statuses (unavailable tools are never listed as operational).",
    dependencies=[Depends(require(Permission.TOOLS_READ))],
)
def list_tools(request: Request) -> list[ToolOut]:
    registry = request.app.state.tools
    return [
        ToolOut(
            name=d.name,
            description=d.description,
            status=str(d.status),
            required_permissions=d.required_permissions,
            input_schema=d.input_schema,
        )
        for d in registry.list_descriptors()
    ]


@router.post(
    "/{tool_name}/invoke",
    response_model=InvokeToolResponse,
    dependencies=[Depends(require(Permission.TOOLS_INVOKE))],
)
@committing
def invoke_tool(
    tool_name: str,
    body: InvokeToolRequest,
    request: Request,
    db: DbDep,
) -> InvokeToolResponse:
    registry = request.app.state.tools
    principal: Principal = request.state.principal
    ctx = ToolContext(
        user_id=principal.user_id,
        permissions=principal.permissions,
        trace_id=new_trace_id(),
        db=db,
        bus=request.app.state.bus,
        settings=request.app.state.settings,
    )
    try:
        output = registry.invoke(tool_name, body.input, ctx)
    except AppError:
        # The registry records the failed execution in this request's session;
        # commit so the failure evidence survives, then surface the error.
        db.commit()
        raise
    return InvokeToolResponse(tool=tool_name, status="succeeded", output=output)
