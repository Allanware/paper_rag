# Skalalab-vault Design Document

A scientific paper RAG system for the Skalalab research group. PDF-only, English-only, with deep structure extraction, project-based organization, and SOTA-informed retrieval with inline citations.

## Design Decisions

| Decision | Choice | Rationale |
|----------|--------|-----------|
| PDF parsing | Docling | Best table/figure/hierarchy extraction out of the box |
| Vector store | ChromaDB + BM25 | Simple, proven in second-brain, sufficient for lab-scale |
| Chunking | Section-aware | Leverages Docling's structure output |
| Citations | Inline `[Author et al., Year]` | Matches academic conventions |
| Frontend | React + Vite + TypeScript | Same stack as second-brain |
| Projects | Single embedding space + metadata filtering | No duplication, cross-project queries for free |
| Retrieval | Hybrid + RCS + citation verification | Draws from PaperQA2, OpenScholar, Scholar QA |

## How It Differs from second-brain

| Aspect | second-brain | Skalalab-vault |
|--------|-------------|----------------|
| Data types | Text, PDF, DOCX, audio, images | PDF only |
| Telegram | Ingest + query | Query + DOI-based add + project management |
| Web UI | Upload, query, manage | Upload, query, manage (primary interface) |
| Parsing | `pypdf` (flat text) | Docling (hierarchy, tables, figures) |
| Chunking | Sentence-aware, structure-agnostic | Section-aware (follows paper structure) |
| Metadata | Minimal (source, type, chunk_index) | Rich (title, authors, year, DOI, journal, section, project) |
| Citations | `[source_name]` | `[Author et al., Year]` with reference list |
| Figures | Described via vision API | Stored as structured elements with captions |
| Organization | Flat | Projects (logical groupings of papers) |
| Retrieval | Hybrid + rerank + generate | Hybrid + rerank + contextual summarization + generate + citation verification |

## Project Structure

```
skalalab-vault/
├── backend/
│   ├── main.py                    # FastAPI app with lifespan (telegram bot)
│   ├── config.py                  # Pydantic Settings
│   ├── models.py                  # Shared data models (Paper, Chunk, Project)
│   ├── ingestion/
│   │   ├── parser.py              # Docling PDF → structured document
│   │   ├── metadata.py            # DOI resolution → paper metadata (Crossref)
│   │   ├── chunker.py             # Section-aware chunking
│   │   ├── embedder.py            # BGE-M3 embeddings
│   │   ├── bm25_index.py          # BM25 keyword index
│   │   ├── reranker.py            # BGE-reranker-v2-m3 cross-encoder
│   │   ├── store.py               # ChromaDB + BM25 hybrid store
│   │   ├── dependencies.py        # Lazy singletons
│   │   └── router.py              # POST /papers (upload PDF), POST /papers/doi
│   ├── retrieval/
│   │   ├── search.py              # Hybrid retrieval pipeline
│   │   ├── rcs.py                 # Reranking and Contextual Summarization
│   │   ├── generator.py           # LLM answer generation with inline citations
│   │   ├── verifier.py            # Post-hoc citation verification
│   │   └── router.py              # POST /query
│   ├── management/
│   │   └── router.py              # Projects CRUD, paper listing/deletion
│   └── telegram/
│       └── bot.py                 # Query + DOI add + project management
├── frontend/
│   └── src/
│       ├── App.tsx
│       ├── api.ts
│       ├── pages/
│       │   ├── QueryPage.tsx      # Ask questions, see cited answers
│       │   ├── UploadPage.tsx     # Upload PDFs or add by DOI
│       │   └── LibraryPage.tsx    # Browse projects and papers
│       └── components/
│           ├── CitationCard.tsx   # Expandable citation with source context
│           └── PaperList.tsx      # Paper table with metadata columns
├── tests/
├── pyproject.toml
├── .env.example
└── CLAUDE.md
```

## Data Models

### Paper

Represents a single uploaded/fetched PDF. Metadata extracted from Docling + Crossref.

```
Paper:
  id: str                  # UUID
  title: str
  authors: list[str]       # ["Smith, J.", "Doe, A."]
  year: int
  doi: str | None
  journal: str | None
  filename: str            # original PDF filename
  projects: list[str]      # project names this paper belongs to
  upload_date: str          # ISO datetime
  chunk_count: int
```

### Chunk

A section of a paper, stored as a ChromaDB document with rich metadata.

