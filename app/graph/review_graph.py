import asyncio
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.db.enums import ContractStatus, FindingType, RiskLevel, RunStatus
from app.db.models import (
    Clause,
    ClauseChunk,
    ClauseType,
    Contract,
    Finding,
    FindingDecision,
    LlmCall,
    Report,
    ReviewRun,
    RuleVersion,
    RunClauseClassification,
    RunRuleSnapshot,
)
from app.llm.base import LLMProvider, LLMProviderError, Usage
from app.llm.prompts import CLASSIFICATION_PROMPT_VERSION
from app.llm.schemas import (
    ClauseClassificationItem,
    ClauseInput,
    RuleInput,
)
from app.providers.base import EmbeddingProvider, EmbeddingProviderError
from app.retrieval.retrievers import SnapshotRuleRetriever
from app.services.ingestion import (
    IngestionError,
    extract_canonical_document,
    ingest_contract,
    page_for_offset,
)
from app.services.storage import FileStorage

DECISION_RISK = {"low", "medium", "high", "critical"}


class ReviewState(TypedDict, total=False):
    run_id: str
    contract_id: str
    phase: str
    cursor: int
    current_clause_id: str | None
    current_clause_type: str | None
    current_candidates: list[dict[str, Any]]
    current_drafts: list[dict[str, Any]]
    verified_drafts: list[dict[str, Any]]
    manual_drafts: list[dict[str, Any]]
    attempt: int
    has_more_unclassified: bool
    has_findings: bool
    has_error: bool
    error_code: str | None
    error_message: str | None


@dataclass
class GraphDependencies:
    session_factory: async_sessionmaker[AsyncSession]
    settings: Settings
    storage: FileStorage
    embedding_provider: EmbeddingProvider
    llm_provider: LLMProvider


def _normalize_with_map(text: str) -> tuple[str, list[int]]:
    out: list[str] = []
    mapping: list[int] = []
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        if char.isspace():
            end = index
            while end < length and text[end].isspace():
                end += 1
            if out and out[-1] != " ":
                out.append(" ")
                mapping.append(index)
            index = end
            continue
        if char == "-":
            end = index + 1
            while end < length and text[end].isspace():
                end += 1
            if end > index + 1 and end < length and text[end].islower():
                index = end
                continue
        out.append(char)
        mapping.append(index)
        index += 1
    while out and out[-1] == " ":
        out.pop()
        mapping.pop()
    return "".join(out), mapping


def verify_quote_in_clause(clause_text: str, quote: str) -> tuple[int, int] | None:
    normalized_quote, _ = _normalize_with_map(quote)
    normalized_quote = normalized_quote.strip()
    if not normalized_quote:
        return None
    normalized_clause, mapping = _normalize_with_map(clause_text)
    position = normalized_clause.find(normalized_quote)
    if position < 0:
        return None
    start_local = mapping[position]
    end_local = mapping[position + len(normalized_quote) - 1] + 1
    return start_local, end_local


def _log_usage(
    session: AsyncSession,
    *,
    run_id: uuid.UUID,
    node: str,
    usage: Usage,
    attempt: int,
) -> None:
    session.add(
        LlmCall(
            run_id=run_id,
            node=node,
            model=usage.model,
            attempt=attempt,
            prompt_tokens=usage.prompt_tokens,
            completion_tokens=usage.completion_tokens,
            latency_ms=usage.latency_ms,
            cost_usd=Decimal("0"),
        )
    )


async def _upsert_finding(session: AsyncSession, values: dict[str, Any]) -> None:
    stmt = select(Finding).where(
        Finding.run_id == values["run_id"],
        Finding.rule_version_id == values["rule_version_id"],
        Finding.finding_type == values["finding_type"],
    )
    if values.get("clause_id") is None:
        stmt = stmt.where(Finding.clause_id.is_(None))
    else:
        stmt = stmt.where(Finding.clause_id == values["clause_id"])
    existing = await session.scalar(stmt)
    if existing is None:
        session.add(Finding(**values))
        return
    for key, value in values.items():
        if key in {"id", "run_id", "contract_id", "rule_version_id", "finding_type", "clause_id"}:
            continue
        setattr(existing, key, value)


