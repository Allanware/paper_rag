import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

import backend.config
from backend.ingestion.router import router as ingest_router
from backend.retrieval.router import router as retrieval_router
from backend.management.router import router as management_router

logger = logging.getLogger(__name__)

_bot_app = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _bot_app
    if backend.config.settings.telegram_bot_token:
        from backend.telegram.bot import create_bot
        _bot_app = create_bot()
        await _bot_app.initialize()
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
    allow_origins=["http://localhost:5173"],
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
