import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    CHAR,
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import INET, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.enums import (
    ContractStatus,
    DecisionAction,
    FindingType,
    RiskLevel,
    RunStatus,
    UserRole,
)


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )


def _created_at() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


def _updated_at() -> Mapped[datetime]:
    return mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


user_role_enum = Enum(UserRole, name="user_role", values_callable=lambda e: [x.value for x in e])
contract_status_enum = Enum(
    ContractStatus, name="contract_status", values_callable=lambda e: [x.value for x in e]
)
run_status_enum = Enum(RunStatus, name="run_status", values_callable=lambda e: [x.value for x in e])
risk_level_enum = Enum(RiskLevel, name="risk_level", values_callable=lambda e: [x.value for x in e])
finding_type_enum = Enum(
    FindingType, name="finding_type", values_callable=lambda e: [x.value for x in e]
)
decision_action_enum = Enum(
    DecisionAction, name="decision_action", values_callable=lambda e: [x.value for x in e]
)


class User(Base):
    __tablename__ = "users"
    __table_args__ = (Index("uq_users_email_lower", func.lower(text("email")), unique=True),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    email: Mapped[str] = mapped_column(String(320), nullable=False)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    full_name: Mapped[str] = mapped_column(String(200), nullable=False)
    role: Mapped[UserRole] = mapped_column(user_role_enum, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class Assignment(Base):
    __tablename__ = "assignments"
    __table_args__ = (Index("ix_assignments_reviewer_contract", "reviewer_id", "contract_id"),)

    contract_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("contracts.id", ondelete="CASCADE"), primary_key=True
    )
    reviewer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), primary_key=True
    )
    assigned_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    assigned_at: Mapped[datetime] = _created_at()


