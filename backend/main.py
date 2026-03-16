from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from slowapi.errors import RateLimitExceeded
from starlette.responses import JSONResponse

import backend.config
from backend.auth.router import router as auth_router
from backend.ingestion.router import router as ingest_router
from backend.rate_limit import limiter
from backend.retrieval.router import router as retrieval_router
from backend.management.router import router as management_router

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Initialize metadata DB eagerly so the file, WAL mode, and tables are
    # ready before any concurrent request arrives.  Without this, multiple
    # workers first-touching the same new DB file would race on the
    # exclusive lock needed by PRAGMA journal_mode=WAL.
    from backend.ingestion.dependencies import get_auth_db, get_metadata_db
    get_metadata_db()

    # Seed admin user on startup
    if backend.config.settings.admin_password:
        db = get_auth_db()
        db.seed_admin(backend.config.settings.admin_username, backend.config.settings.admin_password)
    yield


app = FastAPI(title="Skalalab Vault", lifespan=lifespan)
app.state.limiter = limiter


def _rate_limit_handler(request: Request, exc: RateLimitExceeded) -> JSONResponse:
    return JSONResponse(
        status_code=429,
        content={"detail": "Too many requests. Please try again later."},
    )


app.add_exception_handler(RateLimitExceeded, _rate_limit_handler)

# -- CORS: lock down to configured origins --
_raw_origins = backend.config.settings.allowed_origins.strip()
_allowed_origins = [o.strip() for o in _raw_origins.split(",") if o.strip()] if _raw_origins else []

app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# -- Reject oversized request bodies before they are read --
MAX_CONTENT_LENGTH = 105 * 1024 * 1024  # 100 MB + overhead


@app.middleware("http")
async def reject_oversized_requests(request: Request, call_next) -> Response:
    content_length = request.headers.get("content-length")
    if content_length:
        try:
            length = int(content_length)
        except (ValueError, OverflowError):
            return JSONResponse(
                status_code=400,
                content={"detail": "Invalid Content-Length header."},
            )
        if length > MAX_CONTENT_LENGTH:
            return JSONResponse(
                status_code=413,
                content={"detail": "Request body too large."},
            )
    elif request.method in ("POST", "PUT", "PATCH"):
        # No Content-Length header (chunked transfer or missing).
        # Stream chunks to check the total size without buffering the
        # entire body into request._body.  If within the limit, replay
        # the already-read chunks via a patched receive callable so
        # downstream handlers can stream or read as usual.
        read_chunks: list[bytes] = []
        total = 0
        oversized = False
        while True:
            message = await request._receive()
            chunk = message.get("body", b"")
            read_chunks.append(chunk)
            total += len(chunk)
            if total > MAX_CONTENT_LENGTH:
                oversized = True
                break
            if not message.get("more_body", False):
                break
        if oversized:
            return JSONResponse(
                status_code=413,
                content={"detail": "Request body too large."},
            )
        # Replay already-read chunks for downstream handlers
        replay_queue = list(read_chunks)

        async def _patched_receive():
            if replay_queue:
                chunk = replay_queue.pop(0)
                return {
                    "type": "http.request",
                    "body": chunk,
                    "more_body": bool(replay_queue),
                }
            return {"type": "http.request", "body": b"", "more_body": False}

        request._receive = _patched_receive
    return await call_next(request)


# -- Security headers middleware --
@app.middleware("http")
async def security_headers(request: Request, call_next) -> Response:
    response: Response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    return response


app.include_router(auth_router)
app.include_router(ingest_router)
app.include_router(retrieval_router)
app.include_router(management_router)


@app.get("/health")
def health():
    return {"status": "ok"}


# Serve built frontend (must be after API routes so they take priority)
_frontend_dist = Path(__file__).resolve().parent.parent / "frontend" / "dist"
if _frontend_dist.is_dir():
    # Serve static assets (js, css, etc.)
    app.mount("/assets", StaticFiles(directory=_frontend_dist / "assets"), name="assets")

    # Client-side routes that collide with API paths (e.g. /projects).
    # Browser refreshes send Accept: text/html; API calls send application/json.
    _SPA_ROUTES = {"/projects", "/papers", "/library", "/upload", "/admin", "/login", "/register"}

    @app.middleware("http")
    async def spa_html_routing(request: Request, call_next) -> Response:
        if (
            request.method == "GET"
            and request.url.path in _SPA_ROUTES
            and "text/html" in request.headers.get("accept", "")
        ):
            return FileResponse(_frontend_dist / "index.html")
        return await call_next(request)

    # Catch-all: serve index.html for any non-API route (client-side routing)
    @app.get("/{path:path}")
    async def serve_spa(path: str):
        file_path = _frontend_dist / path
        if file_path.is_file():
            return FileResponse(file_path)
        return FileResponse(_frontend_dist / "index.html")