```
Chunk:
  id: str                  # "{paper_id}::chunk{index}"
  text: str
  paper_id: str
  paper_title: str
  paper_authors: str       # "Smith et al., 2023" (short citation form)
  paper_year: int
  section_path: str        # "Methods > Cell Culture" (hierarchical)
  chunk_type: str          # "text" | "table" | "figure_caption"
  chunk_index: int
  projects: list[str]      # inherited from paper (stored as JSON string in ChromaDB)
```

All fields stored as ChromaDB metadata for filtering.

### Project

Lightweight grouping. Stored as a JSON file on disk (`data/projects.json`).

```
Project:
  name: str                # unique slug, e.g. "flim-review"
  description: str
  created_date: str
  paper_count: int         # computed from store
```

## Ingestion Pipeline

### PDF Upload (Web UI)

```
PDF file upload
  → Docling parse → DoclingDocument
  → Extract paper metadata:
      - From Docling: title, authors (if present in header)
      - From Crossref (via DOI if found): title, authors, year, journal
  → Walk Docling's section tree:
      - Text sections: split into chunks at section boundaries
        Large sections (>1000 chars): sub-chunk with sentence-aware splitting + overlap
      - Tables: convert to markdown, store as chunk_type="table"
      - Figures: store caption as chunk_type="figure_caption"
      - Each chunk gets section_path from tree position
  → Embed all chunks (BGE-M3)
  → Store in ChromaDB + BM25 index
  → Save raw PDF to data/raw/
```

### DOI Add (Telegram / Web UI)

```
DOI URL
  → Resolve via Crossref API → metadata (title, authors, year, journal)
  → Fetch PDF:
      - Try Unpaywall API for open-access PDF URL
      - Or: Semantic Scholar API for PDF link
      - Fallback: user must upload manually
  → Same parsing pipeline as PDF upload
  → Assign to specified project
```

## Retrieval Pipeline

Five-stage pipeline drawing from PaperQA2 (RCS), OpenScholar (citation verification), and Scholar QA (evidence-first synthesis).

### Stage 1: Hybrid Retrieval

Same proven approach as second-brain.

```
Query
  → BM25 search (top 45)
  → BGE-M3 dense search (top 45)
  → Reciprocal Rank Fusion (k=60) → 30 candidates
```

Optional: filter by project via ChromaDB `where={"projects": {"$contains": project_name}}`.

### Stage 2: Cross-encoder Rerank

```
30 candidates → BGE-reranker-v2-m3 → top 10
```

Per-paper cap: max 3 chunks per paper (prevents single-paper dominance, from OpenScholar).

### Stage 3: Contextual Summarization (RCS)

Inspired by PaperQA2's Reranking and Contextual Summarization. This is the key quality differentiator over second-brain.

For each of the 10 reranked chunks, the LLM:
1. Scores relevance to the query (1-5)
2. Produces a query-focused summary of the chunk
3. Identifies the citation key (e.g. "Smith et al., 2023")

Chunks scoring <= 2 are discarded. Remaining contextual summaries (~5-8) are passed to generation.

```
LLM prompt per chunk:
  "Given the query: {query}
   And this passage from {paper_citation} (Section: {section_path}):
   {chunk_text}

   1. Rate relevance to the query (1=irrelevant, 5=directly answers):
   2. Summarize the key information relevant to the query:
   3. Citation key: "
```

### Stage 4: Answer Generation

The LLM synthesizes an answer from the contextual summaries (not raw chunks). This produces better synthesis because each summary is already focused on the query.

```
System prompt:
  "You are a scientific literature assistant. Synthesize an answer from the
   provided evidence summaries. Use inline citations in [Author et al., Year]
   format. Every factual claim must be cited. If the evidence is insufficient,
   say so. End with a References section listing all cited papers."

User prompt:
  "Question: {query}

   Evidence:
   [1] {citation_key_1} (Section: {section_path_1})
   {contextual_summary_1}

   [2] {citation_key_2} ...
   ...

   Answer the question with inline citations."
```

### Stage 5: Post-hoc Citation Verification

Inspired by OpenScholar. A lightweight check that each inline citation in the answer is grounded.

```
LLM prompt:
  "Review this answer for citation accuracy.
   For each [Author et al., Year] citation, verify it is supported by the
   corresponding evidence summary. Remove any unsupported citations.
   Return the corrected answer."
```

This step catches hallucinated citations and improves faithfulness.

### Pipeline Summary

```
Query
  │
  ├─ 1. Hybrid Retrieval: BM25 + Dense → RRF → 30 candidates
  │
  ├─ 2. Cross-encoder Rerank: 30 → 10 (max 3 per paper)
  │
  ├─ 3. Contextual Summarization: 10 → ~5-8 scored summaries (LLM)
  │
  ├─ 4. Answer Generation: summaries → cited answer (LLM)
  │
  └─ 5. Citation Verification: check groundedness (LLM)
```

