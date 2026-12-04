# Backend

FastAPI application serving the RAG API and (in production) the frontend static build.

## Structure

```
main.py              # FastAPI app, CORS, serves frontend/dist/
config.py            # Settings from .env (pydantic-settings)
models.py            # Dataclasses: Paper, ChunkMetadata, SearchResult, scope/result types
paper_service.py     # PaperService: all paper lifecycle logic (ingest, route, delete, list)
ingestion/           # PDF parsing, chunking, embedding, storage (see ingestion/CLAUDE.md)
retrieval/           # 5-stage query pipeline (see retrieval/CLAUDE.md)
management/          # Project/paper CRUD (see management/CLAUDE.md)
figures/             # Figure library: Docling figure/caption extraction + GET /api/figures (core papers only, built by scripts/build_figure_library.py)
auth/                # Authentication & authorization (see above)
```

## Authentication

JWT + SQLite auth system in `auth/` subpackage:

- `auth/database.py` — SQLite user/membership store (`data/users.db`)
- `auth/tokens.py` — JWT create/decode (7-day expiry, HS256)
- `auth/dependencies.py` — FastAPI deps: `get_current_user`, `get_optional_user`, `require_admin`
- `auth/router.py` — `/auth/register`, `/auth/login`, `/auth/me`

Admin seeded on startup from `ADMIN_USERNAME` + `ADMIN_PASSWORD` env vars.
## Conventions

- Python 3.12+, managed with `uv`
- `from __future__ import annotations` in all modules
- Dataclasses (not Pydantic models) for domain objects in `models.py`
- Pydantic `BaseSettings` only for configuration (`config.py`)
- FastAPI routers in each subpackage's `router.py`
- Singleton services via `ingestion/dependencies.py` (lazy init: embedder, store, BM25, reranker, ingestion log, catalog, project manager)
- `PaperService` in `paper_service.py` owns all paper lifecycle logic; routers are thin HTTP adapters that call service methods
- Typed scope objects (`CoreScope`, `ProjectScope`) and result types (`IngestResult`, `DuplicateResult`, etc.) in `models.py` — no untyped dicts cross service boundaries
- `AuthenticationError` is always re-raised (never silently caught)

## Configuration

All settings via `.env` (loaded by pydantic-settings in `config.py`):

| Variable | Purpose |
|----------|---------|
| `ANTHROPIC_API_KEY` | Direct Anthropic API key |
| `ANTHROPIC_AUTH_TOKEN` | Bearer token (proxy auth, takes precedence if `base_url` set) |
| `ANTHROPIC_BASE_URL` | Custom API endpoint (proxy) |
| `GEMINI_API_KEY` | Gemini API key used as fallback when Anthropic fails |
| `GEMINI_BASE_URL` | Gemini API endpoint (default: `https://generativelanguage.googleapis.com/v1beta`) |
| `LLM_MODEL` | Model name for generation and feedback (default: `claude-sonnet-4-6`) |
| `GEMINI_MODEL` | Gemini fallback model for generation and feedback (default: `gemini-3-flash-preview`) |
| `VERIFIER_MODEL` | Model for citation verification (default: `claude-haiku-4-5-20251001`) |
| `GEMINI_VERIFIER_MODEL` | Gemini fallback model for citation verification (default: `gemini-3-flash-preview`) |
| `LLM_TEMPERATURE` | LLM temperature for generation/feedback/verification (default: `0.1`) |
| `LLM_MAX_OUTPUT_TOKENS` | Max output tokens for answer generation (default: `16384`) |
| `VERIFIER_MAX_OUTPUT_TOKENS` | Max output tokens for citation verification (default: `16384`) |
| `FEEDBACK_MAX_OUTPUT_TOKENS` | Max output tokens for self-feedback prompts (default: `1024`) |
| `GEMINI_GENERATION_THINKING_LEVEL` | Gemini thinking level for answer generation fallback calls (default: `high`) |
| `GEMINI_FEEDBACK_THINKING_LEVEL` | Gemini thinking level for self-feedback fallback calls (default: `low`) |
| `GEMINI_VERIFIER_THINKING_LEVEL` | Gemini thinking level for citation verifier fallback calls (default: `minimal`) |
| `EMBEDDING_MODEL` | Embedding model (default: `BAAI/bge-m3`) |
| `RERANKER_MODEL` | Reranker model (default: `BAAI/bge-reranker-v2-m3`) |
| `CROSSREF_EMAIL` | Email for Crossref API polite pool |
| `ENABLE_BROWSER_PDF_FALLBACK` | Enable Playwright-based DOI PDF fallback for challenge-protected hosts (default: `false`) |
| `BROWSER_PDF_FALLBACK_TIMEOUT_MS` | Timeout per Playwright navigation when browser fallback is enabled (default: `30000`) |
| `MAX_FEEDBACK_ROUNDS` | Self-feedback loop iterations (default: `1`, `0` to disable) |
| `FEEDBACK_TOP_K` | Chunks retrieved per gap query in feedback (default: `8`) |
| `PARSE_TIMEOUT` | PDF parsing timeout in seconds (default: `300`) |
| `DATA_DIR` | Root data directory (default: `./data`) |
| `JWT_SECRET` | JWT signing secret (required for auth) |
| `ADMIN_USERNAME` | Admin account username (default: `admin`) |
| `ADMIN_PASSWORD` | Admin account password (hashed on startup) |

