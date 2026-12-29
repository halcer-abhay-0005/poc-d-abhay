from collections.abc import AsyncIterator

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.db.enums import UserRole
from app.db.models import User
from app.db.session import get_session_factory, set_app_user
from app.errors import AppError
from app.providers import build_embedding_provider
from app.providers.base import EmbeddingProvider
from app.security.tokens import decode_access_token
from app.services.storage import FileStorage, get_storage

bearer_scheme = HTTPBearer(auto_error=False)


async def db_session() -> AsyncIterator[AsyncSession]:
    factory = get_session_factory()
    async with factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


def settings_dep() -> Settings:
    return get_settings()


def embedding_provider_dep(settings: Settings = Depends(settings_dep)) -> EmbeddingProvider:
    return build_embedding_provider(settings)


def storage_dep(settings: Settings = Depends(settings_dep)) -> FileStorage:
    return get_storage(settings)


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    session: AsyncSession = Depends(db_session),
    settings: Settings = Depends(settings_dep),
) -> User:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise AppError("unauthenticated", "Authentication required.", 401)
    payload = decode_access_token(credentials.credentials, settings)
    user = await session.scalar(select(User).where(User.id == payload["sub"]))
    if user is None or not user.is_active:
        raise AppError("invalid_token", "Invalid or expired access token.", 401)
    await set_app_user(session, user.id)
    return user


async def require_admin(user: User = Depends(get_current_user)) -> User:
    if user.role != UserRole.admin:
        raise AppError("forbidden", "You do not have permission to perform this action.", 403)
    return user
