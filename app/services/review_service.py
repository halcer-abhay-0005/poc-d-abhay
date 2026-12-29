import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db.enums import ACTIVE_RUN_STATUSES, ContractStatus, RunStatus, UserRole
from app.db.models import (
    Assignment,
    Contract,
    LlmCall,
    ReviewRun,
    Rule,
    RuleVersion,
    RunRuleSnapshot,
    User,
)
from app.errors import AppError
from app.llm.prompts import PROMPT_VERSION
from app.schemas.review import RunMetrics, RunResponse
from app.services import contract_service

GRAPH_VERSION = "v1"


def _run_response(run: ReviewRun, metrics: RunMetrics | None = None) -> RunResponse:
    return RunResponse(
        id=run.id,
        contract_id=run.contract_id,
        run_no=run.run_no,
        status=run.status,
        triggered_by=run.triggered_by,
        graph_version=run.graph_version,
        llm_model=run.llm_model,
        embedding_model=run.embedding_model,
        prompt_version=run.prompt_version,
        resume_requested_at=run.resume_requested_at,
        error_code=run.error_code,
        error_message=run.error_message,
        started_at=run.started_at,
        completed_at=run.completed_at,
        created_at=run.created_at,
        metrics=metrics or RunMetrics(),
    )


async def _metrics_for_run(session: AsyncSession, run_id: uuid.UUID) -> RunMetrics:
    row = await session.execute(
        select(
            func.count(LlmCall.id),
            func.coalesce(func.sum(LlmCall.prompt_tokens), 0),
            func.coalesce(func.sum(LlmCall.completion_tokens), 0),
            func.coalesce(func.sum(LlmCall.latency_ms), 0),
            func.coalesce(func.sum(LlmCall.cost_usd), 0),
        ).where(LlmCall.run_id == run_id)
    )
    calls, prompt_tokens, completion_tokens, latency, cost = row.one()
    return RunMetrics(
        llm_calls=int(calls),
        prompt_tokens=int(prompt_tokens),
        completion_tokens=int(completion_tokens),
        total_latency_ms=int(latency),
        cost_usd=cost,
    )


async def create_review_run(
    session: AsyncSession,
    *,
    contract_id: uuid.UUID,
    user: User,
    settings: Settings,
) -> ReviewRun:
    # Visibility check (admin or assigned reviewer) -> 404 outside scope.
    await contract_service.get_contract_or_404(session, user, contract_id)

    await session.execute(
        select(func.pg_advisory_xact_lock(func.hashtext(f"review_run:{contract_id}")))
    )
    contract = await session.scalar(
        select(Contract).where(Contract.id == contract_id, Contract.deleted_at.is_(None))
    )
    if contract is None:
        raise AppError("not_found", "Contract not found.", 404)

    active_run = await session.scalar(
        select(ReviewRun.id).where(
            ReviewRun.contract_id == contract_id,
            ReviewRun.status.in_(ACTIVE_RUN_STATUSES),
        )
    )
    if active_run is not None:
        raise AppError(
            "run_already_active",
            "This contract already has an active review run.",
            409,
            details={"run_id": str(active_run)},
        )

    reviewer_count = await session.scalar(
        select(func.count())
        .select_from(Assignment)
        .join(User, User.id == Assignment.reviewer_id)
        .where(
            Assignment.contract_id == contract_id,
            User.role == UserRole.reviewer,
            User.is_active.is_(True),
        )
    )
    if not reviewer_count:
        raise AppError(
            "no_active_reviewer",
            "Assign at least one active reviewer before starting a review.",
            409,
        )

    active_rules = list(
        (
            await session.execute(
                select(Rule.id, Rule.current_version_id)
                .where(Rule.is_active.is_(True), Rule.current_version_id.is_not(None))
                .order_by(Rule.created_at, Rule.id)
            )
        ).all()
    )
    if not active_rules:
        raise AppError("no_active_rule", "At least one active playbook rule is required.", 409)

    max_run_no = (
        await session.scalar(
            select(func.coalesce(func.max(ReviewRun.run_no), 0)).where(
                ReviewRun.contract_id == contract_id
            )
        )
        or 0
    )
    run_id = uuid.uuid4()
    run = ReviewRun(
        id=run_id,
        contract_id=contract_id,
        run_no=int(max_run_no) + 1,
        triggered_by=user.id,
        status=RunStatus.queued,
        thread_id=str(run_id),
        graph_version=GRAPH_VERSION,
        llm_model=settings.ollama_chat_model,
        embedding_model=settings.ollama_embed_model,
        prompt_version=PROMPT_VERSION,
    )
    session.add(run)
    await session.flush()

    for rule_id, rule_version_id in active_rules:
        session.add(
            RunRuleSnapshot(run_id=run_id, rule_id=rule_id, rule_version_id=rule_version_id)
        )

    contract.status = ContractStatus.in_review
    contract.updated_at = datetime.now(UTC)
    await session.flush()
    await session.refresh(run)
    return run


