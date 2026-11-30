"""Accounts: argon2id password hashing, signed stateless session tokens, and the
`current_user` dependency. Tokens are signed with itsdangerous (no server-side
session store); logout is client-side (drop the token).
"""

from __future__ import annotations

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from fastapi import Depends, Header, HTTPException
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from sqlalchemy.ext.asyncio import AsyncSession

from .config import get_settings
from .db import get_session
from .models import User

TOKEN_MAX_AGE = 90 * 24 * 3600  # 90 days

# argon2id with the RFC 9106 "low memory" profile, pinned so a library upgrade
# can't silently change it: 3 passes, 64 MiB, 4 lanes. verify() runs in constant
# time for a given hash; check_needs_rehash upgrades old hashes on login.
_ph = PasswordHasher(time_cost=3, memory_cost=64 * 1024, parallelism=4, hash_len=32, salt_len=16, type=Type.ID)

# Verified against when the email is unknown, so a login for a missing account
# costs the same hash time as a real one and doesn't reveal which emails exist.
_DUMMY_HASH = _ph.hash("not a real password, only for timing")


def hash_password(password: str) -> str:
    return _ph.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    try:
        return _ph.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def needs_rehash(password_hash: str) -> bool:
    return _ph.check_needs_rehash(password_hash)


def _serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(get_settings().session_secret, salt="session")


def issue_token(user_id: int) -> str:
    return _serializer().dumps({"uid": user_id})


def read_token(token: str) -> int | None:
    try:
        data = _serializer().loads(token, max_age=TOKEN_MAX_AGE)
    except (BadSignature, SignatureExpired):
        return None
    uid = data.get("uid") if isinstance(data, dict) else None
    return uid if isinstance(uid, int) else None


async def optional_user(
    authorization: str | None = Header(default=None),
    session: AsyncSession = Depends(get_session),
) -> User | None:
    """The signed-in user, or None for a guest. A missing, invalid, or expired
    token is treated as a guest (callers apply guest limits), not an error."""
    if not authorization or not authorization.startswith("Bearer "):
        return None
    uid = read_token(authorization[len("Bearer ") :])
    if uid is None:
        return None
    return await session.get(User, uid)


async def current_user(
    authorization: str | None = Header(default=None),
    session: AsyncSession = Depends(get_session),
) -> User:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="missing bearer token")
    uid = read_token(authorization[len("Bearer ") :])
    if uid is None:
        raise HTTPException(status_code=401, detail="invalid or expired token")
    user = await session.get(User, uid)
    if user is None:
        raise HTTPException(status_code=401, detail="unknown user")
    return user
