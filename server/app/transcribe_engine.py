"""faster-whisper transcription, isolated so the router stays testable.

The model is imported and loaded **lazily on first use** (not at import), so the
service boots without touching CTranslate2 or model weights, and RAM is only spent
once a real transcription happens. That is the deliberate choice for the 2 GB box (see
VISION.md). Output is normalized traditional -> simplified when opencc is present.
"""

from __future__ import annotations

from .audio_decode import decode_to_mono
from .config import get_settings

_model = None
_converter = "unset"


def _get_model():
    global _model
    if _model is None:
        from faster_whisper import WhisperModel  # heavy; lazy

        s = get_settings()
        _model = WhisperModel(
            s.whisper_model, device="cpu", compute_type=s.whisper_compute_type
        )
    return _model


def _to_simplified(text: str) -> str:
    global _converter
    if _converter == "unset":
        try:
            from opencc import OpenCC

            _converter = OpenCC("t2s")
        except Exception:
            _converter = None
    return _converter.convert(text) if _converter else text


def transcribe_clip(data: bytes, filename: str = "clip.webm") -> str:
    """Transcribe raw audio bytes to simplified-Chinese text. Blocking (CPU)."""
    return transcribe_detailed(data, filename)["text"]


def transcribe_detailed(
    data: bytes,
    filename: str = "clip.webm",
    word_timestamps: bool = False,
    samples=None,
) -> dict:
    """Transcribe and optionally return per-word timings from the SAME pass.

    Returns ``{"text": str, "words": [{"char": str, "start": float, "end": float}]}``.
    ``words`` is populated only when ``word_timestamps`` is requested; each Han
    character gets its own span (a multi-char Whisper word is split evenly across
    its characters) so the tone engine can line syllables up. Blocking (CPU).

    The clip is decoded once here (16 kHz mono, capped at MAX_CLIP_SECONDS; raises
    ClipTooLong past it) unless the caller passes already decoded `samples`."""
    if samples is None:
        samples, _sr = decode_to_mono(data, max_seconds=get_settings().max_clip_seconds)
    segments, _info = _get_model().transcribe(
        samples, language="zh", beam_size=1, word_timestamps=word_timestamps
    )
    segments = list(segments)
    text = "".join(seg.text for seg in segments).strip()
    words: list[dict] = []
    if word_timestamps:
        for seg in segments:
            for word in getattr(seg, "words", None) or []:
                words.extend(_split_word_chars(word))
    return {"text": _to_simplified(text), "words": words}


def _split_word_chars(word) -> list[dict]:
    """Split one Whisper word span into per-Han-character spans (even time)."""
    chars = [c for c in (word.word or "") if _is_han(c)]
    if not chars:
        return []
    start, end = float(word.start), float(word.end)
    step = (end - start) / len(chars)
    return [
        {"char": _to_simplified(c), "start": start + i * step, "end": start + (i + 1) * step}
        for i, c in enumerate(chars)
    ]


def _is_han(ch: str) -> bool:
    return "一" <= ch <= "鿿"
