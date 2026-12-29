import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest

from app.config import Settings
from app.errors import AppError
from app.providers import rule_embedding_text
from app.providers.base import EMBEDDING_DIMENSIONS, EmbeddingProviderError, validate_embeddings
from app.providers.fake import FakeEmbeddingProvider
from app.security.passwords import hash_password, validate_password, verify_password
from app.security.tokens import create_access_token, decode_access_token
from app.services.contract_service import validate_upload


def test_password_policy_and_hashing():
    validate_password("A-long-enough-password-1", "user@example.test")
    with pytest.raises(ValueError):
        validate_password("short", "user@example.test")
    with pytest.raises(ValueError):
        validate_password("user@example.test", "user@example.test")
    hashed = hash_password("A-long-enough-password-1")
    assert hashed.startswith("$argon2id$")
    assert verify_password("A-long-enough-password-1", hashed)
    assert not verify_password("wrong-password-value", hashed)
    assert not verify_password("anything", "not-a-hash")


def test_jwt_round_trip_and_expiry():
    settings = Settings(
        jwt_secret="unit-test-secret-that-is-long-enough-123456", jwt_expires_minutes=30
    )
    user_id = uuid.uuid4()
    token, expires_in = create_access_token(user_id, settings)
    assert expires_in == 1800
    payload = decode_access_token(token, settings)
    assert payload["sub"] == str(user_id)
    assert payload["jti"]
    past = datetime.now(UTC) - timedelta(minutes=5)
    expired = jwt.encode(
        {"sub": str(user_id), "iat": past - timedelta(minutes=1), "exp": past, "jti": "x"},
        settings.jwt_secret,
        algorithm="HS256",
    )
    with pytest.raises(AppError) as exc:
        decode_access_token(expired, settings)
    assert exc.value.status_code == 401


async def test_fake_embeddings_are_deterministic_and_units():
    provider = FakeEmbeddingProvider()
    vectors = await provider.embed(["alpha", "alpha", "beta"])
    assert len(vectors) == 3
    assert vectors[0] == vectors[1]
    assert vectors[0] != vectors[2]
    assert all(len(v) == EMBEDDING_DIMENSIONS for v in vectors)
    assert abs(sum(x * x for x in vectors[0]) - 1.0) < 1e-9


def test_embedding_validation_rejects_wrong_shape():
    with pytest.raises(EmbeddingProviderError):
        validate_embeddings([[0.0] * 10], 1)
    with pytest.raises(EmbeddingProviderError):
        validate_embeddings([], 1)


def test_rule_embedding_text_contains_all_fields():
    text = rule_embedding_text(
        title="Minimum liability cap",
        clause_type="liability_cap",
        preferred_wording="12 months fees",
        unacceptable_wording="no cap",
        guidance="watch for carve-outs",
    )
    for fragment in (
        "Minimum liability cap",
        "liability_cap",
        "12 months fees",
        "no cap",
        "watch for carve-outs",
    ):
        assert fragment in text


def test_upload_validation(make_docx):
    pdf = b"%PDF-1.4\nhello"
    assert validate_upload("a.pdf", pdf, 1024)[1] == "application/pdf"
    assert validate_upload("a.docx", make_docx(), 1024)[1].endswith("wordprocessingml.document")
    with pytest.raises(AppError) as exc:
        validate_upload("a.txt", b"hello", 1024)
    assert exc.value.status_code == 415
    with pytest.raises(AppError) as exc:
        validate_upload("a.pdf", b"not a pdf", 1024)
    assert exc.value.status_code == 415
    with pytest.raises(AppError) as exc:
        validate_upload("a.pdf", pdf, 3)
    assert exc.value.status_code == 413
    with pytest.raises(AppError) as exc:
        validate_upload("a.docx", b"not a zip", 1024)
    assert exc.value.status_code == 415
