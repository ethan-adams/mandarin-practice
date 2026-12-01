"""The clip decoder only accepts the audio containers a browser recorder sends.

ffmpeg has demuxers for text formats (SDP, RTSP, playlists) that make it open
sockets or other URLs. An upload in one of those formats must be refused before
ffmpeg reads it."""

from __future__ import annotations

import struct
import time

import pytest

from app.audio_decode import UnsupportedContainer, check_container, decode_to_mono

SDP = b"v=0\no=- 0 0 IN IP4 127.0.0.1\ns=x\nc=IN IP4 127.0.0.1\nt=0 0\nm=audio 5004 RTP/AVP 0\n"
PLAYLIST = b"#EXTM3U\n#EXTINF:5,\nhttp://127.0.0.1:9/seg.ts\n#EXT-X-ENDLIST\n"
CONCAT = b"ffconcat version 1.0\nfile 'http://127.0.0.1:9/a.wav'\n"


def _wav(seconds: float = 0.5, rate: int = 16_000) -> bytes:
    body = b"\x80" * int(seconds * rate)
    header = struct.pack("<IHHIIHH", 16, 1, 1, rate, rate, 1, 8)
    return b"RIFF" + struct.pack("<I", 36 + len(body)) + b"WAVEfmt " + header + b"data" + struct.pack("<I", len(body)) + body


@pytest.mark.parametrize("data", [SDP, PLAYLIST, CONCAT, b"\x00\x01\x02", b""])
def test_non_audio_containers_are_refused(data):
    with pytest.raises(UnsupportedContainer):
        check_container(data)


@pytest.mark.parametrize(
    "head",
    [
        b"\x1a\x45\xdf\xa3" + b"\x00" * 8,  # WebM / Matroska
        b"OggS" + b"\x00" * 8,
        b"\x00\x00\x00\x1cftypisom",  # MP4
        _wav()[:12],
    ],
)
def test_recorder_containers_pass_the_check(head):
    check_container(head)


def test_sdp_upload_is_refused_before_ffmpeg_opens_a_socket():
    # Before the allow list, ffmpeg's SDP demuxer listened on a UDP port for
    # about 20 seconds while this request held the only whisper slot.
    started = time.monotonic()
    with pytest.raises(ValueError):
        decode_to_mono(SDP, max_seconds=15)
    assert time.monotonic() - started < 2


def test_ffmpeg_also_enforces_the_allow_list():
    av = pytest.importorskip("av")
    import io

    from app.audio_decode import ALLOWED_DEMUXERS

    with pytest.raises(ValueError):
        av.open(io.BytesIO(SDP), options={"format_whitelist": ALLOWED_DEMUXERS})


def test_wav_still_decodes():
    pytest.importorskip("av")
    samples, rate = decode_to_mono(_wav(0.5), max_seconds=15)
    assert rate == 16_000
    assert 7_000 < samples.size < 9_000


def test_route_answers_400_for_a_non_audio_upload():
    # The real transcriber and tone analyzer, no fakes: the upload is refused
    # at the decode step, before whisper is loaded.
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as client:
        plain = client.post("/v1/transcribe", files={"clip": ("clip.webm", SDP, "audio/webm")})
        with_tones = client.post(
            "/v1/transcribe", files={"clip": ("clip.webm", SDP, "audio/webm")}, data={"tones": "[1]"}
        )
    assert plain.status_code == 400
    assert with_tones.status_code == 400
