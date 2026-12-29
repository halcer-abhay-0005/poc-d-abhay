import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ClauseType, Rule, RuleVersion
from app.errors import AppError
from app.providers import rule_embedding_text
from app.providers.base import EmbeddingProvider, EmbeddingProviderError


async def _ensure_clause_type(session: AsyncSession, clause_type: str, lock: bool = False) -> None:
    if lock:
        await session.execute(
            select(func.pg_advisory_xact_lock(func.hashtext(f"rule_required:{clause_type}")))
        )
    exists = await session.scalar(select(ClauseType.code).where(ClauseType.code == clause_type))
    if exists is None:
        raise AppError("validation_error", f"Unknown clause type: {clause_type}.", 422)
    if clause_type == "other":
        raise AppError("validation_error", "'other' cannot be used as a rule clause type.", 422)


async def _ensure_single_required_rule(
    session: AsyncSession,
    clause_type: str,
    exclude_rule_id: uuid.UUID | None = None,
) -> None:
    stmt = (
        select(func.count())
        .select_from(Rule)
        .join(RuleVersion, Rule.current_version_id == RuleVersion.id)
        .where(
            Rule.is_active.is_(True),
            RuleVersion.clause_type == clause_type,
            RuleVersion.is_required.is_(True),
        )
    )
    if exclude_rule_id is not None:
        stmt = stmt.where(Rule.id != exclude_rule_id)
    count = await session.scalar(stmt) or 0
    if count > 0:
        raise AppError(
            "duplicate_required_rule",
            "An active required rule already exists for this clause type.",
            409,
        )


async def _embed_rule(
    provider: EmbeddingProvider,
    *,
    title: str,
    clause_type: str,
    preferred_wording: str,
    unacceptable_wording: str,
    guidance: str | None,
) -> tuple[list[float], str]:
    text = rule_embedding_text(
        title=title,
        clause_type=clause_type,
        preferred_wording=preferred_wording,
        unacceptable_wording=unacceptable_wording,
        guidance=guidance,
    )
    try:
        vectors = await provider.embed([text])
    except EmbeddingProviderError as exc:
        raise AppError("embedding_failed", str(exc), 503)
    return vectors[0], provider.model_name


async def create_rule(
    session: AsyncSession,
    *,
    admin_id: uuid.UUID,
    clause_type: str,
    title: str,
    preferred_wording: str,
    unacceptable_wording: str,
    guidance: str | None,
    severity: str,
    is_required: bool,
    provider: EmbeddingProvider,
) -> Rule:
    await _ensure_clause_type(session, clause_type, lock=True)
    if is_required:
        await _ensure_single_required_rule(session, clause_type)

    embedding, model_name = await _embed_rule(
        provider,
        title=title,
        clause_type=clause_type,
        preferred_wording=preferred_wording,
        unacceptable_wording=unacceptable_wording,
        guidance=guidance,
    )

    rule = Rule(created_by=admin_id, is_active=True)
    session.add(rule)
    await session.flush()
    version = RuleVersion(
        rule_id=rule.id,
        version_no=1,
        clause_type=clause_type,
        title=title,
        preferred_wording=preferred_wording,
        unacceptable_wording=unacceptable_wording,
        guidance=guidance,
        severity=severity,
        is_required=is_required,
        embedding=embedding,
        embedding_model=model_name,
        created_by=admin_id,
    )
    session.add(version)
    await session.flush()
    rule.current_version_id = version.id
    await session.flush()
    await session.refresh(rule)
    await session.refresh(version)
    rule.current_version = version  # type: ignore[attr-defined]
    return rule


def _version_fields(version: RuleVersion) -> dict[str, object]:
    return {
        "clause_type": version.clause_type,
        "title": version.title,
        "preferred_wording": version.preferred_wording,
        "unacceptable_wording": version.unacceptable_wording,
        "guidance": version.guidance,
        "severity": version.severity,
        "is_required": version.is_required,
    }


async def _load_rule_with_current(
    session: AsyncSession, rule_id: uuid.UUID, lock: bool = False
) -> tuple[Rule, RuleVersion]:
    stmt = select(Rule).where(Rule.id == rule_id)
    if lock:
        stmt = stmt.with_for_update()
    rule = await session.scalar(stmt)
    if rule is None:
        raise AppError("not_found", "Rule not found.", 404)
    version = await session.scalar(
        select(RuleVersion).where(RuleVersion.id == rule.current_version_id)
    )
    if version is None:
        raise AppError("not_found", "Rule version not found.", 404)
    return rule, version


