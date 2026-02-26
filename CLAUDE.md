# Skalalab-vault

Scientific paper RAG system for the Skalalab research group. Ingests PDFs (via upload or DOI), indexes them with hybrid vector + lexical search, and answers questions with inline citations verified against source evidence.

## Quick start

```bash
uv sync                              # install dependencies
cp .env.example .env                 # fill in API keys
uv run uvicorn backend.main:app --reload --port 8001
```

Frontend (optional):
```bash
cd frontend && npm install && npm run dev
```

## Running tests

```bash
uv run pytest tests/ -v
```

Tests use mocks for external services (Anthropic API, ChromaDB, Crossref). No API keys needed.

## Project structure

```
backend/
  main.py              # FastAPI app, CORS, Telegram bot lifespan
  config.py            # Settings from .env (pydantic-settings)
  models.py            # Dataclasses: Paper, ChunkMetadata, SearchResult, etc.
  ingestion/
    catalog.py         # PaperCatalog: unified paper catalog (data/core_papers.json)
    parser.py          # Docling PDF parsing (hierarchy, tables, figures)
    chunker.py         # Sentence-aware chunking (1000 chars, 200 overlap)
    embedder.py        # SentenceTransformer wrapper (BAAI/bge-m3)
    bm25_index.py      # BM25 lexical index with JSON persistence
    reranker.py        # Cross-encoder reranker (BAAI/bge-reranker-v2-m3)
    store.py           # ChromaDB + hybrid RRF retrieval
    metadata.py        # DOI regex extraction + Crossref API resolution
    ingestion_log.py   # IngestionLog: per-DOI ingestion state tracking
    pdf_fetcher.py     # Multi-source PDF fetcher (Unpaywall, S2, PMC)
    dependencies.py    # Singleton DI for embedder, store, BM25, reranker, catalog, project manager
    router.py          # POST /papers (upload), POST /papers/doi (fetch+ingest)
  retrieval/
    search.py          # Stage 1-2: hybrid search + reranking
    generator.py       # Stage 3: answer generation with citations
    feedback.py        # Stage 4: self-feedback re-query loop
    verifier.py        # Stage 5: citation verification (OpenScholar approach)
    rcs.py             # Deprecated: LLM relevance scoring (no longer in pipeline)
    router.py          # POST /query (orchestrates all 5 stages)
  management/
    projects.py        # ProjectManager: per-project directories (data/projects/{name}/)
    router.py          # CRUD for /projects and /papers (reads catalog + ingestion log)
  telegram/
    bot.py             # Bot: query, /add, /scope, /create, /list
frontend/              # React 19 + Vite + TypeScript + React Router 7
scripts/
  bulk_ingest.py       # 4-phase pipeline: discover, backbone, download, ingest
  discover_core.py     # PubMed search for Skala MC first/last author papers
  discover_backbone.py # Crossref reference mining for frequently cited papers
  migrate_metadata.py  # One-time migration: legacy JSONs -> layered catalog
data/                  # Runtime data (all JSON-backed, no database)
  core_papers.json     # Core papers (discovered + manually added with core=true)
  ingestion_log.json   # Per-DOI ingestion outcomes (success/failed/partial)
  bm25_index.json      # BM25 lexical search index
  chroma/              # ChromaDB vector store
  raw/                 # PDF cache (all papers, named {doi}.pdf; deleted on paper removal)
    backbone/          # Downloaded PDFs (backbone papers)
  projects/
    {name}/
      config.json      # Project metadata (name, description, created_date)
      papers.json      # Project-specific paper entries (full metadata, not just DOIs)
```

## Architecture

### Retrieval pipeline (5 stages, OpenScholar-inspired)

```
Stage 1 — Hybrid Search                          [LOCAL, deterministic]
  Query
    ├─→ BAAI/bge-m3 (SentenceTransformer, local)
    │     embeds query → cosine search in ChromaDB → ranked list A
    └─→ BM25 index (local, pure Python)
          tokenize query → lexical search → ranked list B
  Reciprocal Rank Fusion merges A + B → top_k * 3 candidates
                              │
                              ▼
Stage 2 — Reranking                               [LOCAL, deterministic]
  BAAI/bge-reranker-v2-m3 (CrossEncoder, local)
    scores each (query, chunk) pair → re-sort
    reranker float score stored in SearchResult.score
    → cap at max_per_paper per paper → top_k candidates (default 15)
                              │
                              ▼
Stage 3 — Answer Generation                       [REMOTE API, non-deterministic]
  Claude (LLM_MODEL) via Anthropic API — single call
    receives raw chunk text + metadata (paper_authors, section_path, paper_title)
    synthesizes answer with inline [Author et al., Year] citations
                              │
                              ▼
Stage 4 — Self-Feedback Loop                      [REMOTE API, non-deterministic]
  Claude (LLM_MODEL) via Anthropic API — up to max_feedback_rounds iterations
    asks LLM to identify gaps in the answer (responds NO_GAPS if complete)
    for each gap: re-retrieves chunks (feedback_top_k per query), deduplicates
    regenerates answer with expanded evidence
    default: 1 round (set MAX_FEEDBACK_ROUNDS=0 to disable)
                              │
                              ▼
Stage 5 — Citation Verification                   [REMOTE API, non-deterministic]
  Claude (LLM_MODEL) via Anthropic API — single call
    cross-checks each citation against raw chunk evidence
    removes unsupported citations from the answer
```