async def start_review_response(
    session: AsyncSession,
    *,
    contract_id: uuid.UUID,
    user: User,
    settings: Settings,
) -> ReviewRun:
    return await create_review_run(session, contract_id=contract_id, user=user, settings=settings)


async def list_runs(
    session: AsyncSession,
    *,
    contract_id: uuid.UUID,
    user: User,
    limit: int,
    offset: int,
) -> tuple[list[ReviewRun], int]:
    await contract_service.get_contract_or_404(session, user, contract_id)
    conditions = [ReviewRun.contract_id == contract_id]
    total = (
        await session.scalar(select(func.count()).select_from(ReviewRun).where(*conditions)) or 0
    )
    rows = await session.execute(
        select(ReviewRun)
        .where(*conditions)
        .order_by(ReviewRun.created_at.desc(), ReviewRun.id.desc())
        .limit(limit)
        .offset(offset)
    )
    return list(rows.scalars().all()), total


async def get_run_or_404(session: AsyncSession, user: User, run_id: uuid.UUID) -> ReviewRun:
    stmt = (
        select(ReviewRun)
        .join(Contract, Contract.id == ReviewRun.contract_id)
        .where(ReviewRun.id == run_id, Contract.deleted_at.is_(None))
    )
    if user.role != UserRole.admin:
        stmt = stmt.join(Assignment, Assignment.contract_id == Contract.id).where(
            Assignment.reviewer_id == user.id
        )
    run = await session.scalar(stmt)
    if run is None:
        raise AppError("not_found", "Run not found.", 404)
    return run


async def get_run_response(session: AsyncSession, user: User, run_id: uuid.UUID) -> RunResponse:
    run = await get_run_or_404(session, user, run_id)
    metrics = await _metrics_for_run(session, run.id)
    return _run_response(run, metrics)


async def list_run_responses(
    session: AsyncSession,
    *,
    contract_id: uuid.UUID,
    user: User,
    limit: int,
    offset: int,
) -> tuple[list[RunResponse], int]:
    runs, total = await list_runs(
        session, contract_id=contract_id, user=user, limit=limit, offset=offset
    )
    responses = [_run_response(run, await _metrics_for_run(session, run.id)) for run in runs]
    return responses, total


async def cancel_run(session: AsyncSession, run_id: uuid.UUID) -> RunResponse:
    run = await session.scalar(select(ReviewRun).where(ReviewRun.id == run_id).with_for_update())
    if run is None:
        raise AppError("not_found", "Run not found.", 404)
    if run.status not in ACTIVE_RUN_STATUSES:
        raise AppError("run_not_active", "Only an active run can be cancelled.", 409)
    run.status = RunStatus.cancelled
    run.error_code = "cancelled"
    run.error_message = "Run cancelled by an administrator."
    now = datetime.now(UTC)
    run.completed_at = now
    contract = await session.scalar(
        select(Contract).where(Contract.id == run.contract_id).with_for_update()
    )
    if contract is not None:
        previous_completed = await session.scalar(
            select(func.count())
            .select_from(ReviewRun)
            .where(
                ReviewRun.contract_id == run.contract_id,
                ReviewRun.status == RunStatus.completed,
                ReviewRun.id != run.id,
            )
        )
        contract.status = (
            ContractStatus.review_complete if previous_completed else ContractStatus.uploaded
        )
        contract.updated_at = now
    await session.flush()
    await session.refresh(run)
    return _run_response(run)


# ---------- findings, decisions and reports ----------

from app.db.enums import DECISION_RISK_LEVELS, DecisionAction  # noqa: E402
from app.db.models import Finding, FindingDecision, Report  # noqa: E402
from app.schemas.review import (  # noqa: E402
    DecisionEdit,
    DecisionResponse,
    FindingDecisionRequest,
    FindingDecisionView,
    FindingResponse,
    ReportResponse,
)