async def get_rule_with_current(
    session: AsyncSession, rule_id: uuid.UUID
) -> tuple[Rule, RuleVersion]:
    return await _load_rule_with_current(session, rule_id)


async def list_rules(
    session: AsyncSession,
    *,
    include_inactive: bool,
    limit: int,
    offset: int,
) -> tuple[list[tuple[Rule, RuleVersion]], int]:
    conditions = []
    if not include_inactive:
        conditions.append(Rule.is_active.is_(True))
    count_stmt = select(func.count()).select_from(Rule).where(*conditions)
    total = await session.scalar(count_stmt) or 0
    rows = await session.execute(
        select(Rule, RuleVersion)
        .join(RuleVersion, Rule.current_version_id == RuleVersion.id)
        .where(*conditions)
        .order_by(Rule.created_at.desc(), Rule.id.desc())
        .limit(limit)
        .offset(offset)
    )
    return [(rule, version) for rule, version in rows.all()], total


async def list_rule_versions(session: AsyncSession, rule_id: uuid.UUID) -> list[RuleVersion]:
    exists = await session.scalar(select(Rule.id).where(Rule.id == rule_id))
    if exists is None:
        raise AppError("not_found", "Rule not found.", 404)
    rows = await session.execute(
        select(RuleVersion)
        .where(RuleVersion.rule_id == rule_id)
        .order_by(RuleVersion.version_no.desc())
    )
    return list(rows.scalars().all())


async def update_rule(
    session: AsyncSession,
    rule_id: uuid.UUID,
    *,
    admin_id: uuid.UUID,
    changes: dict[str, object],
    provider: EmbeddingProvider,
) -> tuple[Rule, RuleVersion]:
    rule, current = await get_rule_with_current(session, rule_id)
    merged = _version_fields(current)
    merged.update({k: v for k, v in changes.items() if k in merged})
    merged["severity"] = (
        merged["severity"].value if hasattr(merged["severity"], "value") else merged["severity"]
    )

    if all(merged[k] == _version_fields(current)[k] for k in merged):
        return rule, current

    if merged["clause_type"] != current.clause_type:
        await _ensure_clause_type(session, str(merged["clause_type"]))

    embedding, model_name = await _embed_rule(
        provider,
        title=str(merged["title"]),
        clause_type=str(merged["clause_type"]),
        preferred_wording=str(merged["preferred_wording"]),
        unacceptable_wording=str(merged["unacceptable_wording"]),
        guidance=merged["guidance"] if isinstance(merged["guidance"], str) else None,
    )

    rule, current = await _load_rule_with_current(session, rule_id, lock=True)
    await _ensure_clause_type(session, str(merged["clause_type"]), lock=True)
    if bool(merged["is_required"]):
        await _ensure_single_required_rule(
            session, str(merged["clause_type"]), exclude_rule_id=rule.id
        )

    next_no = (
        await session.scalar(
            select(func.max(RuleVersion.version_no)).where(RuleVersion.rule_id == rule_id)
        )
        or 0
    ) + 1
    version = RuleVersion(
        rule_id=rule.id,
        version_no=next_no,
        clause_type=str(merged["clause_type"]),
        title=str(merged["title"]),
        preferred_wording=str(merged["preferred_wording"]),
        unacceptable_wording=str(merged["unacceptable_wording"]),
        guidance=merged["guidance"] if isinstance(merged["guidance"], str) else None,
        severity=str(merged["severity"]),
        is_required=bool(merged["is_required"]),
        embedding=embedding,
        embedding_model=model_name,
        created_by=admin_id,
    )
    session.add(version)
    await session.flush()
    rule.current_version_id = version.id
    rule.updated_at = datetime.now(UTC)
    await session.flush()
    await session.refresh(rule)
    await session.refresh(version)
    return rule, version


async def deactivate_rule(session: AsyncSession, rule_id: uuid.UUID) -> None:
    rule = await session.scalar(select(Rule).where(Rule.id == rule_id))
    if rule is None:
        raise AppError("not_found", "Rule not found.", 404)
    if rule.is_active:
        rule.is_active = False
        rule.updated_at = datetime.now(UTC)
        await session.flush()
