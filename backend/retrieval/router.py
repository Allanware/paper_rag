from __future__ import annotations

import re

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

import logging

from backend.auth.dependencies import get_optional_user
from backend.ingestion.dependencies import get_auth_db, get_project_manager
from backend.models import SearchResult
from backend.retrieval.search import retrieve
from backend.retrieval.generator import generate_answer
from backend.retrieval.feedback import self_feedback_loop
from backend.retrieval.verifier import verify_citations

logger = logging.getLogger(__name__)

router = APIRouter(tags=["query"])


class QueryRequest(BaseModel):
    question: str
    project: str | None = None
    core_only: bool = False
    top_k: int = Field(default=10, ge=1, le=200)


_REFS_HEADING_RE = re.compile(
    r"\n\s*(?:#{1,3}\s*)?(?:\*\*)?(?:References|Bibliography)(?:\*\*)?:?\s*\n",
    re.IGNORECASE,
)


def _normalize_key(key: str) -> str:
    """Normalize a citation key for fuzzy matching against metadata."""
    key = re.sub(r"\s+", " ", key.strip())
    key = key.replace(" and ", " & ")
    return key


def _extract_cited_keys(answer: str) -> set[str]:
    """Extract all [Author et al., Year] citation keys from the answer."""
    return set(re.findall(r"\[([^\]]+?,\s*\d{4})\]", answer))


def _build_score_map(results: list[SearchResult]) -> dict[str, float]:
    """Map normalized citation key → best reranker score across chunks."""
    scores: dict[str, float] = {}
    for r in results:
        key = _normalize_key(r.metadata.get("paper_authors", ""))
        if key and (key not in scores or r.score > scores[key]):
            scores[key] = r.score
    return scores


def _inject_scores(answer: str, score_map: dict[str, float]) -> str:
    """Append relevance scores to each entry in the References section."""
    match = _REFS_HEADING_RE.search(answer)
    if not match:
        return answer

    before = answer[: match.end()]
    refs_text = answer[match.end() :]

    lines = refs_text.split("\n")
    new_lines = []
    for line in lines:
        norm_line = _normalize_key(line)
        for key, score in score_map.items():
            if key in norm_line:
                line = f"{line.rstrip()} (relevance: {score:.2f})"
                break
        new_lines.append(line)

    return before + "\n".join(new_lines)


@router.post("/query")
async def query(req: QueryRequest, user: dict | None = Depends(get_optional_user)):
    if req.project:
        if user is None:
            raise HTTPException(status_code=401, detail="Not authenticated")
        pm = get_project_manager()
        if pm.get(req.project) is None:
            raise HTTPException(status_code=404, detail=f"Project '{req.project}' does not exist")
        db = get_auth_db()
        if not user.get("is_admin") and not db.is_project_member(req.project, user["sub"]):
            raise HTTPException(status_code=403, detail="Not a member of this project")
    # Without a project scope, restrict to core papers unless admin
    core_only = req.core_only
    if not req.project and not (user and user.get("is_admin")):
        core_only = True
    # Stage 1-2: Hybrid retrieval + reranking
    results = retrieve(req.question, top_k=req.top_k, project=req.project, core_only=core_only)

    if not results:
        return {"answer": "No relevant papers found.", "references": []}

    # Stage 3: Answer generation from raw chunks
    answer = generate_answer(req.question, results)

    # Stage 4: Self-feedback re-retrieval loop
    answer, results = self_feedback_loop(
        req.question, answer, results, project=req.project, core_only=core_only,
    )

    # Stage 5: Citation verification (non-fatal — return unverified answer on failure)
    try:
        verified_answer = verify_citations(answer, results)
    except Exception as e:
        logger.warning("Citation verification failed, returning unverified answer: %s", e)
        verified_answer = answer

    # Inject reranker relevance scores into the References section
    score_map = _build_score_map(results)
    final_answer = _inject_scores(verified_answer, score_map)

    # Build structured references for cited papers
    cited_keys = _extract_cited_keys(final_answer)
    # Normalize cited keys so "and" vs "&" mismatches are resolved
    cited_normalized = {_normalize_key(k) for k in cited_keys}
    paper_best: dict[str, dict] = {}
    for r in results:
        meta = r.metadata
        raw_key = meta.get("paper_authors", "")
        norm_key = _normalize_key(raw_key)
        if raw_key not in cited_keys and norm_key not in cited_normalized:
            continue
        pid = meta.get("paper_id", "")
        if pid not in paper_best or r.score > paper_best[pid]["relevance_score"]:
            paper_best[pid] = {
                "citation_key": raw_key,
                "title": meta.get("paper_title", ""),
                "section": meta.get("section_path", ""),
                "summary": r.text[:300],
                "paper_id": pid,
                "relevance_score": r.score,
            }

    return {"answer": final_answer, "references": list(paper_best.values())}
