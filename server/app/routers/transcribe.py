"""POST /v1/transcribe - upload a short clip, get back recognized text and,
when the card's expected tones are supplied, a per-syllable tone verdict.

Both come from a SINGLE faster-whisper pass (word timings feed the tone engine),
so word check + tone cost one request and one model run. The heavy CPU work runs
in a threadpool so it never blocks the event loop. Transcriber and tone analyzer
are injected so tests can substitute fakes without faster-whisper, av, or numpy.

Abuse limits, because whisper borrows ~400 MB per run on a 2 GB box shared with
other services:
- rate: per account for signed-in users, per IP for guests (guests can be
  turned off entirely with MANDARIN_TRANSCRIBE_ALLOW_GUESTS=false);
- size and duration: MANDARIN_MAX_CLIP_BYTES and MANDARIN_MAX_CLIP_SECONDS;
- concurrency: MANDARIN_TRANSCRIBE_SLOTS runs at once, a few more wait briefly.
Anything over a limit gets 429 (or 413 for size) with a Retry-After header.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from functools import lru_cache
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from starlette.concurrency import run_in_threadpool

from ..audio_decode import ClipTooLong
from ..auth import optional_user
from ..config import get_settings
from ..limits import Busy, ConcurrencyGate, SlidingWindowLimiter, client_ip, too_many
from ..models import User
from ..transcribe_engine import transcribe_clip

router = APIRouter(prefix="/v1", tags=["transcribe"])

MAX_SYLLABLES = 16  # a practice answer is a handful of syllables; reject abuse

Transcriber = Callable[[bytes, str], str]
# (data, filename, expected_tones) -> {"text": str, "tone": {...}}
ToneAnalyzer = Callable[[bytes, str, list[int]], dict]


def get_transcriber() -> Transcriber:
    return transcribe_clip


def get_tone_analyzer() -> ToneAnalyzer:
    # Imported lazily: pulls in the whisper detailed pass, av, and numpy, none of
    # which the text-only path or the tests need.
    from ..tone_analysis import analyze_clip

    return analyze_clip


@lru_cache
def guest_limiter() -> SlidingWindowLimiter:
    s = get_settings()
    return SlidingWindowLimiter(s.transcribe_guest_limit, s.transcribe_window_s)


@lru_cache
def user_limiter() -> SlidingWindowLimiter:
    s = get_settings()
    return SlidingWindowLimiter(s.transcribe_user_limit, s.transcribe_window_s)


@lru_cache
def whisper_gate() -> ConcurrencyGate:
    s = get_settings()
    return ConcurrencyGate(s.transcribe_slots, s.transcribe_max_waiting, s.transcribe_wait_s)


def _parse_tones(raw: Optional[str]) -> Optional[list[int]]:
    """Parse the optional `tones` form field: a JSON array of tone numbers
    (1-4, 5=neutral). Returns None when absent, raises 400 when malformed."""
    if raw is None or raw.strip() == "":
        return None
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="tones must be a JSON array")
    if not isinstance(parsed, list) or not all(isinstance(t, int) for t in parsed):
        raise HTTPException(status_code=400, detail="tones must be a JSON array of integers")
    if not parsed or len(parsed) > MAX_SYLLABLES:
        raise HTTPException(status_code=400, detail="tones out of range")
    if not all(0 <= t <= 5 for t in parsed):
        raise HTTPException(status_code=400, detail="each tone must be 0-5")
    return parsed


def _check_rate(request: Request, user: User | None) -> None:
    if user is not None:
        wait = user_limiter().hit(f"user:{user.id}")
    elif get_settings().transcribe_allow_guests:
        wait = guest_limiter().hit(f"ip:{client_ip(request)}")
    else:
        raise HTTPException(status_code=401, detail="sign in to use the speech check")
    if wait is not None:
        raise too_many(wait)


@router.post("/transcribe")
async def transcribe(
    request: Request,
    clip: UploadFile = File(...),
    tones: Optional[str] = Form(default=None),
    user: User | None = Depends(optional_user),
    transcriber: Transcriber = Depends(get_transcriber),
    tone_analyzer: ToneAnalyzer = Depends(get_tone_analyzer),
) -> dict:
    _check_rate(request, user)

    max_bytes = get_settings().max_clip_bytes
    data = await clip.read(max_bytes + 1)
    if not data:
        raise HTTPException(status_code=400, detail="empty clip")
    if len(data) > max_bytes:
        raise HTTPException(status_code=413, detail="clip too large")

    expected_tones = _parse_tones(tones)
    filename = clip.filename or "clip.webm"

    try:
        async with whisper_gate().slot():
            return await _run(data, filename, expected_tones, transcriber, tone_analyzer)
    except Busy:
        raise too_many(get_settings().transcribe_wait_s, "speech check is busy, try again") from None
    except ClipTooLong:
        raise HTTPException(status_code=413, detail="clip too long") from None
    except ValueError:
        # av raises ValueError subclasses for input it can't decode.
        raise HTTPException(status_code=400, detail="could not decode the audio") from None


async def _run(
    data: bytes,
    filename: str,
    expected_tones: Optional[list[int]],
    transcriber: Transcriber,
    tone_analyzer: ToneAnalyzer,
) -> dict:
    if expected_tones is None:
        text = await run_in_threadpool(transcriber, data, filename)
        return {"text": text, "language": "zh"}

    # One pass gives text + per-syllable tone. If the tone stage fails (bad audio,
    # av missing), degrade to text-only rather than 500 the word check. A clip
    # that is too long is not a tone failure: let it reach the 413 handler.
    try:
        result = await run_in_threadpool(tone_analyzer, data, filename, expected_tones)
    except ClipTooLong:
        raise
    except Exception:
        text = await run_in_threadpool(transcriber, data, filename)
        return {"text": text, "language": "zh", "tone": None}
    return {"text": result.get("text", ""), "language": "zh", "tone": result.get("tone")}
