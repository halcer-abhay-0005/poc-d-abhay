import re
import uuid

from pydantic import field_validator

from app.schemas.common import ApiModel

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class RegisterRequest(ApiModel):
    email: str
    password: str
    full_name: str

    @field_validator("email")
    @classmethod
    def valid_email(cls, value: str) -> str:
        value = value.strip().lower()
        if len(value) > 320 or not EMAIL_RE.match(value):
            raise ValueError("Enter a valid email address.")
        return value

    @field_validator("full_name")
    @classmethod
    def valid_full_name(cls, value: str) -> str:
        value = value.strip()
        if not value or len(value) > 200:
            raise ValueError("Full name must be between 1 and 200 characters.")
        return value


class LoginRequest(ApiModel):
    email: str
    password: str


class TokenResponse(ApiModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int


class MeResponse(ApiModel):
    id: uuid.UUID
    email: str
    full_name: str
    role: str


class UserSummary(ApiModel):
    id: uuid.UUID
    email: str
    full_name: str
    role: str
