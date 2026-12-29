import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db.enums import UserRole
from app.db.models import User
from app.errors import AppError
from app.security.passwords import (
    dummy_password_hash,
    hash_password,
    validate_password,
    verify_password,
)
from app.security.rate_limit import (
    check_login_rate_limit,
    rate_limit_error,
    record_login_attempt,
)
from app.security.tokens import create_access_token


async def register_reviewer(
    session: AsyncSession, email: str, password: str, full_name: str
) -> User:
    normalized = email.strip().lower()
    try:
        validate_password(password, normalized)
    except ValueError as exc:
        raise AppError("weak_password", str(exc), 422)

    existing = await session.scalar(select(User.id).where(func.lower(User.email) == normalized))
    if existing is not None:
        raise AppError("email_taken", "An account with this email already exists.", 409)

    user = User(
        email=normalized,
        password_hash=hash_password(password),
        full_name=full_name.strip(),
        role=UserRole.reviewer,
        is_active=True,
    )
    session.add(user)
    await session.flush()
    await session.refresh(user)
    return user


async def authenticate_user(
    session: AsyncSession,
    email: str,
    password: str,
    ip: str,
    settings: Settings,
) -> User:
    normalized = email.strip().lower()
    limit = await check_login_rate_limit(session, normalized, ip, settings)
    if limit.limited:
        raise rate_limit_error(limit.retry_after)

    user = await session.scalar(select(User).where(func.lower(User.email) == normalized))
    invalid = AppError("invalid_credentials", "Invalid email or password.", 401)

    if user is None:
        verify_password(password, dummy_password_hash())
        await record_login_attempt(session, normalized, ip, False)
        await session.commit()
        raise invalid

    if not verify_password(password, user.password_hash) or not user.is_active:
        if not user.is_active:
            verify_password(password, dummy_password_hash())
        await record_login_attempt(session, normalized, ip, False)
        await session.commit()
        raise invalid

    await record_login_attempt(session, normalized, ip, True)
    await session.flush()
    return user


def issue_token(user: User, settings: Settings) -> tuple[str, int]:
    return create_access_token(user.id, settings)


def user_me(user: User) -> dict[str, object]:
    return {
        "id": user.id,
        "email": user.email,
        "full_name": user.full_name,
        "role": user.role.value,
    }


def parse_user_id(value: str) -> uuid.UUID:
    return uuid.UUID(value)
