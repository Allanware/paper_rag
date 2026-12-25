# Skalalab-vault

## Tooling (IMPORTANT — read before running any commands)

- **Always use `uv`, never `python3` or `pip`.**

Scientific paper RAG system for the Skalalab research group. Ingests PDFs (via upload or DOI), indexes them with hybrid vector + lexical search, and answers questions with inline citations verified against source evidence.

## Quick start

```bash
uv sync                              # install dependencies
cp .env.example .env                 # fill in API keys
uv run uvicorn backend.main:app --reload --port 8001       # dev (hot-reload, single worker)
uv run uvicorn backend.main:app --host 0.0.0.0 --port 8001 --workers 2  # production (2 workers, LAN-accessible; the GPU is shared with the local LLM)
```

Frontend (dev):
```bash
cd frontend && npm install && npm run dev
```

Frontend (production build, served by backend at port 8001):
```bash
cd frontend && npm run build
```

Production deployment on `skala-lab-vault.org`:
```bash
cp .env.example .env
# set JWT_SECRET, ADMIN_PASSWORD, API keys, and keep:
# ALLOWED_ORIGINS=https://skala-lab-vault.org,https://www.skala-lab-vault.org

cd frontend && npm run build
uv run uvicorn backend.main:app --host 127.0.0.1 --port 8001 --workers 2
```

Reverse proxy:
- Use a root-domain reverse proxy in front of Uvicorn.
- A ready-to-adapt Caddy config is in [deploy/Caddyfile.example](/home/useradmin/Documents/skalalab-vault/deploy/Caddyfile.example).
- The app is rooted at `/`, so visiting `https://skala-lab-vault.org/` loads the main query page.
- `www.skala-lab-vault.org` should redirect to the apex domain.

Local LLM:
- Queries use a local Strata server (Inkling-2-Mini SQ-15) on `127.0.0.1:8080`: `deploy/strata-vault.service` runs `deploy/strata-sq15.json`, and `.env` points `ANTHROPIC_BASE_URL` at it.
- VRAM budget on the 24 GB card: Strata ~15 GiB (expert cap `--vram-experts-gb 9.0`), ~3 GiB per vault worker (fp16 embedder + reranker). More workers or a higher cap risks CUDA OOM. Since 2026-12-24 the K/V cache lives on the card (`--kv-offload auto`: writing is 3 to 6 times faster at long contexts) and the prompt-reading buffer is halved to pay for it (`--chunk 1024`: reading is 10-20% slower). Whole-card use, desktop included: 14,774 MiB after a start and up to 16,286 MiB with a full 65K context and the picture reader loaded, 142 MiB more than the old worst case. Measured with a dummy program holding 6,932 MiB first, then a full context and a new picture: 831 MiB free. Not tested with the real vault workers loaded. Pictures are read on the GPU (`env` in the profile), which lifts Strata's 0.8-megapixel picture limit: a 4032x3024 photo took 59 s and 2,826 MiB more, and would not fit next to both loaded workers. The vault sends no pictures; other clients of this server (Hermes) can.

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
- `frontend/CLAUDE.md` — React UI (query, upload, library pages)
- `scripts/CLAUDE.md` — Bulk ingestion and migration scripts

## Configuration

All settings via `.env` (loaded by pydantic-settings). See `backend/CLAUDE.md` for the full variable list.

Auth settings: `JWT_SECRET` (required), `ADMIN_USERNAME`, `ADMIN_PASSWORD` in `.env`.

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
