import uuid
from datetime import datetime

from pydantic import field_validator

from app.db.enums import DECISION_RISK_LEVELS, RiskLevel
from app.schemas.common import ApiModel


class RuleCreate(ApiModel):
    clause_type: str
    title: str
    preferred_wording: str
    unacceptable_wording: str
    guidance: str | None = None
    severity: str
    is_required: bool = False

    @field_validator("title")
    @classmethod
    def valid_title(cls, value: str) -> str:
        value = value.strip()
        if not value or len(value) > 200:
            raise ValueError("Title must be between 1 and 200 characters.")
        return value

    @field_validator("preferred_wording", "unacceptable_wording")
    @classmethod
    def valid_wording(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Wording must not be blank.")
        return value

    @field_validator("guidance")
    @classmethod
    def valid_guidance(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("Guidance must not be blank when provided.")
        return value.strip() if value else value

    @field_validator("severity")
    @classmethod
    def valid_severity(cls, value: str) -> str:
        if value not in DECISION_RISK_LEVELS:
            raise ValueError("Severity must be one of low, medium, high, critical.")
        return value

    @field_validator("clause_type")
    @classmethod
    def valid_clause_type(cls, value: str) -> str:
        value = value.strip()
        if value == "other":
            raise ValueError("'other' cannot be used as a rule clause type.")
        return value


class RuleUpdate(ApiModel):
    clause_type: str | None = None
    title: str | None = None
    preferred_wording: str | None = None
    unacceptable_wording: str | None = None
    guidance: str | None = None
    severity: str | None = None
    is_required: bool | None = None

    @field_validator("title")
    @classmethod
    def valid_title(cls, value: str | None) -> str | None:
        if value is None:
            return value
        value = value.strip()
        if not value or len(value) > 200:
            raise ValueError("Title must be between 1 and 200 characters.")
        return value

    @field_validator("preferred_wording", "unacceptable_wording")
    @classmethod
    def valid_wording(cls, value: str | None) -> str | None:
        if value is None:
            return value
        value = value.strip()
        if not value:
            raise ValueError("Wording must not be blank.")
        return value

    @field_validator("severity")
    @classmethod
    def valid_severity(cls, value: str | None) -> str | None:
        if value is None:
            return value
        if value not in DECISION_RISK_LEVELS:
            raise ValueError("Severity must be one of low, medium, high, critical.")
        return value

    @field_validator("clause_type")
    @classmethod
    def valid_clause_type(cls, value: str | None) -> str | None:
        if value is None:
            return value
        value = value.strip()
        if value == "other":
            raise ValueError("'other' cannot be used as a rule clause type.")
        return value


class RuleVersionResponse(ApiModel):
    id: uuid.UUID
    rule_id: uuid.UUID
    version_no: int
    clause_type: str
    title: str
    preferred_wording: str
    unacceptable_wording: str
    guidance: str | None
    severity: RiskLevel
    is_required: bool
    embedding_model: str
    created_by: uuid.UUID
    created_at: datetime


class RuleResponse(ApiModel):
    id: uuid.UUID
    is_active: bool
    created_at: datetime
    updated_at: datetime
    current_version: RuleVersionResponse
