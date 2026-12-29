from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import db_session, get_current_user, settings_dep
from app.config import Settings
from app.db.models import User
from app.schemas.auth import LoginRequest, MeResponse, RegisterRequest, TokenResponse
from app.security.rate_limit import safe_ip
from app.services import auth_service

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/register", response_model=MeResponse, status_code=201)
async def register(
    payload: RegisterRequest,
    session: AsyncSession = Depends(db_session),
) -> MeResponse:
    user = await auth_service.register_reviewer(
        session, payload.email, payload.password, payload.full_name
    )
    return MeResponse(**auth_service.user_me(user))


@router.post("/login", response_model=TokenResponse)
async def login(
    payload: LoginRequest,
    request: Request,
    session: AsyncSession = Depends(db_session),
    settings: Settings = Depends(settings_dep),
) -> TokenResponse:
    ip = safe_ip(request.client.host if request.client else None)
    user = await auth_service.authenticate_user(
        session, payload.email, payload.password, ip, settings
    )
    token, expires_in = auth_service.issue_token(user, settings)
    return TokenResponse(access_token=token, token_type="bearer", expires_in=expires_in)


@router.get("/me", response_model=MeResponse)
async def me(user: User = Depends(get_current_user)) -> MeResponse:
    return MeResponse(**auth_service.user_me(user))