def build_review_graph(deps: GraphDependencies, checkpointer: Any):
    settings = deps.settings
    storage = deps.storage
    session_factory = deps.session_factory
    embedding_provider = deps.embedding_provider
    llm_provider = deps.llm_provider

    async def load_run(state: ReviewState) -> dict[str, Any]:
        async with session_factory() as session:
            run = await session.get(ReviewRun, uuid.UUID(state["run_id"]))
            if run is None:
                return {
                    "phase": "stop",
                    "has_error": True,
                    "error_code": "run_not_found",
                    "error_message": "Review run not found.",
                }
            if run.status in (RunStatus.failed, RunStatus.cancelled, RunStatus.completed):
                return {"phase": "stop"}
            if run.status == RunStatus.queued:
                run.status = RunStatus.running
                run.started_at = datetime.now(UTC)
            await session.commit()
            return {
                "contract_id": str(run.contract_id),
                "phase": "ingest",
                "cursor": 0,
                "attempt": 0,
                "has_error": False,
            }

    async def ensure_ingested(state: ReviewState) -> dict[str, Any]:
        async with session_factory() as session:
            run = await session.get(ReviewRun, uuid.UUID(state["run_id"]))
            contract = await session.get(Contract, run.contract_id)
            try:
                await ingest_contract(
                    session,
                    contract,
                    storage,
                    settings,
                    embedding_provider,
                )
            except IngestionError as exc:
                await session.rollback()
                return {
                    "phase": "failed",
                    "has_error": True,
                    "error_code": exc.code,
                    "error_message": exc.message,
                }
            except Exception:
                await session.rollback()
                return {
                    "phase": "failed",
                    "has_error": True,
                    "error_code": "ingestion_failed",
                    "error_message": "Contract ingestion failed unexpectedly.",
                }
            await session.commit()
            return {"phase": "classify", "cursor": 0, "has_more_unclassified": True}

    async def classify_batch(state: ReviewState) -> dict[str, Any]:
        async with session_factory() as session:
            run = await session.get(ReviewRun, uuid.UUID(state["run_id"]))
            clauses = list(
                (
                    await session.execute(
                        select(Clause)
                        .where(Clause.contract_id == run.contract_id)
                        .order_by(Clause.clause_index)
                    )
                )
                .scalars()
                .all()
            )
            existing_ids = set(
                (
                    await session.execute(
                        select(RunClauseClassification.clause_id).where(
                            RunClauseClassification.run_id == run.id
                        )
                    )
                )
                .scalars()
                .all()
            )
            pending = [c for c in clauses if c.id not in existing_ids][
                : settings.classification_batch_size
            ]
            if not pending:
                return {"has_more_unclassified": False}

            clause_types = list(
                (await session.execute(select(ClauseType.code).order_by(ClauseType.sort_order)))
                .scalars()
                .all()
            )
            inputs = [
                ClauseInput(
                    clause_id=str(c.id),
                    section_label=c.section_label,
                    text=c.text,
                )
                for c in pending
            ]
            results: dict[str, ClauseClassificationItem] = {}
            batch_failed = False
            for attempt in (1, 2):
                try:
                    result = await llm_provider.classify_batch(inputs, clause_types)
                    _log_usage(
                        session,
                        run_id=run.id,
                        node="classify_batch",
                        usage=result.usage,
                        attempt=attempt,
                    )
                    results = {item.clause_id: item for item in result.classifications}
                    break
                except LLMProviderError:
                    if attempt == 2:
                        batch_failed = True
            if batch_failed:
                results = {}
                for clause_input in inputs:
                    try:
                        single = await llm_provider.classify_batch([clause_input], clause_types)
                        _log_usage(
                            session,
                            run_id=run.id,
                            node="classify_batch",
                            usage=single.usage,
                            attempt=1,
                        )
                        results[clause_input.clause_id] = single.classifications[0]
                    except LLMProviderError:
                        results[clause_input.clause_id] = ClauseClassificationItem(
                            clause_id=clause_input.clause_id,
                            clause_type="other",
                            confidence=0.0,
                            needs_manual_review=True,
                        )
            for clause_input in inputs:
                item = results.get(clause_input.clause_id)
                if item is None or item.clause_type not in clause_types:
                    item = ClauseClassificationItem(
                        clause_id=clause_input.clause_id,
                        clause_type="other",
                        confidence=0.0,
                        needs_manual_review=True,
                    )
                session.add(
                    RunClauseClassification(
                        run_id=run.id,
                        clause_id=uuid.UUID(clause_input.clause_id),
                        clause_type=item.clause_type,
                        confidence=Decimal(str(round(item.confidence, 3))),
                        needs_manual_review=item.needs_manual_review,
                        classifier_model=llm_provider.model_name,
                        classifier_prompt_version=CLASSIFICATION_PROMPT_VERSION,
                    )
                )
            await session.commit()
            processed = existing_ids | {uuid.UUID(c.clause_id) for c in inputs}
            remaining = any(c.id not in processed for c in clauses)
            return {"has_more_unclassified": remaining}

    async def next_clause(state: ReviewState) -> dict[str, Any]:
        cursor = int(state.get("cursor", 0))
        async with session_factory() as session:
            run = await session.get(ReviewRun, uuid.UUID(state["run_id"]))
            clause = await session.scalar(
                select(Clause)
                .where(Clause.contract_id == run.contract_id)
                .order_by(Clause.clause_index)
                .offset(cursor)
                .limit(1)
            )
            if clause is None:
                return {
                    "current_clause_id": None,
                    "phase": "missing",
                    "cursor": cursor,
                }
            return {
                "current_clause_id": str(clause.id),
                "cursor": cursor + 1,
                "phase": "retrieve",
                "attempt": 0,
                "current_candidates": [],
                "current_drafts": [],
                "verified_drafts": [],
                "manual_drafts": [],
            }

    async def retrieve_rules(state: ReviewState) -> dict[str, Any]:
        async with session_factory() as session:
            run = await session.get(ReviewRun, uuid.UUID(state["run_id"]))
            clause = await session.get(Clause, uuid.UUID(state["current_clause_id"]))
            clause_type = (
                await session.scalar(
                    select(RunClauseClassification.clause_type).where(
                        RunClauseClassification.run_id == run.id,
                        RunClauseClassification.clause_id == clause.id,
                    )
                )
                or "other"
            )
            chunk_embedding = await session.scalar(
                select(ClauseChunk.embedding)
                .where(ClauseChunk.clause_id == clause.id)
                .order_by(ClauseChunk.chunk_index)
                .limit(1)
            )
            if chunk_embedding is None:
                try:
                    vectors = await embedding_provider.embed([clause.text])
                except EmbeddingProviderError:
                    return {
                        "phase": "failed",
                        "has_error": True,
                        "error_code": "embedding_failed",
                        "error_message": "Embedding provider failed during rule retrieval.",
                    }
                query_embedding = vectors[0]
            else:
                query_embedding = list(chunk_embedding)

            retriever = SnapshotRuleRetriever(
                session=session,
                run_id=run.id,
                clause_type=clause_type,
                query_embedding=query_embedding,
                embedding_model=run.embedding_model,
                mode=settings.retrieval_mode,
                threshold=settings.retrieval_threshold,
                top_k=settings.retrieval_top_k,
            )
            documents = await retriever.ainvoke(clause.text)
            if not documents:
                return {"phase": "next_clause", "current_candidates": []}
            candidates = [dict(document.metadata) for document in documents]
            return {
                "phase": "assess",
                "current_clause_type": clause_type,
                "current_candidates": candidates,
            }

    async def assess_clause(state: ReviewState) -> dict[str, Any]:
        candidates = state.get("current_candidates") or []
        if not candidates:
            return {"phase": "next_clause", "current_drafts": []}
        attempt = int(state.get("attempt", 0)) + 1
        async with session_factory() as session:
            run = await session.get(ReviewRun, uuid.UUID(state["run_id"]))
            clause = await session.get(Clause, uuid.UUID(state["current_clause_id"]))
            clause_input = ClauseInput(
                clause_id=str(clause.id),
                section_label=clause.section_label,
                text=clause.text,
            )
            rule_inputs = [
                RuleInput(
                    rule_id=str(c["rule_version_id"]),
                    clause_type=c["clause_type"],
                    title=c["title"],
                    preferred_wording=c["preferred_wording"],
                    unacceptable_wording=c["unacceptable_wording"],
                    guidance=c.get("guidance") or None,
                    severity=c["severity"],
                    is_required=bool(c.get("is_required", False)),
                )
                for c in candidates
            ]
            allowed_ids = {str(c["rule_version_id"]) for c in candidates}
            result = None
            for retry in range(2):
                try:
                    result = await llm_provider.assess_clause(clause_input, rule_inputs)
                    _log_usage(
                        session,
                        run_id=run.id,
                        node="assess_clause",
                        usage=result.usage,
                        attempt=attempt,
                    )
                    break
                except LLMProviderError:
                    if retry == 1:
                        return {
                            "phase": "failed",
                            "has_error": True,
                            "error_code": "llm_failed",
                            "error_message": "Assessment model call failed.",
                        }
            assert result is not None
            drafts: list[dict[str, Any]] = []
            for draft in result.drafts:
                if str(draft.rule_id) not in allowed_ids:
                    continue
                if draft.risk_level not in DECISION_RISK:
                    continue
                item = draft.model_dump()
                item["rule_id"] = str(draft.rule_id)
                drafts.append(item)
            await session.commit()
            if not drafts:
                return {"phase": "next_clause", "current_drafts": [], "attempt": attempt}
            return {
                "phase": "verify",
                "current_drafts": drafts,
                "attempt": attempt,
            }

    async def verify_quote(state: ReviewState) -> dict[str, Any]:
        drafts = state.get("current_drafts") or []
        candidates = {str(c["rule_version_id"]): c for c in (state.get("current_candidates") or [])}
        async with session_factory() as session:
            run = await session.get(ReviewRun, uuid.UUID(state["run_id"]))
            clause = await session.get(Clause, uuid.UUID(state["current_clause_id"]))
            contract = await session.get(Contract, run.contract_id)
            canonical_key = contract.canonical_key or contract.storage_key
            canonical_path = storage.path_for(canonical_key)
            _, ranges = await asyncio.to_thread(extract_canonical_document, canonical_path)

            verified: list[dict[str, Any]] = []
            unverified: list[dict[str, Any]] = []
            for draft in drafts:
                candidate = candidates.get(str(draft["rule_id"]))
                if candidate is None:
                    continue
                location = verify_quote_in_clause(clause.text, draft["quote"])
                if location is None:
                    unverified.append({**draft, "rule_version_id": candidate["rule_version_id"]})
                    continue
                local_start, local_end = location
                global_start = clause.char_start + local_start
                global_end = clause.char_start + local_end
                verified.append(
                    {
                        "rule_version_id": candidate["rule_version_id"],
                        "risk_level": draft["risk_level"],
                        "reason": draft["reason"],
                        "quote": clause.text[local_start:local_end],
                        "quote_char_start": global_start,
                        "quote_char_end": global_end,
                        "page_start": page_for_offset(ranges, global_start),
                        "page_end": page_for_offset(ranges, max(global_start, global_end - 1)),
                        "suggested_wording": draft.get("suggested_wording"),
                        "needs_manual_review": bool(draft.get("needs_manual_review", False)),
                        "confidence": draft.get("confidence"),
                    }
                )
            attempt = int(state.get("attempt", 1))
            if unverified and attempt < settings.assessment_max_attempts:
                return {"phase": "retry"}
            manual: list[dict[str, Any]] = []
            for draft in unverified:
                manual.append(
                    {
                        "rule_version_id": draft["rule_version_id"],
                        "risk_level": "unknown",
                        "reason": draft.get("reason")
                        or "Quote could not be verified against the clause text.",
                        "quote": None,
                        "quote_char_start": None,
                        "quote_char_end": None,
                        "page_start": clause.page_start,
                        "page_end": clause.page_end,
                        "suggested_wording": draft.get("suggested_wording"),
                        "needs_manual_review": True,
                        "confidence": draft.get("confidence"),
                    }
                )
            return {
                "phase": "persist",
                "verified_drafts": verified,
                "manual_drafts": manual,
            }

    async def persist_finding(state: ReviewState) -> dict[str, Any]:
        verified = state.get("verified_drafts") or []
        manual = state.get("manual_drafts") or []
        if not verified and not manual:
            return {"phase": "next_clause", "current_candidates": [], "current_drafts": []}
        async with session_factory() as session:
            run = await session.get(ReviewRun, uuid.UUID(state["run_id"]))
            clause_id = uuid.UUID(state["current_clause_id"])
            for item in verified:
                confidence = item.get("confidence")
                await _upsert_finding(
                    session,
                    {
                        "run_id": run.id,
                        "contract_id": run.contract_id,
                        "rule_version_id": uuid.UUID(str(item["rule_version_id"])),
                        "clause_id": clause_id,
                        "finding_type": FindingType.clause_risk,
                        "risk_level": RiskLevel(item["risk_level"]),
                        "reason": item["reason"],
                        "quote": item["quote"],
                        "quote_char_start": item["quote_char_start"],
                        "quote_char_end": item["quote_char_end"],
                        "page_start": item["page_start"],
                        "page_end": item["page_end"],
                        "suggested_wording": item.get("suggested_wording"),
                        "needs_manual_review": bool(item.get("needs_manual_review", False)),
                        "confidence": (
                            Decimal(str(round(float(confidence), 3)))
                            if confidence is not None
                            else None
                        ),
                    },
                )
            for item in manual:
                confidence = item.get("confidence")
                await _upsert_finding(
                    session,
                    {
                        "run_id": run.id,
                        "contract_id": run.contract_id,
                        "rule_version_id": uuid.UUID(str(item["rule_version_id"])),
                        "clause_id": clause_id,
                        "finding_type": FindingType.clause_risk,
                        "risk_level": RiskLevel.unknown,
                        "reason": item["reason"],
                        "quote": None,
                        "quote_char_start": None,
                        "quote_char_end": None,
                        "page_start": item["page_start"],
                        "page_end": item["page_end"],
                        "suggested_wording": item.get("suggested_wording"),
                        "needs_manual_review": True,
                        "confidence": (
                            Decimal(str(round(float(confidence), 3)))
                            if confidence is not None
                            else None
                        ),
                    },
                )
            await session.flush()
            await session.commit()
            return {
                "phase": "next_clause",
                "current_candidates": [],
                "current_drafts": [],
                "verified_drafts": [],
                "manual_drafts": [],
            }

    async def check_missing_required(state: ReviewState) -> dict[str, Any]:
        async with session_factory() as session:
            run = await session.get(ReviewRun, uuid.UUID(state["run_id"]))
            snapshot_versions = list(
                (
                    await session.execute(
                        select(RuleVersion)
                        .join(
                            RunRuleSnapshot,
                            RunRuleSnapshot.rule_version_id == RuleVersion.id,
                        )
                        .where(RunRuleSnapshot.run_id == run.id)
                    )
                )
                .scalars()
                .all()
            )
            classified_types = set(
                (
                    await session.execute(
                        select(RunClauseClassification.clause_type).where(
                            RunClauseClassification.run_id == run.id
                        )
                    )
                )
                .scalars()
                .all()
            )
            for version in snapshot_versions:
                if not version.is_required:
                    continue
                if version.clause_type in classified_types:
                    continue
                await _upsert_finding(
                    session,
                    {
                        "run_id": run.id,
                        "contract_id": run.contract_id,
                        "rule_version_id": version.id,
                        "clause_id": None,
                        "finding_type": FindingType.missing_clause,
                        "risk_level": version.severity,
                        "reason": (
                            f"Required clause type '{version.clause_type.replace('_', ' ')}' "
                            "was not found in the contract."
                        ),
                        "quote": None,
                        "quote_char_start": None,
                        "quote_char_end": None,
                        "page_start": None,
                        "page_end": None,
                        "suggested_wording": version.preferred_wording,
                        "needs_manual_review": False,
                        "confidence": None,
                    },
                )
            await session.flush()
            count = await session.scalar(
                select(func.count()).select_from(Finding).where(Finding.run_id == run.id)
            )
            await session.commit()
            return {"has_findings": bool(count and count > 0), "phase": "missing"}

    def human_review(state: ReviewState) -> dict[str, Any]:
        interrupt({"reason": "review_decisions_required"})
        return {"phase": "report"}

    async def build_report(state: ReviewState) -> dict[str, Any]:
        async with session_factory() as session:
            run = await session.get(ReviewRun, uuid.UUID(state["run_id"]))
            findings = list(
                (
                    await session.execute(
                        select(Finding, RuleVersion, Clause)
                        .join(RuleVersion, RuleVersion.id == Finding.rule_version_id)
                        .outerjoin(Clause, Clause.id == Finding.clause_id)
                        .where(Finding.run_id == run.id)
                        .order_by(Finding.created_at, Finding.id)
                    )
                ).all()
            )
            finding_ids = [finding.id for finding, _, _ in findings]
            decisions = {}
            if finding_ids:
                decision_rows = await session.execute(
                    select(FindingDecision).where(FindingDecision.finding_id.in_(finding_ids))
                )
                decisions = {d.finding_id: d for d in decision_rows.scalars().all()}
            snapshot_versions = list(
                (
                    await session.execute(
                        select(RuleVersion)
                        .join(
                            RunRuleSnapshot,
                            RunRuleSnapshot.rule_version_id == RuleVersion.id,
                        )
                        .where(RunRuleSnapshot.run_id == run.id)
                        .order_by(RuleVersion.clause_type, RuleVersion.title)
                    )
                )
                .scalars()
                .all()
            )
            llm_row = (
                await session.execute(
                    select(
                        func.count(LlmCall.id),
                        func.coalesce(func.sum(LlmCall.prompt_tokens), 0),
                        func.coalesce(func.sum(LlmCall.completion_tokens), 0),
                        func.coalesce(func.sum(LlmCall.latency_ms), 0),
                        func.coalesce(func.sum(LlmCall.cost_usd), 0),
                    ).where(LlmCall.run_id == run.id)
                )
            ).one()
            decision_counts = {"accept": 0, "reject": 0, "edit": 0, "pending": 0}
            risk_counts: dict[str, int] = {}
            manual_checks = 0
            finding_payloads = []
            missing_types: set[str] = set()
            for finding, version, clause in findings:
                decision = decisions.get(finding.id)
                action = decision.action.value if decision else "pending"
                decision_counts[action] = decision_counts.get(action, 0) + 1
                risk_counts[finding.risk_level.value] = (
                    risk_counts.get(finding.risk_level.value, 0) + 1
                )
                if finding.needs_manual_review:
                    manual_checks += 1
                if finding.finding_type == FindingType.missing_clause:
                    missing_types.add(version.clause_type)
                decision_payload = None
                if decision is not None:
                    decision_payload = {
                        "action": decision.action.value,
                        "comment": decision.comment,
                        "reviewer_id": str(decision.reviewer_id),
                        "decided_at": decision.decided_at.isoformat(),
                        "updated_at": decision.updated_at.isoformat(),
                        "edited": {
                            "risk_level": (
                                decision.edited_risk_level.value
                                if decision.edited_risk_level
                                else None
                            ),
                            "reason": decision.edited_reason,
                            "suggested_wording": decision.edited_suggested_wording,
                        },
                    }
                finding_payloads.append(
                    {
                        "id": str(finding.id),
                        "finding_type": finding.finding_type.value,
                        "rule_version_id": str(finding.rule_version_id),
                        "rule_id": str(version.rule_id),
                        "rule_title": version.title,
                        "rule_version_no": version.version_no,
                        "clause_id": str(finding.clause_id) if finding.clause_id else None,
                        "clause_section": clause.section_label if clause else None,
                        "page_start": finding.page_start,
                        "page_end": finding.page_end,
                        "risk_level": finding.risk_level.value,
                        "reason": finding.reason,
                        "quote": finding.quote,
                        "suggested_wording": finding.suggested_wording,
                        "needs_manual_review": finding.needs_manual_review,
                        "confidence": (
                            float(finding.confidence) if finding.confidence is not None else None
                        ),
                        "decision": decision_payload,
                    }
                )
            payload = {
                "schema_version": "1.0",
                "run_id": str(run.id),
                "run_no": run.run_no,
                "contract_id": str(run.contract_id),
                "generated_at": datetime.now(UTC).isoformat(),
                "rule_versions": [
                    {
                        "rule_version_id": str(v.id),
                        "rule_id": str(v.rule_id),
                        "clause_type": v.clause_type,
                        "title": v.title,
                        "version_no": v.version_no,
                    }
                    for v in snapshot_versions
                ],
                "counts": {
                    "by_decision": decision_counts,
                    "by_risk_level": risk_counts,
                    "manual_checks": manual_checks,
                    "total_findings": len(findings),
                },
                "missing_required_clause_types": sorted(missing_types),
                "findings": finding_payloads,
                "model": {
                    "graph_version": run.graph_version,
                    "prompt_version": run.prompt_version,
                    "llm_model": run.llm_model,
                    "embedding_model": run.embedding_model,
                },
                "metrics": {
                    "llm_calls": int(llm_row[0] or 0),
                    "prompt_tokens": int(llm_row[1] or 0),
                    "completion_tokens": int(llm_row[2] or 0),
                    "total_latency_ms": int(llm_row[3] or 0),
                    "cost_usd": float(llm_row[4] or 0),
                },
                "run_created_at": run.created_at.isoformat(),
                "completed_at": datetime.now(UTC).isoformat(),
            }
            existing_report = await session.scalar(select(Report).where(Report.run_id == run.id))
            if existing_report is None:
                session.add(
                    Report(
                        run_id=run.id,
                        contract_id=run.contract_id,
                        schema_version="1.0",
                        payload=payload,
                    )
                )
            await session.flush()
            await session.commit()
            return {"phase": "complete"}

    async def complete_run(state: ReviewState) -> dict[str, Any]:
        async with session_factory() as session:
            run = await session.get(ReviewRun, uuid.UUID(state["run_id"]))
            contract = await session.get(Contract, run.contract_id)
            now = datetime.now(UTC)
            run.status = RunStatus.completed
            run.completed_at = now
            run.resume_requested_at = None
            run.error_code = None
            run.error_message = None
            if contract is not None:
                contract.status = ContractStatus.review_complete
                contract.updated_at = now
            await session.commit()
            return {"phase": "stop"}

    async def fail_run(state: ReviewState) -> dict[str, Any]:
        async with session_factory() as session:
            run = await session.get(ReviewRun, uuid.UUID(state["run_id"]))
            if run is not None and run.status not in (
                RunStatus.failed,
                RunStatus.cancelled,
                RunStatus.completed,
            ):
                now = datetime.now(UTC)
                run.status = RunStatus.failed
                run.error_code = state.get("error_code") or "run_failed"
                run.error_message = state.get("error_message") or "Review run failed."
                run.completed_at = now
                contract = await session.get(Contract, run.contract_id)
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
                        ContractStatus.review_complete
                        if previous_completed
                        else ContractStatus.uploaded
                    )
                    contract.updated_at = now
                await session.commit()
            return {"phase": "stop"}

    def route_after_load(state: ReviewState) -> str:
        return END if state.get("phase") == "stop" else "ensure_ingested"

    def route_after_ingest(state: ReviewState) -> str:
        return "fail_run" if state.get("has_error") else "classify_batch"

    def route_after_classify(state: ReviewState) -> str:
        return "classify_batch" if state.get("has_more_unclassified") else "next_clause"

    def route_after_next(state: ReviewState) -> str:
        if state.get("current_clause_id") is None:
            return "check_missing_required"
        return "retrieve_rules"

    def route_after_retrieve(state: ReviewState) -> str:
        if state.get("phase") == "failed":
            return "fail_run"
        if state.get("phase") == "next_clause" or not state.get("current_candidates"):
            return "next_clause"
        return "assess_clause"

    def route_after_assess(state: ReviewState) -> str:
        if state.get("phase") == "failed":
            return "fail_run"
        if state.get("phase") == "next_clause" or not state.get("current_drafts"):
            return "next_clause"
        return "verify_quote"

    def route_after_verify(state: ReviewState) -> str:
        if state.get("phase") == "retry":
            return "assess_clause"
        return "persist_finding"

    def route_after_persist(state: ReviewState) -> str:
        return "next_clause"

    def route_after_missing(state: ReviewState) -> str:
        return "human_review" if state.get("has_findings") else "build_report"

    graph = StateGraph(ReviewState)
    graph.add_node("load_run", load_run)
    graph.add_node("ensure_ingested", ensure_ingested)
    graph.add_node("classify_batch", classify_batch)
    graph.add_node("next_clause", next_clause)
    graph.add_node("retrieve_rules", retrieve_rules)
    graph.add_node("assess_clause", assess_clause)
    graph.add_node("verify_quote", verify_quote)
    graph.add_node("persist_finding", persist_finding)
    graph.add_node("check_missing_required", check_missing_required)
    graph.add_node("human_review", human_review)
    graph.add_node("build_report", build_report)
    graph.add_node("complete_run", complete_run)
    graph.add_node("fail_run", fail_run)

    graph.add_edge(START, "load_run")
    graph.add_conditional_edges(
        "load_run", route_after_load, {"ensure_ingested": "ensure_ingested", END: END}
    )
    graph.add_conditional_edges(
        "ensure_ingested",
        route_after_ingest,
        {"fail_run": "fail_run", "classify_batch": "classify_batch"},
    )
    graph.add_conditional_edges(
        "classify_batch",
        route_after_classify,
        {"classify_batch": "classify_batch", "next_clause": "next_clause"},
    )
    graph.add_conditional_edges(
        "next_clause",
        route_after_next,
        {
            "retrieve_rules": "retrieve_rules",
            "check_missing_required": "check_missing_required",
        },
    )
    graph.add_conditional_edges(
        "retrieve_rules",
        route_after_retrieve,
        {
            "assess_clause": "assess_clause",
            "next_clause": "next_clause",
            "fail_run": "fail_run",
        },
    )
    graph.add_conditional_edges(
        "assess_clause",
        route_after_assess,
        {
            "verify_quote": "verify_quote",
            "next_clause": "next_clause",
            "fail_run": "fail_run",
        },
    )
    graph.add_conditional_edges(
        "verify_quote",
        route_after_verify,
        {"assess_clause": "assess_clause", "persist_finding": "persist_finding"},
    )
    graph.add_conditional_edges(
        "persist_finding",
        route_after_persist,
        {"next_clause": "next_clause"},
    )
    graph.add_conditional_edges(
        "check_missing_required",
        route_after_missing,
        {"human_review": "human_review", "build_report": "build_report"},
    )
    graph.add_edge("human_review", "build_report")
    graph.add_edge("build_report", "complete_run")
    graph.add_edge("complete_run", END)
    graph.add_edge("fail_run", END)

    return graph.compile(checkpointer=checkpointer)