A typical query with 1 feedback round makes 4 API calls (1 generation + 1 feedback + 1 regeneration + 1 verification). With feedback disabled (0 rounds): 2 calls. Old RCS pipeline made N + 2 calls for N chunks.

### Paper metadata tracking (3 layers)

```
Layer 1 — Core Paper Catalog (data/core_papers.json)
  "What core papers does the lab track?"
  Written by: discovery scripts (bulk_ingest.py), manual upload with core=true
  Read by: GET /papers endpoint, bulk_ingest.py
  Deleted from: DELETE /papers/{id} endpoint

Layer 2 — Ingestion Log (data/ingestion_log.json)
  "Was this paper successfully ingested?"
  Written by: _ingest_pdf() on every ingestion attempt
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
Upload page auto-selects Core Library when scope is "all" (no ambiguous destination).
Duplicate detection: if DOI already exists in ingestion log, upload is rejected and the uploaded PDF is cleaned up from `data/raw/`.
Uploaded PDFs are renamed to `{doi}.pdf` (slashes replaced with underscores).

Delete rules (scope-aware):
- Core Library view: delete button on core papers (full delete: ChromaDB + BM25 + ingestion log + core_papers.json + all project refs + PDF from data/raw/).
- Project view: delete button only on project-level papers (not on core papers shown in that view).
- All Papers view: no delete buttons (papers must be deleted from their owning scope).

Library grouping: "All Papers" view groups papers into sections (Core Library, then each project) with headers and counts. Project view shows project papers first, then Core Library.

### Ingestion pipeline

PDF/DOI -> Docling parse -> sentence-aware chunking -> BGE-m3 embedding -> ChromaDB + BM25 index

After ingestion: record in ingestion_log.json (DOI keys always lowercased). Paper metadata routed to core_papers.json (if core=true) or project papers.json (if project specified).

Metadata (authors, year, journal) resolved via Crossref API from DOI. Crossref titles are whitespace-normalized (handles inline HTML tags like `<i>`). Each chunk stores `paper_authors` (citation key form like "Smith et al., 2023"), `section_path`, `paper_doi`, and other metadata in ChromaDB.

### Frontend

React 19 + Vite + TypeScript. Development: `npm run dev` on port 5173 (proxies API to 8001). Production: `npm run build` creates `frontend/dist/`, served by FastAPI at port 8001.

Upload page shows progress timer, colored status banners (success/error/warning/duplicate), and surfaces backend warnings. Inputs disabled during processing.

### Telegram bot

Runs inside FastAPI lifespan (initialized with retry logic: 5 attempts, 3s intervals). Messages >4096 chars are split automatically.

| Command | Action |
|---------|--------|
| *(any text)* | Query the vault (scoped to current project if set) |
| `/p` | Show current project scope |
| `/p <name>` | Set project scope for queries and `/add` |
| `/p all` | Clear scope (query all papers) |
| `/add <doi> [core\|project]` | Add paper by DOI (uses multi-source PDF fetcher, respects `/p` scope) |
| `/create <name> [desc]` | Create a project |
| `/list` | List all projects |
| `/help` | Show available commands |

## Configuration

All settings via `.env` (loaded by pydantic-settings). Key variables:

| Variable | Purpose |
|----------|---------|
| `ANTHROPIC_API_KEY` | Direct Anthropic API key |
| `ANTHROPIC_AUTH_TOKEN` | Bearer token (proxy auth, takes precedence if `base_url` set) |
| `ANTHROPIC_BASE_URL` | Custom API endpoint (proxy) |
| `TELEGRAM_BOT_TOKEN` | Telegram bot token |
| `TELEGRAM_ALLOWED_USER_IDS` | JSON list of allowed Telegram user IDs |
| `LLM_MODEL` | Model name (default: `claude-sonnet-4-6`) |
| `EMBEDDING_MODEL` | Embedding model (default: `BAAI/bge-m3`) |
| `RERANKER_MODEL` | Reranker model (default: `BAAI/bge-reranker-v2-m3`) |
| `CROSSREF_EMAIL` | Email for Crossref API polite pool |
| `MAX_FEEDBACK_ROUNDS` | Self-feedback loop iterations (default: `1`, `0` to disable) |
| `FEEDBACK_TOP_K` | Chunks retrieved per gap query in feedback (default: `5`) |

`get_anthropic_client()` in `config.py` handles both direct API key and proxy auth token. If `base_url` is set, it uses `auth_token`; otherwise falls back to `api_key`.

## Conventions

- Python 3.12+, managed with `uv`
- `from __future__ import annotations` in all backend modules
- Dataclasses (not Pydantic models) for domain objects in `models.py`
- Pydantic `BaseSettings` only for configuration
- FastAPI routers in each subpackage's `router.py`
- Singleton services via `dependencies.py` (lazy init: embedder, store, BM25, reranker, ingestion log, catalog, project manager)
- `AuthenticationError` is always re-raised (never silently caught)
- LLM errors in the Telegram bot are surfaced to the user, not swallowed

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

**Migrate legacy metadata** (one-time, after upgrading from pre-catalog version):
```bash
uv run python scripts/migrate_metadata.py
```

**Run on a different port** (default 8000 conflicts with second-brain):
```bash
uv run uvicorn backend.main:app --reload --port 8001
```
