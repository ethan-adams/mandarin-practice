"""Accounts: register / login / me. Email + password, argon2id, signed bearer
token. Logout is client-side (drop the token).

Both register and login are rate limited per IP (login also per email), and
password hashing runs off the event loop behind a small gate, because each
argon2 hash takes 64 MiB on a 2 GB box.
"""

from __future__ import annotations

from datetime import datetime, timezone
from functools import lru_cache

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from ..auth import current_user, hash_password, issue_token, needs_rehash, verify_password
from ..config import get_settings
from ..db import get_session
from ..limits import Busy, ConcurrencyGate, SlidingWindowLimiter, client_ip, too_many
from ..models import User

router = APIRouter(prefix="/v1/auth", tags=["auth"])


class Credentials(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=200)


class AuthResult(BaseModel):
    token: str
    email: str


@lru_cache
def login_ip_limiter() -> SlidingWindowLimiter:
    s = get_settings()
    return SlidingWindowLimiter(s.login_ip_limit, s.login_window_s)


@lru_cache
def login_email_limiter() -> SlidingWindowLimiter:
    s = get_settings()
    return SlidingWindowLimiter(s.login_email_limit, s.login_window_s)


@lru_cache
def register_ip_limiter() -> SlidingWindowLimiter:
    s = get_settings()
    return SlidingWindowLimiter(s.register_ip_limit, s.register_window_s)


@lru_cache
def hash_gate() -> ConcurrencyGate:
    return ConcurrencyGate(get_settings().hash_slots, max_waiting=8, wait_s=10.0)


async def _hashing(fn, *args):
    """Run an argon2 call in the threadpool, at most `hash_slots` at a time."""
    try:
        async with hash_gate().slot():
            return await run_in_threadpool(fn, *args)
    except Busy:
        raise too_many(5, "server busy, try again") from None


@router.post("/register", response_model=AuthResult)
async def register(
    body: Credentials, request: Request, session: AsyncSession = Depends(get_session)
) -> AuthResult:
    wait = register_ip_limiter().hit(client_ip(request))
    if wait is not None:
        raise too_many(wait)
    email = body.email.lower()
    existing = (
        await session.execute(select(User).where(User.email == email))
    ).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(status_code=409, detail="email already registered")
    user = User(
        email=email,
        password_hash=await _hashing(hash_password, body.password),
        created_at=datetime.now(timezone.utc).isoformat(),
    )
    session.add(user)
    await session.commit()
    await session.refresh(user)
    return AuthResult(token=issue_token(user.id), email=user.email)


@router.post("/login", response_model=AuthResult)
async def login(
    body: Credentials, request: Request, session: AsyncSession = Depends(get_session)
) -> AuthResult:
    email = body.email.lower()
    for limiter, key in ((login_ip_limiter(), client_ip(request)), (login_email_limiter(), email)):
        wait = limiter.hit(key)
        if wait is not None:
            raise too_many(wait)
    user = (
        await session.execute(select(User).where(User.email == email))
    ).scalar_one_or_none()
    # Uniform failure, and the same hash work whether or not the email exists.
    ok = await _hashing(verify_password, user.password_hash if user else None, body.password)
    if user is None or not ok:
        raise HTTPException(status_code=401, detail="invalid email or password")
    if needs_rehash(user.password_hash):
        user.password_hash = await _hashing(hash_password, body.password)
        await session.commit()
    return AuthResult(token=issue_token(user.id), email=user.email)


@router.get("/me")
async def me(user: User = Depends(current_user)) -> dict:
    return {"email": user.email, "id": user.id}
