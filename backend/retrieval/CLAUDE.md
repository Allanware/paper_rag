# Retrieval

5-stage query pipeline (OpenScholar-inspired) that retrieves evidence and generates cited answers.

## Pipeline

```
Stage 1 — Hybrid Search                          [LOCAL, deterministic]
  Query
    ├─→ BAAI/bge-m3 embeds query → cosine search in ChromaDB → ranked list A
    └─→ BM25 index → lexical search → ranked list B
  Reciprocal Rank Fusion merges A + B → top_k * 3 candidates

Stage 2 — Reranking                               [LOCAL, deterministic]
  BAAI/bge-reranker-v2-m3 (CrossEncoder)
    scores each (query, chunk) pair → re-sort
    cap at max_per_paper per paper → top_k candidates (default 15)

Stage 3 — Answer Generation                       [REMOTE API, non-deterministic]
  Claude via Anthropic API — single call
    receives raw chunk text + metadata (paper_authors, section_path, paper_title)
    synthesizes answer with inline [Author et al., Year] citations

Stage 4 — Self-Feedback Loop                      [REMOTE API, non-deterministic]
  Claude via Anthropic API — up to max_feedback_rounds iterations
    identifies gaps → re-retrieves chunks → regenerates with expanded evidence
    default: 1 round (MAX_FEEDBACK_ROUNDS=0 to disable)

Stage 5 — Citation Verification                   [REMOTE API, non-deterministic]
  Claude Haiku via Anthropic API — single call (VERIFIER_MODEL)
    cross-checks each citation against raw chunk evidence
    removes unsupported citations
```

A typical query with 1 feedback round: 4 API calls. With feedback disabled: 2 calls.

## Query scope filtering

Scope filtering happens at Stage 1 (in `store.py` search) and is maintained through Stage 4 (feedback re-retrieval). Stages 3 and 5 operate only on the results they receive — no additional filtering.

| Scope | API params | ChromaDB filter | Returns |
|-------|-----------|-----------------|---------|
| All Papers | `project=None, core_only=False` | No filter | Everything |
| Core Library | `project=None, core_only=True` | `projects == "[]"` | Core papers only |
| Project X | `project="X", core_only=False` | `projects == "[]" OR projects == '["X"]'` | Core + project X papers |

Papers are stored with `projects` as a JSON-serialized list string: `"[]"` for core, `'["project_name"]'` for project papers. ChromaDB's `$contains` operator does **not** do substring matching on strings, so all filters use `$eq` with exact values.

Three layers of filtering enforce scope:
1. **ChromaDB where filter** — vector search only returns matching documents
2. **BM25 post-filter** — lexical results filtered to match scope (via `_chunk_is_core` / `_chunk_in_project`)
3. **Safety post-filter** — final JSON-parsed check before results are returned

## Hyperparameters

| Parameter | Default | Where | Meaning |
|-----------|---------|-------|---------|
| `top_k` | 15 | `router.py` QueryRequest | Final number of chunks passed to generation (after reranking + per-paper cap) |
| `candidates_k` | `top_k * 3` (45) | `search.py` retrieve(), `store.py` search() | Over-retrieval factor: both dense and BM25 fetch this many before RRF + reranking narrows down |
| `max_per_paper` | 3 | `search.py` retrieve() | Cap chunks per paper after reranking (prevents single-paper dominance) |
| `rrf_k` | 60 | `store.py` _reciprocal_rank_fusion() | RRF smoothing constant: `score = 1/(k + rank + 1)`. Higher k reduces the gap between high and low ranks |
| `max_feedback_rounds` | 1 | `.env` / `config.py` | Self-feedback iterations (0 disables stage 4 entirely) |
| `feedback_top_k` | 5 | `.env` / `config.py` | Chunks retrieved per gap query during feedback re-retrieval |
| `feedback max_tokens` | 512 | `feedback.py` | Token limit for the feedback LLM call (gap identification, not generation) |
| `gap_queries` | max 3 | `feedback.py` _parse_feedback() | Max number of re-retrieval queries extracted from feedback response |

## Files

| File | Stage | Responsibility |
|------|-------|---------------|
| `search.py` | 1-2 | Hybrid search (dense + BM25 + RRF) + cross-encoder reranking |
| `generator.py` | 3 | LLM answer generation with inline `[Author et al., Year]` citations |
| `feedback.py` | 4 | Self-feedback loop: gap identification, re-retrieval, regeneration |
| `verifier.py` | 5 | Post-hoc citation verification against source evidence |
| `router.py` | all | `POST /query` endpoint that orchestrates all 5 stages |
