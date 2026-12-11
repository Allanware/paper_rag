from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse

import backend.config
from backend.ingestion.dependencies import get_figure_store, get_reranker

router = APIRouter(tags=["figures"])

PAGE_SIZE = 48
MIN_SCORE = 0.3  # reranker relevance (0-1): real matches score above this, filler falls to ~0.003


@router.get("/figures")
def list_figures(q: str = Query("", max_length=300), page: int = Query(1, ge=1)):
    """Search the figure library, or browse it (newest papers first) when q is empty."""
    store = get_figure_store()
    q = q.strip()
    if q:
        hits = store.search(q, top_k=PAGE_SIZE * 2)
        reranker = get_reranker()
        if reranker and hits:
            texts = [f"{h.metadata['label']}. {h.metadata['caption']} {h.metadata['paper_title']}" for h in hits]
            hits = [hits[i] for i, score in reranker.rerank(q, texts, top_k=PAGE_SIZE) if score >= MIN_SCORE]
        items = [h.metadata for h in hits[:PAGE_SIZE]]
        return {"items": items, "page": 1, "pages": 1, "total": len(items)}

    items = sorted(store.list_all(), key=lambda m: (-m["paper_year"], m["paper_title"], m["chunk_index"]))
    pages = max(1, -(-len(items) // PAGE_SIZE))
    start = (page - 1) * PAGE_SIZE
    return {"items": items[start:start + PAGE_SIZE], "page": page, "pages": pages, "total": len(items)}


@router.get("/figures/img/{path:path}")
def figure_image(path: str):
    base = (backend.config.settings.figures_dir / "images").resolve()
    file = (base / path).resolve()
    if not file.is_relative_to(base) or not file.is_file():
        raise HTTPException(status_code=404, detail="Image not found")
    return FileResponse(file, headers={"Cache-Control": "public, max-age=86400"})
