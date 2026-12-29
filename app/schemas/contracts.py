import uuid
from datetime import date, datetime

from pydantic import field_validator

from app.db.enums import ContractStatus
from app.schemas.common import ApiModel


class ContractUpdate(ApiModel):
    title: str | None = None
    vendor_name: str | None = None
    effective_date: date | None = None
    expiry_date: date | None = None

    @field_validator("title")
    @classmethod
    def valid_title(cls, value: str | None) -> str | None:
        if value is None:
            return value
        value = value.strip()
        if not value or len(value) > 300:
            raise ValueError("Title must be between 1 and 300 characters.")
        return value

    @field_validator("vendor_name")
    @classmethod
    def valid_vendor(cls, value: str | None) -> str | None:
        if value is None:
            return value
        value = value.strip()
        if not value or len(value) > 200:
            raise ValueError("Vendor name must be between 1 and 200 characters.")
        return value


class ContractResponse(ApiModel):
    id: uuid.UUID
    title: str
    vendor_name: str
    effective_date: date | None
    expiry_date: date | None
    status: ContractStatus
    original_filename: str
    mime_type: str
    size_bytes: int
    sha256: str
    page_count: int | None
    created_by: uuid.UUID
    created_at: datetime
    updated_at: datetime


class AssignmentResponse(ApiModel):
    contract_id: uuid.UUID
    reviewer_id: uuid.UUID
    assigned_by: uuid.UUID
    assigned_at: datetime


def validate_date_range(effective_date: date | None, expiry_date: date | None) -> None:
    if effective_date and expiry_date and effective_date > expiry_date:
        raise ValueError("effective_date must be on or before expiry_date.")
