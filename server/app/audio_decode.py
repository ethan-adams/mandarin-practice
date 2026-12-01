"""Decode a recorded clip (webm/opus, ogg, wav, ...) to mono float32 PCM.

PyAV (`av`) is the only media dep on the box - no soundfile/librosa (see VISION.md
for why those stay off the 2 GB box). Import is lazy so the module loads in tests
and local dev where av isn't installed; only a real decode needs it.
"""

from __future__ import annotations

import io

import numpy as np

TARGET_SR = 16_000  # plenty for F0 <= 400 Hz; matches Whisper's rate

# The only containers a browser recorder sends: WebM or Matroska, Ogg, MP4, WAV.
# ffmpeg would otherwise accept any of its demuxers, and some of those (SDP,
# RTSP, playlists) are text files that tell it to open sockets or other URLs.
ALLOWED_DEMUXERS = "matroska,webm,ogg,mov,mp4,m4a,3gp,3g2,mj2,wav"


class UnsupportedContainer(ValueError):
    """The upload is not one of the audio containers the recorder produces."""


def check_container(data: bytes) -> None:
    """Raise UnsupportedContainer unless the bytes start like WebM/Matroska,
    Ogg, MP4, or WAV. Runs before ffmpeg sees the upload."""
    head = data[:12]
    if (
        head.startswith(b"\x1a\x45\xdf\xa3")  # EBML: WebM, Matroska
        or head.startswith(b"OggS")
        or (head.startswith(b"RIFF") and head[8:12] == b"WAVE")
        or head[4:8] == b"ftyp"  # MP4 (Safari records audio/mp4)
    ):
        return
    raise UnsupportedContainer("unsupported audio container")


class ClipTooLong(ValueError):
    """The decoded audio runs past the allowed duration."""


def decode_to_mono(
    data: bytes, target_sr: int = TARGET_SR, max_seconds: float | None = None
) -> tuple[np.ndarray, int]:
    """Return (samples float32 in [-1,1], sample_rate). Resamples to target_sr
    mono. Raises on undecodable input, and raises ClipTooLong as soon as the
    decoded audio passes `max_seconds` (so a small but very long file can't make
    the box decode minutes of audio)."""
    max_samples = int(max_seconds * target_sr) if max_seconds else None
    check_container(data)
    import av  # heavy; lazy

    # format_whitelist makes ffmpeg itself refuse any other demuxer, in case its
    # probe disagrees with the check above.
    with av.open(io.BytesIO(data), options={"format_whitelist": ALLOWED_DEMUXERS}) as container:
        stream = next((s for s in container.streams if s.type == "audio"), None)
        if stream is None:
            raise ValueError("no audio stream in clip")
        resampler = av.audio.resampler.AudioResampler(format="flt", layout="mono", rate=target_sr)
        chunks: list[np.ndarray] = []
        total = 0
        for frame in container.decode(stream):
            for resampled in resampler.resample(frame):
                arr = resampled.to_ndarray()  # shape (1, n) for mono flt
                chunks.append(arr.reshape(-1))
                total += arr.size
            if max_samples is not None and total > max_samples:
                raise ClipTooLong(f"clip is longer than {max_seconds:g} s")
        # Flush the resampler's tail.
        for resampled in resampler.resample(None):
            arr = resampled.to_ndarray()
            chunks.append(arr.reshape(-1))

    if not chunks:
        return np.zeros(0, dtype=np.float32), target_sr
    return np.concatenate(chunks).astype(np.float32), target_sr
