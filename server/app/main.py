"""FastAPI application entrypoint: content, transcription, accounts, progress.

Startup refuses an unsafe production config (see config.check_production).
Every response carries basic security headers, and request bodies are capped
before any route reads them.
"""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from . import __version__
from .config import check_production, get_settings
from .db import init_models
from .routers import auth, content, progress, transcribe

settings = get_settings()
check_production(settings)
IS_PRODUCTION = settings.env == "production"


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_models()  # create tables if missing; idempotent
    yield


app = FastAPI(
    title="mandarin-api",
    version=__version__,
    lifespan=lifespan,
    # No interactive docs or schema in production: smaller surface.
    docs_url=None if IS_PRODUCTION else "/docs",
    redoc_url=None if IS_PRODUCTION else "/redoc",
    openapi_url=None if IS_PRODUCTION else "/openapi.json",
)

# The app authenticates with a bearer header, never cookies, so credentials
# mode stays off and only the methods and headers the client uses are allowed.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_origin_regex=settings.cors_origin_regex or None,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT"],
    allow_headers=["Authorization", "Content-Type"],
    max_age=600,
)

SECURITY_HEADERS = [
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"no-referrer"),
    (b"x-frame-options", b"DENY"),
    (b"cross-origin-resource-policy", b"cross-origin"),
]
# JSON only: nothing here should ever render as a page or load a resource.
API_CSP = (b"content-security-policy", b"default-src 'none'; frame-ancestors 'none'")


class SecurityMiddleware:
    """Pure ASGI: adds security headers and caps the request body size.

    The cap counts bytes as they arrive, so a chunked upload without a
    Content-Length is cut off too, not only one that declares a big size."""

    def __init__(self, app, max_body: int):
        self.app = app
        self.max_body = max_body

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        path = scope.get("path", "")
        add_csp = not path.startswith(("/docs", "/redoc"))

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                headers.extend(SECURITY_HEADERS)
                if add_csp:
                    headers.append(API_CSP)
                message = {**message, "headers": headers}
            await send(message)

        declared = dict(scope.get("headers", [])).get(b"content-length")
        if declared is not None and declared.isdigit() and int(declared) > self.max_body:
            return await _too_large(send_with_headers)

        received = 0
        started = False

        async def counting_receive():
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_body:
                    raise _BodyTooLarge()
            return message

        async def tracking_send(message):
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send_with_headers(message)

        try:
            await self.app(scope, counting_receive, tracking_send)
        except _BodyTooLarge:
            if not started:
                await _too_large(send_with_headers)


class _BodyTooLarge(Exception):
    pass


async def _too_large(send):
    body = b'{"detail":"request body too large"}'
    await send(
        {
            "type": "http.response.start",
            "status": 413,
            "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())],
        }
    )
    await send({"type": "http.response.body", "body": body})


app.add_middleware(SecurityMiddleware, max_body=settings.max_body_bytes)

app.include_router(content.router)
app.include_router(transcribe.router)
app.include_router(auth.router)
app.include_router(progress.router)


@app.get("/health")
async def health() -> dict[str, str]:
    """Liveness probe: `{status, service, version}`."""
    return {"status": "ok", "service": "mandarin-api", "version": __version__}