class Contract(Base):
    __tablename__ = "contracts"
    __table_args__ = (
        CheckConstraint("size_bytes > 0", name="size_positive"),
        CheckConstraint("page_count IS NULL OR page_count > 0", name="page_count_positive"),
        CheckConstraint(
            "effective_date IS NULL OR expiry_date IS NULL OR effective_date <= expiry_date",
            name="date_order",
        ),
        Index(
            "ix_contracts_active",
            text("created_at DESC"),
            text("id DESC"),
            postgresql_where=text("deleted_at IS NULL"),
        ),
        Index("ix_contracts_created_by", "created_by"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    vendor_name: Mapped[str] = mapped_column(String(200), nullable=False)
    effective_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    expiry_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    status: Mapped[ContractStatus] = mapped_column(
        contract_status_enum, nullable=False, server_default=text("'uploaded'")
    )
    created_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    original_filename: Mapped[str] = mapped_column(Text, nullable=False)
    storage_key: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    canonical_key: Mapped[str | None] = mapped_column(Text, nullable=True, unique=True)
    mime_type: Mapped[str] = mapped_column(String(100), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sha256: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    page_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class Clause(Base):
    __tablename__ = "clauses"
    __table_args__ = (
        UniqueConstraint("contract_id", "clause_index", name="uq_clauses_contract_index"),
        UniqueConstraint("contract_id", "id", name="uq_clauses_contract_id_id"),
        Index("ix_clauses_contract_id", "contract_id"),
        CheckConstraint("clause_index >= 0", name="clause_index_non_negative"),
        CheckConstraint("page_start >= 1", name="page_start_positive"),
        CheckConstraint("page_end >= page_start", name="page_range"),
        CheckConstraint("char_start >= 0", name="char_start_non_negative"),
        CheckConstraint("char_end > char_start", name="char_range"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    contract_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("contracts.id", ondelete="CASCADE"), nullable=False
    )
    clause_index: Mapped[int] = mapped_column(Integer, nullable=False)
    section_label: Mapped[str | None] = mapped_column(String(300), nullable=True)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    page_start: Mapped[int] = mapped_column(Integer, nullable=False)
    page_end: Mapped[int] = mapped_column(Integer, nullable=False)
    char_start: Mapped[int] = mapped_column(Integer, nullable=False)
    char_end: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = _created_at()


class ClauseChunk(Base):
    __tablename__ = "clause_chunks"
    __table_args__ = (
        UniqueConstraint("clause_id", "chunk_index", name="uq_clause_chunks_clause_index"),
        Index("ix_clause_chunks_contract_id", "contract_id"),
        Index(
            "ix_clause_chunks_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
            postgresql_with={"m": 16, "ef_construction": 64},
        ),
        CheckConstraint("page_start >= 1", name="page_start_positive"),
        CheckConstraint("page_end >= page_start", name="page_range"),
        CheckConstraint("char_start >= 0", name="char_start_non_negative"),
        CheckConstraint("char_end > char_start", name="char_range"),
        CheckConstraint("token_count > 0", name="token_count_positive"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    clause_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("clauses.id", ondelete="CASCADE"), nullable=False
    )
    contract_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("contracts.id", ondelete="CASCADE"), nullable=False
    )
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    page_start: Mapped[int] = mapped_column(Integer, nullable=False)
    page_end: Mapped[int] = mapped_column(Integer, nullable=False)
    char_start: Mapped[int] = mapped_column(Integer, nullable=False)
    char_end: Mapped[int] = mapped_column(Integer, nullable=False)
    token_count: Mapped[int] = mapped_column(Integer, nullable=False)
    embedding: Mapped[list[float]] = mapped_column(Vector(768), nullable=False)
    embedding_model: Mapped[str] = mapped_column(String(100), nullable=False)
    created_at: Mapped[datetime] = _created_at()


class ClauseType(Base):
    __tablename__ = "clause_types"

    code: Mapped[str] = mapped_column(String(50), primary_key=True)
    label: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    sort_order: Mapped[int] = mapped_column(SmallInteger, nullable=False)


class Rule(Base):
    __tablename__ = "rules"
    __table_args__ = (
        Index(
            "ix_rules_active",
            "is_active",
            postgresql_where=text("is_active = true"),
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    created_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    current_version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "rule_versions.id",
            name="fk_rules_current_version_id_rule_versions",
            ondelete="RESTRICT",
            use_alter=True,
        ),
        nullable=True,
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class RuleVersion(Base):
    __tablename__ = "rule_versions"
    __table_args__ = (
        UniqueConstraint("rule_id", "version_no", name="uq_rule_versions_rule_version"),
        UniqueConstraint("id", "rule_id", name="uq_rule_versions_id_rule_id"),
        Index("ix_rule_versions_clause_type", "clause_type"),
        Index(
            "ix_rule_versions_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
            postgresql_with={"m": 16, "ef_construction": 64},
        ),
        CheckConstraint("version_no >= 1", name="version_no_positive"),
        CheckConstraint("severity <> 'unknown'", name="severity_known"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    rule_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("rules.id", ondelete="RESTRICT"), nullable=False
    )
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    clause_type: Mapped[str] = mapped_column(
        String(50), ForeignKey("clause_types.code", ondelete="RESTRICT"), nullable=False
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    preferred_wording: Mapped[str] = mapped_column(Text, nullable=False)
    unacceptable_wording: Mapped[str] = mapped_column(Text, nullable=False)
    guidance: Mapped[str | None] = mapped_column(Text, nullable=True)
    severity: Mapped[RiskLevel] = mapped_column(risk_level_enum, nullable=False)
    is_required: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    embedding: Mapped[list[float]] = mapped_column(Vector(768), nullable=False)
    embedding_model: Mapped[str] = mapped_column(String(100), nullable=False)
    created_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    created_at: Mapped[datetime] = _created_at()


class ReviewRun(Base):
    __tablename__ = "review_runs"
    __table_args__ = (
        UniqueConstraint("contract_id", "run_no", name="uq_review_runs_contract_run_no"),
        UniqueConstraint("thread_id", name="uq_review_runs_thread_id"),
        Index(
            "uq_review_runs_one_active_per_contract",
            "contract_id",
            unique=True,
            postgresql_where=text(
                "status IN ('queued', 'running', 'awaiting_review', 'building_report')"
            ),
        ),
        Index("ix_review_runs_status_created_at", "status", "created_at"),
        Index("ix_review_runs_contract_created_at", text("contract_id"), text("created_at DESC")),
        CheckConstraint("run_no >= 1", name="run_no_positive"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    contract_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("contracts.id", ondelete="CASCADE"), nullable=False
    )
    run_no: Mapped[int] = mapped_column(Integer, nullable=False)
    triggered_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    status: Mapped[RunStatus] = mapped_column(
        run_status_enum, nullable=False, server_default=text("'queued'")
    )
    thread_id: Mapped[str] = mapped_column(Text, nullable=False)
    graph_version: Mapped[str] = mapped_column(String(50), nullable=False)
    llm_model: Mapped[str] = mapped_column(String(100), nullable=False)
    embedding_model: Mapped[str] = mapped_column(String(100), nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(50), nullable=False)
    resume_requested_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    error_code: Mapped[str | None] = mapped_column(String(80), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = _created_at()


class RunRuleSnapshot(Base):
    __tablename__ = "run_rule_snapshots"
    __table_args__ = (UniqueConstraint("run_id", "rule_id", name="uq_run_rule_snapshots_run_rule"),)

    run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("review_runs.id", ondelete="CASCADE"), primary_key=True
    )
    rule_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("rules.id", ondelete="RESTRICT"), nullable=False
    )
    rule_version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("rule_versions.id", ondelete="RESTRICT"), primary_key=True
    )
    created_at: Mapped[datetime] = _created_at()


class RunClauseClassification(Base):
    __tablename__ = "run_clause_classifications"
    __table_args__ = (
        Index("ix_run_clause_classifications_run_type", "run_id", "clause_type"),
        CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)",
            name="confidence_range",
        ),
    )

    run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("review_runs.id", ondelete="CASCADE"), primary_key=True
    )
    clause_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("clauses.id", ondelete="CASCADE"), primary_key=True
    )
    clause_type: Mapped[str] = mapped_column(
        String(50), ForeignKey("clause_types.code", ondelete="RESTRICT"), nullable=False
    )
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(4, 3), nullable=True)
    needs_manual_review: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    classifier_model: Mapped[str] = mapped_column(String(100), nullable=False)
    classifier_prompt_version: Mapped[str] = mapped_column(String(50), nullable=False)
    created_at: Mapped[datetime] = _created_at()


class Finding(Base):
    __tablename__ = "findings"
    __table_args__ = (
        ForeignKeyConstraint(
            ["run_id", "rule_version_id"],
            ["run_rule_snapshots.run_id", "run_rule_snapshots.rule_version_id"],
            name="fk_findings_run_snapshot",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["contract_id", "clause_id"],
            ["clauses.contract_id", "clauses.id"],
            name="fk_findings_contract_clause",
            ondelete="CASCADE",
        ),
        Index(
            "uq_findings_dedupe",
            "run_id",
            "rule_version_id",
            "finding_type",
            "clause_id",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
        Index("ix_findings_run_created_at", "run_id", "created_at"),
        Index("ix_findings_contract_run", "contract_id", "run_id"),
        CheckConstraint(
            "finding_type <> 'clause_risk' OR (clause_id IS NOT NULL AND page_start IS NOT NULL)",
            name="clause_risk_requires_clause_and_page",
        ),
        CheckConstraint(
            "finding_type <> 'clause_risk' OR needs_manual_review OR quote IS NOT NULL",
            name="verified_clause_risk_requires_quote",
        ),
        CheckConstraint(
            "finding_type <> 'clause_risk' OR quote IS NOT NULL OR (needs_manual_review AND risk_level = 'unknown')",
            name="unquoted_clause_risk_is_manual_unknown",
        ),
        CheckConstraint(
            "finding_type <> 'missing_clause' OR (clause_id IS NULL AND quote IS NULL AND page_start IS NULL AND risk_level <> 'unknown')",
            name="missing_clause_shape",
        ),
        CheckConstraint(
            "(quote IS NULL AND quote_char_start IS NULL AND quote_char_end IS NULL) "
            "OR (quote IS NOT NULL AND quote_char_start IS NOT NULL AND quote_char_end IS NOT NULL "
            "AND quote_char_end > quote_char_start)",
            name="quote_offsets_consistent",
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("review_runs.id", ondelete="CASCADE"), nullable=False
    )
    contract_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("contracts.id", ondelete="CASCADE"), nullable=False
    )
    rule_version_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    clause_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    finding_type: Mapped[FindingType] = mapped_column(finding_type_enum, nullable=False)
    risk_level: Mapped[RiskLevel] = mapped_column(risk_level_enum, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    quote: Mapped[str | None] = mapped_column(Text, nullable=True)
    quote_char_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    quote_char_end: Mapped[int | None] = mapped_column(Integer, nullable=True)
    page_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    page_end: Mapped[int | None] = mapped_column(Integer, nullable=True)
    suggested_wording: Mapped[str | None] = mapped_column(Text, nullable=True)
    needs_manual_review: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(4, 3), nullable=True)
    created_at: Mapped[datetime] = _created_at()


class FindingDecision(Base):
    __tablename__ = "finding_decisions"
    __table_args__ = (
        Index("ix_finding_decisions_reviewer_id", "reviewer_id"),
        CheckConstraint("length(btrim(comment)) > 0", name="comment_non_blank"),
        CheckConstraint(
            "action = 'edit' OR (edited_risk_level IS NULL AND edited_reason IS NULL "
            "AND edited_suggested_wording IS NULL)",
            name="non_edit_has_no_edited_fields",
        ),
        CheckConstraint(
            "action <> 'edit' OR (edited_risk_level IS NOT NULL OR edited_reason IS NOT NULL "
            "OR edited_suggested_wording IS NOT NULL)",
            name="edit_has_edited_field",
        ),
        CheckConstraint(
            "edited_risk_level IS NULL OR edited_risk_level <> 'unknown'",
            name="edited_risk_known",
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    finding_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("findings.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    reviewer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    action: Mapped[DecisionAction] = mapped_column(decision_action_enum, nullable=False)
    comment: Mapped[str] = mapped_column(Text, nullable=False)
    edited_risk_level: Mapped[RiskLevel | None] = mapped_column(risk_level_enum, nullable=True)
    edited_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    edited_suggested_wording: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class Report(Base):
    __tablename__ = "reports"
    __table_args__ = (
        UniqueConstraint("run_id", name="uq_reports_run_id"),
        Index("ix_reports_contract_generated_at", "contract_id", text("generated_at DESC")),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("review_runs.id", ondelete="CASCADE"), nullable=False
    )
    contract_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("contracts.id", ondelete="CASCADE"), nullable=False
    )
    schema_version: Mapped[str] = mapped_column(String(20), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    generated_at: Mapped[datetime] = _created_at()


class LlmCall(Base):
    __tablename__ = "llm_calls"
    __table_args__ = (Index("ix_llm_calls_run_node", "run_id", "node"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("review_runs.id", ondelete="CASCADE"), nullable=False
    )
    node: Mapped[str] = mapped_column(String(50), nullable=False)
    model: Mapped[str] = mapped_column(String(100), nullable=False)
    attempt: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("1"))
    prompt_tokens: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    completion_tokens: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    cost_usd: Mapped[Decimal] = mapped_column(
        Numeric(12, 6), nullable=False, server_default=text("0")
    )
    created_at: Mapped[datetime] = _created_at()


class LoginAttempt(Base):
    __tablename__ = "login_attempts"
    __table_args__ = (
        Index("ix_login_attempts_email_time", "email_hash", text("attempted_at DESC")),
        Index("ix_login_attempts_ip_time", "ip", text("attempted_at DESC")),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    email_hash: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    ip: Mapped[str] = mapped_column(INET, nullable=False)
    succeeded: Mapped[bool] = mapped_column(Boolean, nullable=False)
    attempted_at: Mapped[datetime] = _created_at()
