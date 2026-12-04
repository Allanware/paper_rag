# Ingestion

PDF parsing, chunking, embedding, and storage pipeline.

## Pipeline

```
PDF/DOI
  → parser.py: Docling parse → structured sections (hierarchy, tables, figures)
  → metadata.py: DOI regex extraction + Crossref API → authors, year, journal
  → chunker.py: sentence-aware chunking (1000 chars max, 200 char overlap)
  → embedder.py: BAAI/bge-m3 (SentenceTransformer) → 1024-dim vectors
  → store.py: ChromaDB upsert + bm25_index.py update
  → ingestion_log.py: record outcome (DOI keys always lowercased)
```

## Files

| File | Responsibility |
|------|---------------|
| `parser.py` | Docling PDF parsing: section tree, tables→markdown, figure captions; decodes glyph names Docling leaves in the text: "/C68/C105" codes (PDFs without a character map) and ligatures such as "pro /uniFB01 les" (rebuilt as plain letters using the PDF's own pypdfium2 text). Timeout: 120s. |
| `chunker.py` | Merges small sections (<50 chars), splits large ones (>1000 chars) with sentence-aware splitting + 200-char overlap. Tables and figure captions are never split or merged. |
| `embedder.py` | SentenceTransformer wrapper for BAAI/bge-m3 (fp16 on GPU). Exposes `embed()` and `dimension` property. |
| `bm25_index.py` | BM25 lexical index with JSON persistence (`data/bm25_index.json`). |
| `reranker.py` | Cross-encoder reranker (BAAI/bge-reranker-v2-m3). Scores (query, chunk) pairs. |
| `store.py` | ChromaDB vector store + hybrid RRF retrieval (combines dense + BM25 results). |
| `metadata.py` | DOI regex extraction from text + Crossref API resolution. Titles are whitespace-normalized (handles inline HTML like `<i>`). |
| `ingestion_log.py` | Per-DOI ingestion state tracking (success/failed/partial). |
| `pdf_fetcher.py` | Multi-source PDF fetcher: aggregates candidate URLs from Unpaywall, OpenAlex, Semantic Scholar, Crossref, and Europe PMC; expands landing pages; prefers repository copies; optionally uses Playwright for challenge-protected publisher hosts. Keeps a download only if its first two pages print the DOI or at least half the Crossref title as one run (sources do serve other papers' PDFs); otherwise it deletes it and tries the next source. A PDF without a character map is read through docling-parse and the glyph decoder instead; a scan with no text layer fails the check and needs a manual upload. |
| `catalog.py` | PaperCatalog: manages `data/core_papers.json` (core papers with `core=true`). |
| `dependencies.py` | Singleton DI container: lazy-inits embedder, store, BM25, reranker, ingestion log, catalog, project manager. `reset()` clears singletons + frees GPU memory. |
| `router.py` | Thin HTTP adapters: `POST /papers` (upload PDF), `POST /papers/doi` (fetch by DOI + ingest), `POST /papers/bib` (parse .bib). Delegates to `PaperService.resolve_and_authorize()` + `ingest_and_route()`. |

## Key details

- Each chunk stores metadata in ChromaDB: `paper_authors` (citation key form like "Smith et al., 2023"), `section_path`, `paper_doi`, `chunk_type` ("text", "table", "figure_caption").
- Chunk IDs follow the pattern `{paper_id}::chunk{index}`.
- DOI scope model: papers are deduplicated globally by DOI. If a DOI already exists in another project, adding it to a new project shares the existing paper instead of ingesting a second copy.
- Duplicate detection: same-target DOI adds are rejected, project-to-project adds share the existing paper, and project-to-core adds move the paper into Core Library.
- Uploaded PDFs renamed to `{doi}.pdf` (slashes → underscores), stored in `data/raw/`.
