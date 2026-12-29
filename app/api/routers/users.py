from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import db_session, require_admin
from app.db.models import User
from app.errors import AppError
from app.schemas.auth import UserSummary
from app.schemas.common import Page
from app.services import contract_service

router = APIRouter(prefix="/users", tags=["users"])


@router.get("", response_model=Page[UserSummary])
async def list_users(
    role: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    admin: User = Depends(require_admin),
    session: AsyncSession = Depends(db_session),
) -> Page[UserSummary]:
    if role not in (None, "reviewer"):
        raise AppError("validation_error", "Only role=reviewer is supported.", 422)
    rows, total = await contract_service.list_active_reviewers(session, limit, offset)
    return Page[UserSummary](
        items=[
            UserSummary(id=u.id, email=u.email, full_name=u.full_name, role=u.role.value)
            for u in rows
        ],
        total=total,
        limit=limit,
        offset=offset,
    )
