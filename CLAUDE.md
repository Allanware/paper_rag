# Skalalab-vault

Scientific paper RAG system for the Skalalab research group.

## Quick start

```bash
uv sync
cp .env.example .env  # fill in API keys
uv run uvicorn backend.main:app --reload
```

## Architecture

- **Backend:** FastAPI + ChromaDB + BM25 hybrid search
- **PDF parsing:** Docling (hierarchy, tables, figures)
- **Retrieval:** 5-stage pipeline (hybrid → rerank → RCS → generate → verify)
- **Frontend:** React + Vite + TypeScript
- **Telegram:** Query + DOI add + project management

## Running tests

```bash
uv run pytest tests/ -v
```

## Key directories

- `backend/ingestion/` — PDF parsing, chunking, embedding, store
- `backend/retrieval/` — search, RCS, generation, citation verification
- `backend/telegram/` — Telegram bot handlers
- `frontend/` — React app
- `data/` — runtime data (ChromaDB, raw PDFs, BM25 index)
