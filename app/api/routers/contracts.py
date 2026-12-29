import uuid
from datetime import date

from fastapi import APIRouter, Depends, File, Form, Query, Response, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    db_session,
    get_current_user,
    require_admin,
    settings_dep,
    storage_dep,
)
from app.config import Settings
from app.db.models import User
from app.errors import AppError
from app.schemas.common import Page
from app.schemas.contracts import AssignmentResponse, ContractResponse, ContractUpdate
from app.services import contract_service
from app.services.storage import FileStorage

router = APIRouter(prefix="/contracts", tags=["contracts"])


def _parse_date(value: str | None, field: str) -> date | None:
    if value is None or value.strip() == "":
        return None
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        raise AppError("validation_error", f"{field} must be an ISO date (YYYY-MM-DD).", 422)


@router.post("", response_model=ContractResponse, status_code=201)
async def upload_contract(
    title: str = Form(...),
    vendor_name: str = Form(...),
    effective_date: str | None = Form(default=None),
    expiry_date: str | None = Form(default=None),
    file: UploadFile = File(...),
    admin: User = Depends(require_admin),
    session: AsyncSession = Depends(db_session),
    settings: Settings = Depends(settings_dep),
    storage: FileStorage = Depends(storage_dep),
) -> ContractResponse:
    content = await file.read(settings.max_upload_bytes + 1)
    contract = await contract_service.create_contract(
        session,
        admin=admin,
        settings=settings,
        storage=storage,
        title=title,
        vendor_name=vendor_name,
        effective_date=_parse_date(effective_date, "effective_date"),
        expiry_date=_parse_date(expiry_date, "expiry_date"),
        filename=file.filename or "",
        content=content,
    )
    return ContractResponse.model_validate(contract, from_attributes=True)


@router.get("", response_model=Page[ContractResponse])
async def list_contracts(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(db_session),
) -> Page[ContractResponse]:
    rows, total = await contract_service.list_contracts(session, user, limit, offset)
    return Page[ContractResponse](
        items=[ContractResponse.model_validate(c, from_attributes=True) for c in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{contract_id}", response_model=ContractResponse)
async def get_contract(
    contract_id: uuid.UUID,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(db_session),
) -> ContractResponse:
    contract = await contract_service.get_contract_or_404(session, user, contract_id)
    return ContractResponse.model_validate(contract, from_attributes=True)


@router.patch("/{contract_id}", response_model=ContractResponse)
async def patch_contract(
    contract_id: uuid.UUID,
    payload: ContractUpdate,
    admin: User = Depends(require_admin),
    session: AsyncSession = Depends(db_session),
) -> ContractResponse:
    contract = await contract_service.update_contract(
        session, contract_id, payload.model_dump(exclude_unset=True)
    )
    return ContractResponse.model_validate(contract, from_attributes=True)


@router.delete("/{contract_id}", status_code=204)
async def delete_contract(
    contract_id: uuid.UUID,
    admin: User = Depends(require_admin),
    session: AsyncSession = Depends(db_session),
    storage: FileStorage = Depends(storage_dep),
) -> Response:
    await contract_service.delete_contract(session, contract_id, storage)
    return Response(status_code=204)


@router.get("/{contract_id}/file")
async def download_contract_file(
    contract_id: uuid.UUID,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(db_session),
    storage: FileStorage = Depends(storage_dep),
) -> FileResponse:
    contract = await contract_service.get_contract_or_404(session, user, contract_id)
    key = contract.canonical_key or contract.storage_key
    try:
        path = storage.path_for(key)
    except ValueError:
        raise AppError("not_found", "Contract file not found.", 404)
    if not path.exists():
        raise AppError("not_found", "Contract file not found.", 404)
    media_type = "application/pdf" if contract.canonical_key else contract.mime_type
    filename = (
        f"contract-{contract.id}.pdf" if contract.canonical_key else contract.original_filename
    )
    return FileResponse(path, media_type=media_type, filename=filename)


@router.get("/{contract_id}/assignments", response_model=list[AssignmentResponse])
async def get_assignments(
    contract_id: uuid.UUID,
    admin: User = Depends(require_admin),
    session: AsyncSession = Depends(db_session),
) -> list[AssignmentResponse]:
    rows = await contract_service.list_assignments(session, contract_id)
    return [AssignmentResponse.model_validate(a, from_attributes=True) for a in rows]


@router.put("/{contract_id}/assignments/{reviewer_id}", status_code=204)
async def put_assignment(
    contract_id: uuid.UUID,
    reviewer_id: uuid.UUID,
    admin: User = Depends(require_admin),
    session: AsyncSession = Depends(db_session),
) -> Response:
    await contract_service.assign_reviewer(session, contract_id, reviewer_id, admin)
    return Response(status_code=204)


@router.delete("/{contract_id}/assignments/{reviewer_id}", status_code=204)
async def delete_assignment(
    contract_id: uuid.UUID,
    reviewer_id: uuid.UUID,
    admin: User = Depends(require_admin),
    session: AsyncSession = Depends(db_session),
) -> Response:
    await contract_service.unassign_reviewer(session, contract_id, reviewer_id)
    return Response(status_code=204)
