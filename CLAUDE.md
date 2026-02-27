# Skalalab-vault

## Tooling (IMPORTANT — read before running any commands)

- **Always use `uv`, never `python3` or `pip`.** The `uv` binary is at `/Users/allanware/.local/bin/uv`. If `uv` is not on PATH, use the full path.
- **Deploy command:** `uv run uvicorn backend.main:app --host 0.0.0.0 --port 8001 --workers 4` (always 4 workers, always 0.0.0.0 for Tailscale access).

Scientific paper RAG system for the Skalalab research group. Ingests PDFs (via upload or DOI), indexes them with hybrid vector + lexical search, and answers questions with inline citations verified against source evidence.

## Quick start

```bash
uv sync                              # install dependencies
cp .env.example .env                 # fill in API keys
uv run uvicorn backend.main:app --reload --port 8001       # dev (hot-reload, single worker)
uv run uvicorn backend.main:app --host 0.0.0.0 --port 8001 --workers 4  # production (4 workers, LAN-accessible)
```

Frontend (dev):
```bash
cd frontend && npm install && npm run dev
```

Frontend (production build, served by backend at port 8001):
```bash
cd frontend && npm run build
```

## Running tests

```bash
uv run pytest tests/ -v
```

Tests use mocks for external services (Anthropic API, ChromaDB, Crossref). No API keys needed.

## Project layout

See sub-directory CLAUDE.md files for details on each area:

- `backend/CLAUDE.md` — Backend-wide conventions, config, data model
  - `backend/ingestion/CLAUDE.md` — PDF parsing, chunking, embedding, storage
  - `backend/retrieval/CLAUDE.md` — 5-stage retrieval pipeline
  - `backend/management/CLAUDE.md` — Project/paper CRUD, metadata layers
  - `backend/telegram/CLAUDE.md` — Telegram bot commands and behavior
- `frontend/CLAUDE.md` — React UI (query, upload, library pages)
- `scripts/CLAUDE.md` — Bulk ingestion and migration scripts

## Configuration

All settings via `.env` (loaded by pydantic-settings). See `backend/CLAUDE.md` for the full variable list.

## Common tasks

**Add a paper by DOI (to a project):**
```bash
curl -X POST http://localhost:8001/papers/doi -H 'Content-Type: application/json' -d '{"doi": "10.1234/example", "project": "my-project"}'
```

**Add a paper by DOI (to core library):**
```bash
curl -X POST http://localhost:8001/papers/doi -H 'Content-Type: application/json' -d '{"doi": "10.1234/example", "core": true}'
```

**Query the system:**
```bash
curl -X POST http://localhost:8001/query -H 'Content-Type: application/json' -d '{"question": "How do people fit FLIM decays?"}'
```

**Bulk ingestion (discover + download + ingest):**
```bash
uv run python scripts/bulk_ingest.py                    # full pipeline
uv run python scripts/bulk_ingest.py --skip-discover --skip-backbone --skip-download  # ingest only
```

**Run server** (default 8000 conflicts with second-brain, use 8001):
```bash
uv run uvicorn backend.main:app --reload --port 8001       # dev (hot-reload, single worker)
uv run uvicorn backend.main:app --host 0.0.0.0 --port 8001 --workers 4  # production (4 workers, LAN-accessible)
```
