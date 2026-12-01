"""Abuse limits and hardening: transcribe auth and rate limits, the whisper
gate, clip caps, login limits, the production startup check, CORS, security
headers, and the request body cap."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

import pytest
from fastapi.testclient import TestClient

from app.audio_decode import ClipTooLong
from app.config import Settings, check_production, get_settings
from app.limits import Busy, ConcurrencyGate, SlidingWindowLimiter, ip_key
from app.main import app
from app.routers import auth as auth_routes
from app.routers import transcribe as transcribe_routes

CLIP = {"clip": ("clip.webm", b"\x00\x01\x02", "audio/webm")}


def _fake_transcriber(data: bytes, filename: str) -> str:
    return "你好"


@pytest.fixture
def client():
    app.dependency_overrides[transcribe_routes.get_transcriber] = lambda: _fake_transcriber
    try:
        with TestClient(app) as c:
            yield c
    finally:
        app.dependency_overrides.clear()


def _token(c: TestClient, email: str) -> str:
    r = c.post("/v1/auth/register", json={"email": email, "password": "password123"})
    assert r.status_code == 200, r.text
    return r.json()["token"]


# --- /v1/transcribe ---------------------------------------------------------------


def test_guest_rate_limit_returns_429_with_retry_after(client):
    transcribe_routes.guest_limiter().limit = 2
    assert client.post("/v1/transcribe", files=CLIP).status_code == 200
    assert client.post("/v1/transcribe", files=CLIP).status_code == 200
    r = client.post("/v1/transcribe", files=CLIP)
    assert r.status_code == 429
    assert int(r.headers["retry-after"]) >= 1


def test_signed_in_user_has_own_budget(client):
    transcribe_routes.guest_limiter().limit = 1
    transcribe_routes.user_limiter().limit = 2
    assert client.post("/v1/transcribe", files=CLIP).status_code == 200
    assert client.post("/v1/transcribe", files=CLIP).status_code == 429  # guest spent

    auth = {"Authorization": f"Bearer {_token(client, 'limits@example.com')}"}
    assert client.post("/v1/transcribe", files=CLIP, headers=auth).status_code == 200
    assert client.post("/v1/transcribe", files=CLIP, headers=auth).status_code == 200
    assert client.post("/v1/transcribe", files=CLIP, headers=auth).status_code == 429


def test_bad_token_counts_as_guest(client):
    transcribe_routes.guest_limiter().limit = 1
    bad = {"Authorization": "Bearer not-a-real-token"}
    assert client.post("/v1/transcribe", files=CLIP, headers=bad).status_code == 200
    assert client.post("/v1/transcribe", files=CLIP, headers=bad).status_code == 429


def test_guests_can_be_turned_off(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "transcribe_allow_guests", False)
    assert client.post("/v1/transcribe", files=CLIP).status_code == 401
    auth = {"Authorization": f"Bearer {_token(client, 'members@example.com')}"}
    assert client.post("/v1/transcribe", files=CLIP, headers=auth).status_code == 200


def test_clip_over_size_cap_is_413(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "max_clip_bytes", 2)
    r = client.post("/v1/transcribe", files=CLIP)
    assert r.status_code == 413


def test_clip_over_duration_cap_is_413(client):
    def too_long(data: bytes, filename: str) -> str:
        raise ClipTooLong("clip is longer than 15 s")

    app.dependency_overrides[transcribe_routes.get_transcriber] = lambda: too_long
    assert client.post("/v1/transcribe", files=CLIP).status_code == 413


def test_undecodable_clip_is_400(client):
    def cannot_decode(data: bytes, filename: str) -> str:
        raise ValueError("Invalid data found when processing input")

    app.dependency_overrides[transcribe_routes.get_transcriber] = lambda: cannot_decode
    assert client.post("/v1/transcribe", files=CLIP).status_code == 400


def test_busy_whisper_gate_returns_429(client, monkeypatch):
    class FullGate:
        @asynccontextmanager
        async def slot(self):
            raise Busy()
            yield  # pragma: no cover

    monkeypatch.setattr(transcribe_routes, "whisper_gate", lambda: FullGate())
    r = client.post("/v1/transcribe", files=CLIP)
    assert r.status_code == 429
    assert "retry-after" in r.headers


def test_gate_runs_one_at_a_time_and_turns_away_overflow():
    async def scenario():
        gate = ConcurrencyGate(slots=1, max_waiting=1, wait_s=0.05)
        order: list[str] = []

        async def job(name: str, hold: float):
            try:
                async with gate.slot():
                    order.append(f"start {name}")
                    await asyncio.sleep(hold)
                    order.append(f"end {name}")
            except Busy:
                order.append(f"busy {name}")

        # a holds the slot; b waits (too short) and times out; c finds the queue full.
        await asyncio.gather(job("a", 0.2), job("b", 0), job("c", 0))
        return order

    order = asyncio.run(scenario())
    assert order[0] == "start a"
    assert "busy b" in order and "busy c" in order
    assert order[-1] == "end a"


def test_sliding_window_frees_up_after_the_window():
    lim = SlidingWindowLimiter(limit=2, window_s=10)
    assert lim.hit("k", now=0) is None
    assert lim.hit("k", now=1) is None
    assert lim.hit("k", now=2) == pytest.approx(8)
    assert lim.hit("k", now=10.5) is None  # the hit at t=0 has aged out
    assert lim.hit("other", now=2) is None  # keys are independent


def test_ipv6_addresses_in_one_64_share_a_rate_limit_key():
    # One connection owns a whole /64. Keying on the full address let a caller
    # rotate addresses and never meet a per-IP limit.
    assert ip_key("2001:db8:1:2::1") == ip_key("2001:db8:1:2:ffff:ffff:ffff:fffe")
    assert ip_key("2001:db8:1:2::1") != ip_key("2001:db8:1:3::1")
    assert ip_key("::ffff:203.0.113.9") == ip_key("203.0.113.9")
    assert ip_key("203.0.113.9") != ip_key("203.0.113.10")
    assert ip_key("unknown") == "unknown"

    lim = SlidingWindowLimiter(limit=1, window_s=60)
    assert lim.hit(ip_key("2001:db8:1:2::1"), now=0) is None
    assert lim.hit(ip_key("2001:db8:1:2::2"), now=1) is not None


def _forwarded_allow_ips() -> str:
    from pathlib import Path

    dockerfile = Path(__file__).resolve().parents[1] / "Dockerfile"
    line = next(l for l in dockerfile.read_text().splitlines() if l.startswith("ENV FORWARDED_ALLOW_IPS="))
    return line.split("=", 1)[1]


def test_forwarded_header_from_the_caller_is_not_trusted():
    # With FORWARDED_ALLOW_IPS=* uvicorn took the first address in
    # X-Forwarded-For, which is whatever the caller sent when the proxy appends.
    from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

    async def seen(forwarded_for: str) -> str:
        out = {}

        async def inner(scope, receive, send):
            out["host"] = scope["client"][0]

        scope = {
            "type": "http",
            "scheme": "http",
            "client": ("172.18.0.5", 4321),  # the proxy on the docker network
            "headers": [(b"x-forwarded-for", forwarded_for.encode())],
        }
        await ProxyHeadersMiddleware(inner, trusted_hosts=_forwarded_allow_ips())(scope, None, None)
        return out["host"]

    assert asyncio.run(seen("203.0.113.9")) == "203.0.113.9"
    assert asyncio.run(seen("198.51.100.77, 203.0.113.9")) == "203.0.113.9"


# --- accounts ---------------------------------------------------------------------


def test_login_rate_limit_per_ip(client):
    auth_routes.login_ip_limiter().limit = 2
    creds = {"email": "nobody@example.com", "password": "wrongpassword"}
    assert client.post("/v1/auth/login", json=creds).status_code == 401
    assert client.post("/v1/auth/login", json=creds).status_code == 401
    r = client.post("/v1/auth/login", json=creds)
    assert r.status_code == 429
    assert "retry-after" in r.headers


def test_login_rate_limit_per_email(client):
    auth_routes.login_email_limiter().limit = 1
    creds = {"email": "target@example.com", "password": "wrongpassword"}
    assert client.post("/v1/auth/login", json=creds).status_code == 401
    assert client.post("/v1/auth/login", json={**creds, "email": "TARGET@example.com"}).status_code == 429


def test_register_rate_limit_per_ip(client):
    auth_routes.register_ip_limiter().limit = 1
    assert client.post("/v1/auth/register", json={"email": "r1@example.com", "password": "password123"}).status_code == 200
    r = client.post("/v1/auth/register", json={"email": "r2@example.com", "password": "password123"})
    assert r.status_code == 429


# --- startup, CORS, headers, body cap --------------------------------------------


def test_production_refuses_dev_or_short_secret():
    with pytest.raises(RuntimeError):
        check_production(Settings(env="production"))
    with pytest.raises(RuntimeError):
        check_production(Settings(env="production", session_secret="short"))
    check_production(Settings(env="production", session_secret="x" * 64))
    check_production(Settings(env="development"))  # dev defaults are fine locally


def test_misspelled_env_is_treated_as_production():
    # "Production" or "prod" used to skip the checks and accept the dev secret.
    for env in ("Production", "prod", "staging", ""):
        assert Settings(env=env).is_production
        with pytest.raises(RuntimeError):
            check_production(Settings(env=env))
    for env in ("development", "dev", "test"):
        assert not Settings(env=env).is_production


def test_cors_allows_only_listed_origins(client):
    ok = client.get("/health", headers={"Origin": "http://localhost:5173"})
    assert ok.headers.get("access-control-allow-origin") == "http://localhost:5173"
    bad = client.get("/health", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in bad.headers


def test_security_headers_on_every_response(client):
    r = client.get("/health")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY"
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]


def test_oversized_body_is_413(client):
    too_big = b"x" * (get_settings().max_body_bytes + 1)
    r = client.put("/v1/progress", content=too_big, headers={"content-type": "application/json"})
    assert r.status_code == 413
