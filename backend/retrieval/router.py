from fastapi import APIRouter
from pydantic import BaseModel

from backend.retrieval.search import retrieve
from backend.retrieval.rcs import contextual_summarize
from backend.retrieval.generator import generate_answer
from backend.retrieval.verifier import verify_citations

router = APIRouter(tags=["query"])


class QueryRequest(BaseModel):
    question: str
    project: str | None = None
    top_k: int = 10


@router.post("/query")
async def query(req: QueryRequest):
    # Stage 1-2: Hybrid retrieval + reranking
    results = retrieve(req.question, top_k=req.top_k, project=req.project)

    if not results:
        return {"answer": "No relevant papers found.", "references": []}

    # Stage 3: Contextual summarization
    summaries = contextual_summarize(req.question, results)

    if not summaries:
        return {"answer": "Retrieved papers were not relevant to the question.", "references": []}

    # Stage 4: Answer generation
    answer = generate_answer(req.question, summaries)

    # Stage 5: Citation verification
    verified_answer = verify_citations(answer, summaries)

    references = [
        {
            "citation_key": s.citation_key,
            "title": s.paper_title,
            "section": s.section_path,
            "summary": s.summary,
            "paper_id": s.paper_id,
            "relevance_score": s.relevance_score,
        }
        for s in summaries
    ]

    return {"answer": verified_answer, "references": references}