Anthropic remains the primary provider. If `GEMINI_API_KEY` is also set, query-time LLM calls fall back to Gemini when Anthropic requests fail. `get_anthropic_client()` handles both direct API key and proxy auth token. `base_url` is always added if set. For credentials, `auth_token` takes precedence over `api_key` regardless of `base_url`.

## Data directory layout

```
data/
  core_papers.json     # Core papers (discovered + manually added with core=true)
  ingestion_log.json   # Per-DOI ingestion outcomes (success/failed/partial)
  bm25_index.json      # BM25 lexical search index
  users.db             # SQLite user & membership database
  chroma/              # ChromaDB vector store
  figures/             # Figure library: images/, chroma/, bm25_index.json (rebuildable from PDFs)
  raw/                 # PDF cache (all papers, named {doi}.pdf; deleted on paper removal)
    backbone/          # Downloaded PDFs (backbone papers)
  projects/
    {name}/
      config.json      # Project metadata (name, description, created_date)
      papers.json      # Project-specific paper entries (full metadata, not just DOIs)
```

## Paper metadata tracking (3 layers)

```
Layer 1 — Core Paper Catalog (data/core_papers.json)
  "What core papers does the lab track?"
  Written by: discovery scripts (bulk_ingest.py), manual upload with core=true
  Read by: GET /papers endpoint, bulk_ingest.py
  Deleted from: DELETE /papers/{id} endpoint

Layer 2 — Ingestion Log (data/ingestion_log.json)
  "Was this paper successfully ingested?"
  Written by: PaperService.ingest_pdf() on every ingestion attempt
  Read by: GET /papers (filters to only successfully ingested), duplicate detection

Layer 3 — Project Papers (data/projects/{name}/papers.json)
  "What extra papers belong to this project?"
  Core papers are visible to ALL projects (query scope inclusion)
  Only project-specific uploads are stored here (full metadata entries)
  Written by: manual upload without core=true (when project is selected)
```

`GET /papers` returns all ingested papers (core + all projects), each with a `group` field ("Core Library" or project name).
`GET /papers?scope=core` returns ingested core papers only.
`GET /papers?project=X` returns: (ingested core papers) UNION (ingested project-specific papers).

Upload routing: `core=true` → core_papers.json, `project=X` → project papers.json.
Duplicate detection: if DOI already exists in ingestion log, upload is rejected and the uploaded PDF is cleaned up from `data/raw/`.
Uploaded PDFs are renamed to `{doi}.pdf` (slashes replaced with underscores).
