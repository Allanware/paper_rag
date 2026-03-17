from __future__ import annotations

from collections import defaultdict

from backend.ingestion.dependencies import get_reranker, get_store
from backend.models import SearchResult


def retrieve(
    query: str,
    top_k: int = 20,
    project: str | None = None,
    core_only: bool = False,
    max_per_paper: int = 4,
) -> list[SearchResult]:
    """Hybrid retrieval with reranking and per-paper cap."""
    store = get_store()
    reranker = get_reranker()

    # Over-retrieve for reranking
    candidates_k = top_k * 3 if reranker else top_k
    candidates = store.search(query, top_k=candidates_k, project=project, core_only=core_only)

    if not candidates:
        return []

    if reranker:
        texts = [c.text for c in candidates]
        reranked = reranker.rerank(query, texts, top_k=None)
        candidates = [
            SearchResult(text=candidates[idx].text, metadata=candidates[idx].metadata, score=score)
            for idx, score in reranked
        ]

    # Per-paper cap
    paper_counts: dict[str, int] = defaultdict(int)
    capped: list[SearchResult] = []
    for c in candidates:
        pid = c.metadata.get("paper_id", "")
        if paper_counts[pid] >= max_per_paper:
            continue
        paper_counts[pid] += 1
        capped.append(c)
        if len(capped) >= top_k:
            break

    return capped
