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
    parser.py          # Docling PDF parsing (hierarchy, tables, figures)
    chunker.py         # Sentence-aware chunking (1000 chars, 200 overlap)
    embedder.py        # SentenceTransformer wrapper (BAAI/bge-m3)
    bm25_index.py      # BM25 lexical index with JSON persistence
    reranker.py        # Cross-encoder reranker (BAAI/bge-reranker-v2-m3)
    store.py           # ChromaDB + hybrid RRF retrieval
    metadata.py        # DOI regex extraction + Crossref API resolution
    dependencies.py    # Singleton DI for embedder, store, BM25, reranker
    router.py          # POST /papers (upload), POST /papers/doi (fetch+ingest)
  retrieval/
    search.py          # Stage 1-2: hybrid search + reranking
    generator.py       # Stage 3: answer generation with citations
    feedback.py        # Stage 4: self-feedback re-query loop
    verifier.py        # Stage 5: citation verification (OpenScholar approach)
    rcs.py             # Deprecated: LLM relevance scoring (no longer in pipeline)
    router.py          # POST /query (orchestrates all 5 stages)
  management/
    projects.py        # ProjectManager (JSON-backed)
    router.py          # CRUD for /projects and /papers
  telegram/
    bot.py             # Bot: query, /add, /scope, /create, /list
frontend/              # React 19 + Vite + TypeScript + React Router 7
scripts/
  populate_skala.py    # Bulk paper ingestion from skala_papers.json
  reingest_all.py      # Re-ingest all papers
  reingest_failed.py   # Retry failed ingestions
data/                  # Runtime: chroma/, raw/, raw/backbone/, bm25_index.json, projects.json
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

### Ingestion pipeline

PDF/DOI -> Docling parse -> sentence-aware chunking -> BGE-m3 embedding -> ChromaDB + BM25 index

Metadata (authors, year, journal) resolved via Crossref API from DOI. Each chunk stores `paper_authors` (citation key form like "Smith et al., 2023"), `section_path`, `paper_doi`, and other metadata in ChromaDB.

### Telegram bot

Runs inside FastAPI lifespan (initialized with retry logic: 5 attempts, 3s intervals). Supports per-user project scoping. Messages >4096 chars are split automatically.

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
- Singleton services via `dependencies.py` (lazy init)
- `AuthenticationError` is always re-raised (never silently caught)
- LLM errors in the Telegram bot are surfaced to the user, not swallowed

## Common tasks

**Add a paper by DOI:**
```bash
curl -X POST http://localhost:8001/papers/doi -H 'Content-Type: application/json' -d '{"doi": "10.1234/example"}'
```

**Query the system:**
```bash
curl -X POST http://localhost:8001/query -H 'Content-Type: application/json' -d '{"question": "How do people fit FLIM decays?"}'
```

**Run on a different port** (default 8000 conflicts with second-brain):
```bash
uv run uvicorn backend.main:app --reload --port 8001
```
