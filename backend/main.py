from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

# Cap MPS (Apple GPU) memory to 25% of system RAM to avoid swapping
os.environ.setdefault("PYTORCH_MPS_HIGH_WATERMARK_RATIO", "0.25")

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

import backend.config
from backend.auth.router import router as auth_router
from backend.ingestion.router import router as ingest_router
from backend.retrieval.router import router as retrieval_router
from backend.management.router import router as management_router

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Seed admin user on startup
    from backend.ingestion.dependencies import get_auth_db
    if backend.config.settings.admin_password:
        db = get_auth_db()
        db.seed_admin(backend.config.settings.admin_username, backend.config.settings.admin_password)
    yield


app = FastAPI(title="Skalalab Vault", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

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

    # Catch-all: serve index.html for any non-API route (client-side routing)
    @app.get("/{path:path}")
    async def serve_spa(path: str):
        file_path = _frontend_dist / path
        if file_path.is_file():
            return FileResponse(file_path)
        return FileResponse(_frontend_dist / "index.html")
