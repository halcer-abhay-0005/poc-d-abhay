import argparse
import asyncio
import json
import sys
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.config import get_settings
from app.db.models import Rule, RuleVersion, User
from app.providers import build_embedding_provider
from app.services import rule_service

ROOT = Path(__file__).resolve().parents[2]


def _content_matches(version: RuleVersion, item: dict) -> bool:
    return (
        version.clause_type == item["clause_type"]
        and version.title == item["title"]
        and version.preferred_wording == item["preferred_wording"]
        and version.unacceptable_wording == item["unacceptable_wording"]
        and (version.guidance or None) == (item.get("guidance") or None)
        and version.severity.value == item["severity"]
        and version.is_required == item["is_required"]
    )


async def seed_rules(seed_path: Path) -> int:
    settings = get_settings()
    data = json.loads(seed_path.read_text())
    items = data["rules"]

    engine = create_async_engine(settings.migration_database_url, pool_pre_ping=True)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    provider = build_embedding_provider(settings)
    created = 0
    skipped = 0
    try:
        async with factory() as session:
            admin = await session.scalar(
                select(User).where(
                    func.lower(User.email) == settings.seed_admin_email.lower(),
                    User.role == "admin",
                    User.is_active.is_(True),
                )
            )
            if admin is None:
                print(
                    "Seeded admin not found. Run `python -m app.cli.seed_admin` first.",
                    file=sys.stderr,
                )
                return 1
            existing_rows = await session.execute(
                select(Rule, RuleVersion)
                .join(RuleVersion, Rule.current_version_id == RuleVersion.id)
                .where(Rule.is_active.is_(True))
            )
            existing = list(existing_rows.all())
            for item in items:
                match = any(_content_matches(version, item) for _rule, version in existing)
                if match:
                    skipped += 1
                    continue
                rule = await rule_service.create_rule(
                    session,
                    admin_id=admin.id,
                    clause_type=item["clause_type"],
                    title=item["title"],
                    preferred_wording=item["preferred_wording"],
                    unacceptable_wording=item["unacceptable_wording"],
                    guidance=item.get("guidance"),
                    severity=item["severity"],
                    is_required=item["is_required"],
                    provider=provider,
                )
                await session.commit()
                version: RuleVersion = rule.current_version  # type: ignore[attr-defined]
                existing.append((rule, version))
                created += 1
        print(f"Seeded rules: {created} created, {skipped} already present.")
        return 0
    finally:
        await engine.dispose()


def main() -> None:
    settings = get_settings()
    parser = argparse.ArgumentParser(description="Seed the 15 playbook rules idempotently.")
    parser.add_argument(
        "--file",
        default=str(ROOT / "sample_data" / "rules_seed.json"),
        help="Path to the rules seed JSON.",
    )
    args = parser.parse_args()
    print(f"Using embedding provider: {settings.embedding_provider}")
    raise SystemExit(asyncio.run(seed_rules(Path(args.file))))


if __name__ == "__main__":
    main()
