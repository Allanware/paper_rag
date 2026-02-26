import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

import backend.config
from backend.ingestion.router import router as ingest_router
from backend.retrieval.router import router as retrieval_router
from backend.management.router import router as management_router

logger = logging.getLogger(__name__)

_bot_app = None

_BOT_INIT_RETRIES = 5
_BOT_INIT_DELAY = 3  # seconds between retries


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _bot_app
    if backend.config.settings.telegram_bot_token:
        from backend.telegram.bot import create_bot
        _bot_app = create_bot()
        for attempt in range(1, _BOT_INIT_RETRIES + 1):
            try:
                await _bot_app.initialize()
                break
            except Exception as e:
                if attempt < _BOT_INIT_RETRIES:
                    logger.warning(
                        "Bot init attempt %d/%d failed: %s — retrying in %ds",
                        attempt, _BOT_INIT_RETRIES, e, _BOT_INIT_DELAY,
                    )
                    await asyncio.sleep(_BOT_INIT_DELAY)
                else:
                    raise
        await _bot_app.start()
        await _bot_app.updater.start_polling()
    yield
    if _bot_app:
        await _bot_app.updater.stop()
        await _bot_app.stop()
        await _bot_app.shutdown()


app = FastAPI(title="Skalalab Vault", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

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