async def _latest_run_id(session: AsyncSession, contract_id: uuid.UUID) -> uuid.UUID | None:
    return await session.scalar(
        select(ReviewRun.id)
        .where(ReviewRun.contract_id == contract_id)
        .order_by(ReviewRun.created_at.desc(), ReviewRun.id.desc())
        .limit(1)
    )


async def list_findings(
    session: AsyncSession,
    *,
    contract_id: uuid.UUID,
    user: User,
    run_id: uuid.UUID | None,
    decision_filter: str | None,
    limit: int,
    offset: int,
) -> tuple[list[FindingResponse], int]:
    await contract_service.get_contract_or_404(session, user, contract_id)
    if run_id is None:
        run_id = await _latest_run_id(session, contract_id)
        if run_id is None:
            return [], 0
    else:
        run = await session.scalar(
            select(ReviewRun.id).where(ReviewRun.id == run_id, ReviewRun.contract_id == contract_id)
        )
        if run is None:
            raise AppError("not_found", "Run not found.", 404)

    conditions = [Finding.run_id == run_id]
    if decision_filter == "pending":
        conditions.append(FindingDecision.id.is_(None))
    elif decision_filter in ("accept", "reject", "edit"):
        conditions.append(FindingDecision.action == DecisionAction(decision_filter))

    count_stmt = (
        select(func.count())
        .select_from(Finding)
        .outerjoin(FindingDecision, FindingDecision.finding_id == Finding.id)
        .where(*conditions)
    )
    total = await session.scalar(count_stmt) or 0
    rows = await session.execute(
        select(Finding, RuleVersion, FindingDecision)
        .join(RuleVersion, RuleVersion.id == Finding.rule_version_id)
        .outerjoin(FindingDecision, FindingDecision.finding_id == Finding.id)
        .where(*conditions)
        .order_by(Finding.created_at, Finding.id)
        .limit(limit)
        .offset(offset)
    )
    items: list[FindingResponse] = []
    for finding, version, decision in rows.all():
        decision_view = None
        if decision is not None:
            decision_view = FindingDecisionView(
                action=decision.action.value,
                comment=decision.comment,
                reviewer_id=decision.reviewer_id,
                decided_at=decision.decided_at,
                updated_at=decision.updated_at,
                edited_risk_level=(
                    decision.edited_risk_level.value if decision.edited_risk_level else None
                ),
                edited_reason=decision.edited_reason,
                edited_suggested_wording=decision.edited_suggested_wording,
            )
        items.append(
            FindingResponse(
                id=finding.id,
                run_id=finding.run_id,
                contract_id=finding.contract_id,
                rule_version_id=finding.rule_version_id,
                rule_title=version.title,
                rule_version_no=version.version_no,
                clause_id=finding.clause_id,
                finding_type=finding.finding_type.value,
                risk_level=finding.risk_level.value,
                reason=finding.reason,
                quote=finding.quote,
                quote_char_start=finding.quote_char_start,
                quote_char_end=finding.quote_char_end,
                page_start=finding.page_start,
                page_end=finding.page_end,
                suggested_wording=finding.suggested_wording,
                needs_manual_review=finding.needs_manual_review,
                confidence=float(finding.confidence) if finding.confidence is not None else None,
                created_at=finding.created_at,
                decision=decision_view,
            )
        )
    return items, total


