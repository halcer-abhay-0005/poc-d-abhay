from functools import lru_cache

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

_hasher = PasswordHasher()


def validate_password(password: str, email: str) -> None:
    problems: list[str] = []
    if len(password) < 12:
        problems.append("at least 12 characters")
    if len(password) > 200:
        problems.append("at most 200 characters")
    if password.strip().lower() == email.strip().lower() or (
        email and email.lower() in password.lower() and len(password) < 20
    ):
        problems.append("must not be based on the email address")
    if problems:
        raise ValueError("Password " + ", ".join(problems) + ".")


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


@lru_cache(maxsize=1)
def dummy_password_hash() -> str:
    return _hasher.hash("dummy-password-used-only-for-timing-equalisation")


def _needs_rehash(password_hash: str) -> bool:
    return _hasher.check_needs_rehash(password_hash)
