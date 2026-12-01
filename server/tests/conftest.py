"""Point every test at a throwaway SQLite DB before the app imports settings.

Using a temp file (not :memory:) so the async engine's separate connections share
one database.
"""

from __future__ import annotations

import os
import tempfile

_db_fd, _db_path = tempfile.mkstemp(suffix=".sqlite")
os.close(_db_fd)
os.environ.setdefault("MANDARIN_DATABASE_URL", f"sqlite+aiosqlite:///{_db_path}")
os.environ.setdefault("MANDARIN_SESSION_SECRET", "test-secret")

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _fresh_limits():
    """Every test starts with empty rate-limit counters and free gates, so
    tests don't spend each other's budget (all TestClient calls share one IP)."""
    from app.routers import auth as auth_routes
    from app.routers import progress as progress_routes
    from app.routers import transcribe as transcribe_routes

    factories = [
        auth_routes.login_ip_limiter,
        auth_routes.login_email_limiter,
        auth_routes.register_ip_limiter,
        auth_routes.hash_gate,
        transcribe_routes.guest_limiter,
        transcribe_routes.user_limiter,
        transcribe_routes.whisper_gate,
        progress_routes.save_limiter,
    ]
    for factory in factories:
        factory.cache_clear()
    yield
    for factory in factories:
        factory.cache_clear()
