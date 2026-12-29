import argparse
import asyncio
import sys

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.config import get_settings
from app.db.enums import UserRole
from app.db.models import User
from app.security.passwords import hash_password, validate_password


async def seed_admin(email: str, password: str, full_name: str) -> int:
    settings = get_settings()
    normalized = email.strip().lower()
    try:
        validate_password(password, normalized)
    except ValueError as exc:
        print(f"Invalid admin password: {exc}", file=sys.stderr)
        return 1

    engine = create_async_engine(settings.migration_database_url, pool_pre_ping=True)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as session:
            existing = await session.scalar(
                select(User).where(func.lower(User.email) == normalized)
            )
            if existing is not None:
                if existing.role == UserRole.admin:
                    print(f"Admin already exists: {existing.email}")
                    return 0
                print(
                    f"Refusing to promote existing non-admin account: {existing.email}",
                    file=sys.stderr,
                )
                return 1
            session.add(
                User(
                    email=normalized,
                    password_hash=hash_password(password),
                    full_name=full_name.strip() or "Legal Admin",
                    role=UserRole.admin,
                    is_active=True,
                )
            )
            await session.commit()
            print(f"Created admin: {normalized}")
            return 0
    finally:
        await engine.dispose()


def parse_args() -> argparse.Namespace:
    settings = get_settings()
    parser = argparse.ArgumentParser(description="Seed an idempotent legal admin account.")
    parser.add_argument("--email", default=settings.seed_admin_email)
    parser.add_argument("--password", default=settings.seed_admin_password)
    parser.add_argument("--full-name", default="Legal Admin")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    raise SystemExit(asyncio.run(seed_admin(args.email, args.password, args.full_name)))


if __name__ == "__main__":
    main()
