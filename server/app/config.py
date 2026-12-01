"""Runtime configuration, from environment variables.

Every setting has a dev-friendly default so `uvicorn app.main:app` runs with no
env. On the box, `DATABASE_URL`, `SESSION_SECRET`, and `CORS_ORIGINS` are set for
real; the defaults here are never used in production.
"""

from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="MANDARIN_", env_file=".env")

    # Reuse the box's existing Postgres, separate `mandarin` database.
    database_url: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/mandarin"

    # Signs session tokens (itsdangerous). MUST be overridden on the box.
    session_secret: str = "dev-only-not-secret"  # == DEV_SESSION_SECRET

    # Comma-separated allowed browser origins for CORS.
    cors_origins: str = "http://localhost:5173"

    # Optional regex for additional allowed origins (e.g. Vercel preview URLs).
    cors_origin_regex: str = ""

    # faster-whisper model; `base` is the tuned default, `tiny` degrades if RAM
    # is tight on the 2 GB box. Loaded lazily on first transcription.
    whisper_model: str = "base"
    whisper_compute_type: str = "int8"  # CPU-friendly, small footprint

    # Anything other than a development name is production: it turns on the
    # startup checks below and hides the API docs. A typo fails safe.
    env: str = "development"

    # --- Abuse limits (see app/limits.py) --------------------------------------
    # /v1/transcribe. Whisper borrows ~400 MB per run on a 2 GB box, so only
    # `transcribe_slots` run at once; a few more may wait briefly; the rest get 429.
    transcribe_allow_guests: bool = True
    transcribe_guest_limit: int = 30  # per IP per window
    transcribe_user_limit: int = 120  # per signed-in account per window
    transcribe_window_s: int = 600
    transcribe_slots: int = 1
    transcribe_max_waiting: int = 4
    transcribe_wait_s: float = 15.0
    max_clip_bytes: int = 1024 * 1024  # real clips are ~30 KB
    max_clip_seconds: float = 15.0

    # Accounts. Each argon2 hash takes 64 MiB, so hashing is gated too.
    login_ip_limit: int = 10  # per IP per login window
    login_email_limit: int = 10  # per email per login window
    login_window_s: int = 300
    register_ip_limit: int = 5  # per IP per hour
    register_window_s: int = 3600
    hash_slots: int = 2

    # Whole-request body cap (progress snapshots are well under 1 MB).
    max_body_bytes: int = 4 * 1024 * 1024

    # Progress. The full deck with every card reviewed is about 400 KB of JSON,
    # and the history lists grow with use. The cap is on the merged snapshot,
    # because the merge is a union and would otherwise let one account grow its
    # row on every save. It matches the body cap, so a snapshot the client could
    # already send in one request is never refused.
    max_snapshot_bytes: int = 4 * 1024 * 1024
    progress_save_limit: int = 300  # per account per window (the app saves at most every 4 s)
    progress_save_window_s: int = 600

    @property
    def is_production(self) -> bool:
        return self.env.strip().lower() not in DEV_ENVS

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


DEV_SESSION_SECRET = "dev-only-not-secret"
DEV_ENVS = {"development", "dev", "test"}


def check_production(settings: Settings) -> None:
    """Refuse to start in production with an unsafe config."""
    if not settings.is_production:
        return
    secret = settings.session_secret
    if secret == DEV_SESSION_SECRET or len(secret) < 32:
        raise RuntimeError(
            "MANDARIN_SESSION_SECRET must be set to a random value of 32+ characters in production"
        )
    if "*" in settings.cors_origin_list:
        raise RuntimeError("MANDARIN_CORS_ORIGINS must list exact origins in production, not *")


@lru_cache
def get_settings() -> Settings:
    return Settings()
