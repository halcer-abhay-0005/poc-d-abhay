import hashlib
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db.models import LoginAttempt
from app.errors import AppError


def hash_email(email: str) -> str:
    return hashlib.sha256(email.strip().lower().encode("utf-8")).hexdigest()


@dataclass
class RateLimitState:
    limited: bool
    retry_after: int = 0


async def check_login_rate_limit(
    session: AsyncSession, email: str, ip: str, settings: Settings
) -> RateLimitState:
    window = timedelta(minutes=settings.login_rate_window_minutes)
    now = datetime.now(UTC)
    cutoff = now - window
    email_hash = hash_email(email)

    email_row = await session.execute(
        select(func.count(), func.min(LoginAttempt.attempted_at)).where(
            LoginAttempt.email_hash == email_hash,
            LoginAttempt.succeeded.is_(False),
            LoginAttempt.attempted_at >= cutoff,
        )
    )
    email_count, email_oldest = email_row.one()

    ip_row = await session.execute(
        select(func.count(), func.min(LoginAttempt.attempted_at)).where(
            LoginAttempt.ip == ip,
            LoginAttempt.succeeded.is_(False),
            LoginAttempt.attempted_at >= cutoff,
        )
    )
    ip_count, ip_oldest = ip_row.one()

    oldest: datetime | None = None
    if email_count >= settings.login_rate_limit_email:
        oldest = email_oldest
    if ip_count >= settings.login_rate_limit_ip:
        oldest = ip_oldest if oldest is None else min(oldest, ip_oldest)
    if oldest is not None:
        retry_after = max(1, int((oldest + window - now).total_seconds()) + 1)
        return RateLimitState(limited=True, retry_after=retry_after)
    return RateLimitState(limited=False)


async def record_login_attempt(session: AsyncSession, email: str, ip: str, succeeded: bool) -> None:
    session.add(
        LoginAttempt(
            email_hash=hash_email(email),
            ip=ip,
            succeeded=succeeded,
        )
    )


def rate_limit_error(retry_after: int) -> AppError:
    return AppError(
        "rate_limited",
        "Too many failed login attempts. Try again later.",
        429,
        headers={"Retry-After": str(retry_after)},
    )


def safe_ip(raw: str | None) -> str:
    if not raw:
        return "127.0.0.1"
    try:
        return str(__import__("ipaddress").ip_address(raw))
    except ValueError:
        return "127.0.0.1"


def coerce_user_id(value: str) -> uuid.UUID:
    return uuid.UUID(value)
