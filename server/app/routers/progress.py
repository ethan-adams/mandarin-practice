"""Server-owned progress. GET returns the canonical snapshot; PUT merges the
client's snapshot into it (never clobber) and returns the merged result, which the
client then applies. Replaces the encrypted-sync `/v1/blob` path.

The merge is a union, so without a ceiling an account could grow its row by a
full request body on every PUT. The merged snapshot is capped at
MANDARIN_MAX_SNAPSHOT_BYTES (413 past it) and saves are rate limited per
account."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from functools import lru_cache

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth import current_user
from ..config import get_settings
from ..db import get_session
from ..limits import SlidingWindowLimiter, too_many
from ..models import Progress, User
from ..progress_merge import is_snapshot, merge_snapshots

router = APIRouter(prefix="/v1", tags=["progress"])


@lru_cache
def save_limiter() -> SlidingWindowLimiter:
    s = get_settings()
    return SlidingWindowLimiter(s.progress_save_limit, s.progress_save_window_s)


def _stored_size(snapshot: dict) -> int:
    """Bytes the snapshot takes as JSON. Raises ValueError for NaN or Infinity,
    which Postgres JSON cannot store."""
    return len(json.dumps(snapshot, allow_nan=False, separators=(",", ":")).encode())


@router.get("/progress")
async def get_progress(
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
) -> dict:
    row = await session.get(Progress, user.id)
    return {"snapshot": row.snapshot if row else None}


@router.put("/progress")
async def put_progress(
    body: dict,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
) -> dict:
    wait = save_limiter().hit(f"user:{user.id}")
    if wait is not None:
        raise too_many(wait)
    incoming = body.get("snapshot")
    if not is_snapshot(incoming):
        raise HTTPException(status_code=422, detail="invalid snapshot")
    row = await session.get(Progress, user.id)
    # A stored row that fails the guard (saved before the guard was strict)
    # is replaced, not merged, so it cannot break this account's saves.
    stored = row.snapshot if row and is_snapshot(row.snapshot) else None
    merged = merge_snapshots(stored, incoming)
    try:
        too_big = _stored_size(merged) > get_settings().max_snapshot_bytes
    except ValueError:
        raise HTTPException(status_code=422, detail="invalid snapshot") from None
    if too_big:
        raise HTTPException(status_code=413, detail="progress snapshot too large")
    now = datetime.now(timezone.utc).isoformat()
    if row is None:
        session.add(Progress(user_id=user.id, snapshot=merged, updated_at=now))
    else:
        row.snapshot = merged
        row.updated_at = now
    await session.commit()
    return {"snapshot": merged}