LLM calls per query: ~12 (10 RCS + 1 generation + 1 verification).

## Telegram Bot

Scoped to query + lightweight paper/project management. No PDF upload (use web UI for that).

### Handlers

**Text messages** (no command prefix): treated as a query. Runs the full retrieval pipeline, returns cited answer. Long answers split across multiple messages.

**Commands:**
- `/create <name> [description]` — create a new project
- `/list` — list all projects with paper counts
- `/add <doi_url> [project]` — fetch paper by DOI, parse, add to project (defaults to "general" if no project specified)
- `/scope <project>` — set project context for all subsequent queries
- `/scope` — show current scope
- `/scope all` — reset to query all papers

### Allow list

Same pattern as second-brain: `TELEGRAM_ALLOWED_USER_IDS` env var.

## Web UI

React + Vite + TypeScript. Three pages.

### Query Page (/)

- Text input for question
- Optional project filter dropdown
- Submit → shows answer with inline citations
- Each citation is clickable/expandable to show source context
- References section at bottom with paper metadata

### Upload Page (/upload)

- Drag-and-drop zone for PDF files
- DOI input field (alternative to file upload)
- Project selector (assign to existing project or create new)
- Shows parsing progress and extracted metadata for confirmation
- Displays extracted sections, tables, figures for verification

### Library Page (/library)

- Sidebar: list of projects (click to filter)
- Main area: table of papers (title, authors, year, journal, chunks, project)
- Click paper → expandable detail view showing sections, chunk counts
- Delete paper / remove from project actions

## API Endpoints

### Ingestion

```
POST /papers              # Upload PDF file (multipart), optional project query param
POST /papers/doi          # {"doi": "10.1234/...", "project": "flim-review"}
```

### Retrieval

```
POST /query               # {"question": str, "project": str | null, "top_k": int}
                          # Returns: {answer, references: [{citation_key, title, authors, year, doi, section, summary}]}
```

### Management

```
GET  /projects                        # List all projects
POST /projects                        # {"name": str, "description": str}
DELETE /projects/{name}               # Delete project (not papers)

GET  /papers                          # List papers, optional ?project= filter
GET  /papers/{id}                     # Paper detail with section breakdown
DELETE /papers/{id}                   # Delete paper and all chunks
PUT  /papers/{id}/projects            # {"projects": ["proj1", "proj2"]}
```

### Health

```
GET  /health
```

## Configuration

```python
class Settings(BaseSettings):
    anthropic_api_key: str = ""
    telegram_bot_token: str = ""
    telegram_allowed_user_ids: list[int] = []
    llm_model: str = "claude-sonnet-4-6-20250620"
    embedding_model: str = "BAAI/bge-m3"
    reranker_model: str = "BAAI/bge-reranker-v2-m3"
    data_dir: Path = Path("./data")
    crossref_email: str = ""  # polite pool for Crossref API
    rcs_relevance_threshold: int = 3  # min score to keep chunk in RCS
    rcs_max_chunks_per_paper: int = 3  # max chunks per paper after rerank

    model_config = {"env_file": ".env"}
```

## Dependencies

Carried from second-brain where applicable, new additions marked.

| Package | Purpose | New? |
|---------|---------|------|
| `fastapi` | Web framework | No |
| `uvicorn[standard]` | ASGI server | No |
| `chromadb` | Vector database | No |
| `sentence-transformers` | BGE-M3 embeddings + BGE-reranker | No |
| `python-telegram-bot` | Telegram bot | No |
| `anthropic` | Claude API (generation, RCS, verification) | No |
| `pydantic-settings` | Configuration | No |
| `rank-bm25` | BM25 keyword search | No |
| `docling` | PDF parsing with structure extraction | Yes |
| `httpx` | Crossref/Unpaywall API calls | Yes |

Removed from second-brain: `openai-whisper`, `pypdf`, `python-docx`, `openai` (not needed — Anthropic only).

## Testing Strategy

Mirror second-brain's pytest structure. Key test areas:

- `test_parser.py` — Docling parsing, section tree extraction
- `test_chunker.py` — Section-aware chunking, table/figure handling
- `test_metadata.py` — Crossref DOI resolution
- `test_store.py` — ChromaDB operations with project metadata filtering
- `test_rcs.py` — Contextual summarization scoring and filtering
- `test_generator.py` — Citation format in generated answers
- `test_verifier.py` — Post-hoc citation verification
- `test_api.py` — All REST endpoints
- `test_telegram.py` — Bot command handlers
