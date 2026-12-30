import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import field_validator

from app.db.enums import RunStatus
from app.schemas.common import ApiModel


class RunMetrics(ApiModel):
    llm_calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_latency_ms: int = 0
    cost_usd: Decimal = Decimal("0")


class RunResponse(ApiModel):
    id: uuid.UUID
    contract_id: uuid.UUID
    run_no: int
    status: RunStatus
    triggered_by: uuid.UUID
    graph_version: str
    llm_model: str
    embedding_model: str
    prompt_version: str
    resume_requested_at: datetime | None
    error_code: str | None
    error_message: str | None
    started_at: datetime | None
    completed_at: datetime | None
    created_at: datetime
    metrics: RunMetrics = RunMetrics()


class ReviewStartResponse(ApiModel):
    run_id: uuid.UUID
    status: RunStatus
    status_url: str


class DecisionEdit(ApiModel):
    risk_level: str | None = None
    reason: str | None = None
    suggested_wording: str | None = None


class FindingDecisionRequest(ApiModel):
    action: Literal["accept", "reject", "edit"]
    comment: str
    edited: DecisionEdit | None = None

    @field_validator("comment")
    @classmethod
    def comment_non_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Comment must not be blank.")
        if len(value) > 5000:
            raise ValueError("Comment is too long.")
        return value


class FindingDecisionView(ApiModel):
    action: str
    comment: str
    reviewer_id: uuid.UUID
    decided_at: datetime
    updated_at: datetime
    edited_risk_level: str | None
    edited_reason: str | None
    edited_suggested_wording: str | None


class FindingResponse(ApiModel):
    id: uuid.UUID
    run_id: uuid.UUID
    contract_id: uuid.UUID
    rule_version_id: uuid.UUID
    rule_title: str | None = None
    rule_version_no: int | None = None
    clause_id: uuid.UUID | None
    finding_type: str
    risk_level: str
    reason: str
    quote: str | None
    quote_char_start: int | None
    quote_char_end: int | None
    page_start: int | None
    page_end: int | None
    suggested_wording: str | None
    needs_manual_review: bool
    confidence: float | None
    created_at: datetime
    decision: FindingDecisionView | None = None


class DecisionResponse(ApiModel):
    finding_id: uuid.UUID
    action: str
    comment: str
    decision: DecisionEdit
    run: dict[str, Any]


class ReportResponse(ApiModel):
    id: uuid.UUID
    run_id: uuid.UUID
    contract_id: uuid.UUID
    schema_version: str
    payload: dict[str, Any]
    generated_at: datetime
