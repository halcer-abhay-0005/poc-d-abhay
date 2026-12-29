import uuid

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    db_session,
    embedding_provider_dep,
    get_current_user,
    require_admin,
)
from app.db.enums import UserRole
from app.db.models import Rule, RuleVersion, User
from app.errors import AppError
from app.providers.base import EmbeddingProvider
from app.schemas.common import Page
from app.schemas.rules import RuleCreate, RuleResponse, RuleUpdate, RuleVersionResponse
from app.services import rule_service

router = APIRouter(prefix="/rules", tags=["rules"])


def _rule_response(rule: Rule, version: RuleVersion) -> RuleResponse:
    return RuleResponse(
        id=rule.id,
        is_active=rule.is_active,
        created_at=rule.created_at,
        updated_at=rule.updated_at,
        current_version=RuleVersionResponse.model_validate(version, from_attributes=True),
    )


@router.post("", response_model=RuleResponse, status_code=201)
async def create_rule(
    payload: RuleCreate,
    admin: User = Depends(require_admin),
    session: AsyncSession = Depends(db_session),
    provider: EmbeddingProvider = Depends(embedding_provider_dep),
) -> RuleResponse:
    rule = await rule_service.create_rule(
        session,
        admin_id=admin.id,
        clause_type=payload.clause_type,
        title=payload.title,
        preferred_wording=payload.preferred_wording,
        unacceptable_wording=payload.unacceptable_wording,
        guidance=payload.guidance,
        severity=payload.severity,
        is_required=payload.is_required,
        provider=provider,
    )
    version: RuleVersion = rule.current_version  # type: ignore[attr-defined]
    return _rule_response(rule, version)


@router.get("", response_model=Page[RuleResponse])
async def list_rules(
    include_inactive: bool = Query(default=False),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(db_session),
) -> Page[RuleResponse]:
    if include_inactive and user.role != UserRole.admin:
        raise AppError("forbidden", "Only admins may list inactive rules.", 403)
    rows, total = await rule_service.list_rules(
        session, include_inactive=include_inactive, limit=limit, offset=offset
    )
    return Page[RuleResponse](
        items=[_rule_response(rule, version) for rule, version in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{rule_id}", response_model=RuleResponse)
async def get_rule(
    rule_id: uuid.UUID,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(db_session),
) -> RuleResponse:
    rule, version = await rule_service.get_rule_with_current(session, rule_id)
    return _rule_response(rule, version)


@router.get("/{rule_id}/versions", response_model=list[RuleVersionResponse])
async def get_rule_versions(
    rule_id: uuid.UUID,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(db_session),
) -> list[RuleVersionResponse]:
    versions = await rule_service.list_rule_versions(session, rule_id)
    return [RuleVersionResponse.model_validate(v, from_attributes=True) for v in versions]


@router.patch("/{rule_id}", response_model=RuleResponse)
async def patch_rule(
    rule_id: uuid.UUID,
    payload: RuleUpdate,
    admin: User = Depends(require_admin),
    session: AsyncSession = Depends(db_session),
    provider: EmbeddingProvider = Depends(embedding_provider_dep),
) -> RuleResponse:
    rule, version = await rule_service.update_rule(
        session,
        rule_id,
        admin_id=admin.id,
        changes=payload.model_dump(exclude_unset=True),
        provider=provider,
    )
    return _rule_response(rule, version)


@router.delete("/{rule_id}", status_code=204)
async def delete_rule(
    rule_id: uuid.UUID,
    admin: User = Depends(require_admin),
    session: AsyncSession = Depends(db_session),
) -> Response:
    await rule_service.deactivate_rule(session, rule_id)
    return Response(status_code=204)
