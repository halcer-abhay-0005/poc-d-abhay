from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

DECISION_RISK = Literal["low", "medium", "high", "critical"]


class ClauseClassificationItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    clause_id: str
    clause_type: str
    confidence: float = Field(ge=0.0, le=1.0)
    needs_manual_review: bool = False


class ClauseClassificationBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    classifications: list[ClauseClassificationItem]


class ClauseInput(BaseModel):
    clause_id: str
    section_label: str | None = None
    text: str


class RuleInput(BaseModel):
    rule_id: str
    clause_type: str
    title: str
    preferred_wording: str
    unacceptable_wording: str
    guidance: str | None = None
    severity: str
    is_required: bool = False


class AssessmentDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rule_id: str
    risk_level: DECISION_RISK
    reason: str = Field(min_length=1)
    quote: str = Field(min_length=1)
    suggested_wording: str | None = None
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    needs_manual_review: bool = False

    @field_validator("quote")
    @classmethod
    def quote_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Quote must not be blank.")
        return value


class ClauseAssessment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    findings: list[AssessmentDraft]
