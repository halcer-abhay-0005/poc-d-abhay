import uuid
from dataclasses import dataclass
from typing import Any

from langchain_core.documents import Document
from langchain_core.retrievers import BaseRetriever
from pydantic import ConfigDict
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ClauseChunk, Contract, RuleVersion, RunRuleSnapshot


@dataclass
class RuleCandidate:
    rule_version_id: uuid.UUID
    rule_id: uuid.UUID
    clause_type: str
    title: str
    preferred_wording: str
    unacceptable_wording: str
    guidance: str | None
    severity: str
    is_required: bool
    similarity: float | None


async def retrieve_rule_candidates(
    session: AsyncSession,
    *,
    run_id: uuid.UUID,
    clause_type: str,
    query_embedding: list[float],
    embedding_model: str,
    mode: str,
    threshold: float,
    top_k: int,
) -> list[RuleCandidate]:
    snapshot_subq = select(RunRuleSnapshot.rule_version_id).where(RunRuleSnapshot.run_id == run_id)
    candidates: list[RuleCandidate] = []
    seen: set[uuid.UUID] = set()

    exact_ids: list[uuid.UUID] = []
    if mode == "hybrid":
        exact_rows = await session.execute(
            select(RuleVersion.id).where(
                RuleVersion.id.in_(snapshot_subq),
                RuleVersion.clause_type == clause_type,
                RuleVersion.embedding_model == embedding_model,
            )
        )
        exact_ids = list(exact_rows.scalars().all())

    distance_expr = RuleVersion.embedding.cosine_distance(query_embedding).label("distance")
    vector_rows = await session.execute(
        select(RuleVersion, distance_expr)
        .where(
            RuleVersion.id.in_(snapshot_subq),
            RuleVersion.embedding_model == embedding_model,
        )
        .order_by(distance_expr)
        .limit(top_k)
    )
    vector_versions: dict[uuid.UUID, tuple[RuleVersion, float]] = {
        version.id: (version, float(distance)) for version, distance in vector_rows.all()
    }

    ordered_ids: list[tuple[uuid.UUID, float | None]] = []
    for rule_version_id in exact_ids:
        if rule_version_id in vector_versions:
            distance = vector_versions[rule_version_id][1]
            similarity: float | None = 1.0 - distance
        else:
            similarity = None
        ordered_ids.append((rule_version_id, similarity))
    for rule_version_id, (version, distance) in vector_versions.items():
        if rule_version_id in seen or rule_version_id in exact_ids:
            continue
        similarity = 1.0 - distance
        if similarity >= threshold:
            ordered_ids.append((rule_version_id, similarity))

    if not ordered_ids:
        return []

    ids = [item[0] for item in ordered_ids]
    similarity_by_id = {rid: sim for rid, sim in ordered_ids}
    rows = await session.execute(select(RuleVersion).where(RuleVersion.id.in_(ids)))
    versions_by_id = {v.id: v for v in rows.scalars().all()}
    for rule_version_id in ids:
        version = versions_by_id.get(rule_version_id)
        if version is None:
            continue
        candidates.append(
            RuleCandidate(
                rule_version_id=version.id,
                rule_id=version.rule_id,
                clause_type=version.clause_type,
                title=version.title,
                preferred_wording=version.preferred_wording,
                unacceptable_wording=version.unacceptable_wording,
                guidance=version.guidance,
                severity=version.severity.value,
                is_required=version.is_required,
                similarity=similarity_by_id.get(rule_version_id),
            )
        )
        seen.add(rule_version_id)
    return candidates


def candidate_to_document(candidate: RuleCandidate) -> Document:
    content = (
        f"{candidate.title}\nPreferred: {candidate.preferred_wording}\n"
        f"Unacceptable: {candidate.unacceptable_wording}"
    )
    return Document(
        page_content=content,
        metadata={
            "rule_version_id": str(candidate.rule_version_id),
            "rule_id": str(candidate.rule_id),
            "clause_type": candidate.clause_type,
            "title": candidate.title,
            "preferred_wording": candidate.preferred_wording,
            "unacceptable_wording": candidate.unacceptable_wording,
            "guidance": candidate.guidance or "",
            "severity": candidate.severity,
            "is_required": candidate.is_required,
            "similarity": candidate.similarity,
        },
    )


class SnapshotRuleRetriever(BaseRetriever):
    """Snapshot-filtered pgvector rule retriever with optional exact-type union."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    session: Any
    run_id: uuid.UUID
    clause_type: str
    query_embedding: list[float]
    embedding_model: str
    mode: str = "hybrid"
    threshold: float = 0.35
    top_k: int = 5

    def _get_relevant_documents(self, query: str, *, run_manager=None) -> list[Document]:
        raise NotImplementedError("Use ainvoke for async retrieval.")

    async def _aget_relevant_documents(self, query: str, *, run_manager=None) -> list[Document]:
        candidates = await retrieve_rule_candidates(
            self.session,
            run_id=self.run_id,
            clause_type=self.clause_type,
            query_embedding=self.query_embedding,
            embedding_model=self.embedding_model,
            mode=self.mode,
            threshold=self.threshold,
            top_k=self.top_k,
        )
        return [candidate_to_document(candidate) for candidate in candidates]


class ContractChunkRetriever(BaseRetriever):
    """Contract-scoped chunk retriever used for optional semantic missing-clause checks."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    session: Any
    contract_id: uuid.UUID
    query_embedding: list[float]
    embedding_model: str
    top_k: int = 3

    def _get_relevant_documents(self, query: str, *, run_manager=None) -> list[Document]:
        raise NotImplementedError("Use ainvoke for async retrieval.")

    async def _aget_relevant_documents(self, query: str, *, run_manager=None) -> list[Document]:
        distance_expr = ClauseChunk.embedding.cosine_distance(self.query_embedding).label(
            "distance"
        )
        stmt = (
            select(ClauseChunk, distance_expr)
            .join(Contract, Contract.id == ClauseChunk.contract_id)
            .where(
                ClauseChunk.contract_id == self.contract_id,
                ClauseChunk.embedding_model == self.embedding_model,
                Contract.deleted_at.is_(None),
            )
            .order_by(distance_expr)
            .limit(self.top_k)
        )
        rows = await self.session.execute(stmt)
        documents: list[Document] = []
        for chunk, distance in rows.all():
            documents.append(
                Document(
                    page_content=chunk.text,
                    metadata={
                        "clause_id": str(chunk.clause_id),
                        "contract_id": str(chunk.contract_id),
                        "page_start": chunk.page_start,
                        "page_end": chunk.page_end,
                        "similarity": 1.0 - float(distance),
                    },
                )
            )
        return documents
