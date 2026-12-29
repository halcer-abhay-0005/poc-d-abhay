import uuid

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import db_session, get_current_user, require_admin, settings_dep
from app.config import Settings
from app.db.models import User
from app.errors import AppError
from app.schemas.common import Page
from app.schemas.review import (
    DecisionResponse,
    FindingDecisionRequest,
    FindingResponse,
    ReportResponse,
    ReviewStartResponse,
    RunResponse,
)
from app.services import review_service

router = APIRouter(tags=["review"])


@router.post(
    "/contracts/{contract_id}/review",
    response_model=ReviewStartResponse,
    status_code=202,
)
async def start_review(
    contract_id: uuid.UUID,
    response: Response,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(db_session),
    settings: Settings = Depends(settings_dep),
) -> ReviewStartResponse:
    run = await review_service.start_review_response(
        session, contract_id=contract_id, user=user, settings=settings
    )
    status_url = f"/runs/{run.id}"
    response.headers["Location"] = status_url
    return ReviewStartResponse(run_id=run.id, status=run.status, status_url=status_url)


@router.get("/contracts/{contract_id}/runs", response_model=Page[RunResponse])
async def list_contract_runs(
    contract_id: uuid.UUID,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(db_session),
) -> Page[RunResponse]:
    runs, total = await review_service.list_run_responses(
        session, contract_id=contract_id, user=user, limit=limit, offset=offset
    )
    return Page[RunResponse](items=runs, total=total, limit=limit, offset=offset)


@router.get("/runs/{run_id}", response_model=RunResponse)
async def get_run(
    run_id: uuid.UUID,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(db_session),
) -> RunResponse:
    return await review_service.get_run_response(session, user, run_id)


@router.post("/runs/{run_id}/cancel", response_model=RunResponse, status_code=202)
async def cancel_run(
    run_id: uuid.UUID,
    admin: User = Depends(require_admin),
    session: AsyncSession = Depends(db_session),
) -> RunResponse:
    return await review_service.cancel_run(session, run_id)


@router.get("/contracts/{contract_id}/findings", response_model=Page[FindingResponse])
async def list_findings(
    contract_id: uuid.UUID,
    run_id: uuid.UUID | None = Query(default=None),
    decision: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(db_session),
) -> Page[FindingResponse]:
    if decision not in (None, "pending", "accept", "reject", "edit"):
        raise AppError(
            "validation_error",
            "decision must be one of pending, accept, reject or edit.",
            422,
        )
    items, total = await review_service.list_findings(
        session,
        contract_id=contract_id,
        user=user,
        run_id=run_id,
        decision_filter=decision,
        limit=limit,
        offset=offset,
    )
    return Page[FindingResponse](items=items, total=total, limit=limit, offset=offset)


@router.patch("/findings/{finding_id}", response_model=DecisionResponse)
async def decide_finding(
    finding_id: uuid.UUID,
    payload: FindingDecisionRequest,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(db_session),
) -> DecisionResponse:
    return await review_service.decide_finding(
        session, finding_id=finding_id, user=user, payload=payload
    )


@router.get("/contracts/{contract_id}/report", response_model=ReportResponse)
async def get_report(
    contract_id: uuid.UUID,
    run_id: uuid.UUID | None = Query(default=None),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(db_session),
) -> ReportResponse:
    return await review_service.get_report(
        session, contract_id=contract_id, user=user, run_id=run_id
    )
