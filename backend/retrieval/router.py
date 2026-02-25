import re

from fastapi import APIRouter
from pydantic import BaseModel

from backend.retrieval.search import retrieve
from backend.retrieval.generator import generate_answer
from backend.retrieval.feedback import self_feedback_loop
from backend.retrieval.verifier import verify_citations

router = APIRouter(tags=["query"])


class QueryRequest(BaseModel):
    question: str
    project: str | None = None
    top_k: int = 15


def _extract_cited_keys(answer: str) -> set[str]:
    """Extract all [Author et al., Year] citation keys from the answer."""
    return set(re.findall(r"\[([^\]]+?\,\s*\d{4})\]", answer))


@router.post("/query")
async def query(req: QueryRequest):
    # Stage 1-2: Hybrid retrieval + reranking
    results = retrieve(req.question, top_k=req.top_k, project=req.project)

    if not results:
        return {"answer": "No relevant papers found.", "references": []}

    # Stage 3: Answer generation from raw chunks
    answer = generate_answer(req.question, results)

    # Stage 4: Self-feedback re-retrieval loop
    answer, results = self_feedback_loop(
        req.question, answer, results, project=req.project,
    )

    # Stage 5: Citation verification
    verified_answer = verify_citations(answer, results)

    # Build references filtered to only cited papers
    cited_keys = _extract_cited_keys(verified_answer)

    # Collect best score per paper among cited papers
    paper_best: dict[str, dict] = {}
    for r in results:
        meta = r.metadata
        paper_authors = meta.get("paper_authors", "")
        if paper_authors not in cited_keys:
            continue
        pid = meta.get("paper_id", "")
        if pid not in paper_best or r.score > paper_best[pid]["relevance_score"]:
            paper_best[pid] = {
                "citation_key": paper_authors,
                "title": meta.get("paper_title", ""),
                "section": meta.get("section_path", ""),
                "summary": r.text[:300],
                "paper_id": pid,
                "relevance_score": r.score,
            }

    references = list(paper_best.values())

    return {"answer": verified_answer, "references": references}