async def decide_finding(
    session: AsyncSession,
    *,
    finding_id: uuid.UUID,
    user: User,
    payload: FindingDecisionRequest,
) -> DecisionResponse:
    if user.role != UserRole.reviewer:
        raise AppError("forbidden", "Only an assigned reviewer can decide findings.", 403)

    finding = await session.scalar(select(Finding).where(Finding.id == finding_id))
    if finding is None:
        raise AppError("not_found", "Finding not found.", 404)
    await contract_service.get_contract_or_404(session, user, finding.contract_id)

    await session.execute(
        select(func.pg_advisory_xact_lock(func.hashtext(f"run_decisions:{finding.run_id}")))
    )
    run = await session.get(ReviewRun, finding.run_id)
    if run is None or finding.contract_id is None:
        raise AppError("not_found", "Run not found.", 404)
    if run.status != RunStatus.awaiting_review:
        raise AppError(
            "run_not_awaiting_review",
            "Findings can only be decided while the run is awaiting review.",
            409,
        )

    edited_risk: str | None = None
    edited_reason: str | None = None
    edited_wording: str | None = None
    edited = payload.edited
    edited_present = edited is not None and any(
        value is not None for value in (edited.risk_level, edited.reason, edited.suggested_wording)
    )
    if payload.action == "edit":
        if not edited_present:
            raise AppError(
                "validation_error", "An edit decision requires at least one edited field.", 422
            )
        assert edited is not None
        if edited.risk_level is not None:
            if edited.risk_level not in DECISION_RISK_LEVELS:
                raise AppError(
                    "validation_error",
                    "edited.risk_level must be low, medium, high or critical.",
                    422,
                )
            edited_risk = edited.risk_level
        if edited.reason is not None:
            cleaned = edited.reason.strip()
            if not cleaned:
                raise AppError("validation_error", "edited.reason must not be blank.", 422)
            edited_reason = cleaned
        if edited.suggested_wording is not None:
            cleaned = edited.suggested_wording.strip()
            if not cleaned:
                raise AppError(
                    "validation_error", "edited.suggested_wording must not be blank.", 422
                )
            edited_wording = cleaned
    elif payload.edited is not None and any(
        value is not None for value in (edited.risk_level, edited.reason, edited.suggested_wording)
    ):
        raise AppError(
            "validation_error",
            "Edited fields are only allowed when action is edit.",
            422,
        )

    existing = await session.scalar(
        select(FindingDecision).where(FindingDecision.finding_id == finding.id)
    )
    if existing is not None and existing.reviewer_id != user.id:
        raise AppError("forbidden", "Another reviewer has already decided this finding.", 403)
    action_enum = DecisionAction(payload.action)
    now = datetime.now(UTC)
    if existing is None:
        existing = FindingDecision(
            finding_id=finding.id,
            reviewer_id=user.id,
            action=action_enum,
            comment=payload.comment,
            edited_risk_level=edited_risk,
            edited_reason=edited_reason,
            edited_suggested_wording=edited_wording,
            decided_at=now,
            updated_at=now,
        )
        session.add(existing)
    else:
        existing.action = action_enum
        existing.comment = payload.comment
        existing.edited_risk_level = edited_risk
        existing.edited_reason = edited_reason
        existing.edited_suggested_wording = edited_wording
        existing.updated_at = now
    await session.flush()

    pending = await session.scalar(
        select(func.count())
        .select_from(Finding)
        .outerjoin(FindingDecision, FindingDecision.finding_id == Finding.id)
        .where(Finding.run_id == run.id, FindingDecision.id.is_(None))
    )
    pending = int(pending or 0)
    if pending == 0:
        run.status = RunStatus.building_report
        run.resume_requested_at = now
    await session.flush()
    await session.refresh(run)
    decision_payload = DecisionEdit(
        risk_level=edited_risk,
        reason=edited_reason,
        suggested_wording=edited_wording,
    )
    return DecisionResponse(
        finding_id=finding.id,
        action=payload.action,
        comment=payload.comment,
        decision=decision_payload,
        run={
            "id": str(run.id),
            "status": run.status.value,
            "pending_findings": pending,
        },
    )


async def get_report(
    session: AsyncSession,
    *,
    contract_id: uuid.UUID,
    user: User,
    run_id: uuid.UUID | None,
) -> ReportResponse:
    await contract_service.get_contract_or_404(session, user, contract_id)
    stmt = (
        select(Report)
        .join(ReviewRun, ReviewRun.id == Report.run_id)
        .where(Report.contract_id == contract_id, ReviewRun.contract_id == contract_id)
    )
    if run_id is not None:
        run = await session.scalar(
            select(ReviewRun.id).where(ReviewRun.id == run_id, ReviewRun.contract_id == contract_id)
        )
        if run is None:
            raise AppError("not_found", "Run not found.", 404)
        stmt = stmt.where(Report.run_id == run_id)
    else:
        stmt = stmt.where(ReviewRun.status == RunStatus.completed).order_by(
            Report.generated_at.desc(), Report.id.desc()
        )
    report = await session.scalar(stmt.limit(1))
    if report is None:
        raise AppError("report_not_available", "No completed report exists for this contract.", 409)
    return ReportResponse(
        id=report.id,
        run_id=report.run_id,
        contract_id=report.contract_id,
        schema_version=report.schema_version,
        payload=report.payload,
        generated_at=report.generated_at,
    )
