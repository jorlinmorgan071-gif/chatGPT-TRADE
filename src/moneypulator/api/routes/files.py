"""File intake endpoints: signature-validated upload, listing, purge.

Upload goes through multipart (tools take JSON inputs); extraction is
performed by the file.* TOOLS with the full registry contract.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Request, UploadFile

from ...security.permissions import Permission
from ..deps import DbDep, PrincipalDep, committing, require

router = APIRouter(prefix="/api/v1/files", tags=["files"])


@router.post(
    "",
    status_code=201,
    dependencies=[Depends(require(Permission.FILES_WRITE))],
    summary="Secure intake: signature-validated, user-isolated, size-limited.",
)
@committing
def upload_file(
    request: Request,
    db: DbDep,
    principal: PrincipalDep,
    file: UploadFile = File(...),  # noqa: B008 - FastAPI idiom
) -> dict:
    # Sync handler (threadpool): no sync DB work on the event loop. The
    # spooled temp file is read synchronously via its raw file object.
    limit = request.app.state.settings.files_max_bytes
    # Bounded read: at most one byte over the limit reaches memory; the
    # intake's own size check rejects (and audits) oversize uploads.
    data = file.file.read(limit + 1)
    row = request.app.state.file_intake.accept(
        db,
        user_id=principal.user_id,
        data=data,
        declared_name=file.filename or "unnamed",
    )
    return _out(row)


@router.get(
    "",
    dependencies=[Depends(require(Permission.FILES_READ))],
)
def list_files(request: Request, db: DbDep, principal: PrincipalDep) -> dict:
    rows = request.app.state.file_intake.list_user_files(
        db, user_id=principal.user_id
    )
    return {"items": [_out(row) for row in rows], "count": len(rows)}


@router.delete(
    "/{file_id}",
    status_code=204,
    dependencies=[Depends(require(Permission.FILES_WRITE))],
)
@committing
def purge_file(
    file_id: str, request: Request, db: DbDep, principal: PrincipalDep
) -> None:
    request.app.state.file_intake.purge_user_file(
        db, user_id=principal.user_id, file_id=file_id
    )


def _out(row) -> dict:
    return {
        "file_id": row.id,
        "name": row.declared_name,
        "mime_type": row.mime_type,
        "size_bytes": row.size_bytes,
        "sha256": row.sha256,
        "expires_at": row.expires_at,
        "created_at": row.created_at,
        "purged": row.status == "purged",
    }
