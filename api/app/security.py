"""Passwords and session tokens.

Passwords use Argon2id (PRD 11.1). The session token goes to the browser in an
HttpOnly cookie. The database keeps only the SHA-256 hash of the token.
"""

import hashlib
import secrets

from argon2 import PasswordHasher, Type
from argon2.exceptions import Argon2Error, InvalidHashError

# OWASP-style low-memory setting that still is Argon2id.
_hasher = PasswordHasher(
    time_cost=2,
    memory_cost=19456,
    parallelism=1,
    hash_len=32,
    salt_len=16,
    type=Type.ID,
)

_DUMMY_HASH = _hasher.hash("campus-intelligence-dummy-password")


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (Argon2Error, InvalidHashError):
        return False


def dummy_verify(password: str) -> None:
    """Spend the same time when the email does not exist."""
    try:
        _hasher.verify(_DUMMY_HASH, password)
    except (Argon2Error, InvalidHashError):
        pass


def new_session_token() -> str:
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()
