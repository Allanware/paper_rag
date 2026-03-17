from __future__ import annotations

import logging

import backend.config
from backend.llm import generate_text
from backend.models import SearchResult
from backend.retrieval.generator import generate_answer
from backend.retrieval.search import retrieve

logger = logging.getLogger(__name__)

FEEDBACK_PROMPT = """You are a scientific literature assistant reviewing your own answer for completeness.

Question: {question}

Your current answer:
{answer}

Identify any important gaps, missing perspectives, or aspects of the question that are not adequately addressed. If the answer is complete and sufficient, respond with exactly:
NO_GAPS

Otherwise, respond with 1-3 short search queries (one per line) that would help fill the gaps. Only output the queries, nothing else."""


def _parse_feedback(response: str) -> list[str]:
    """Parse feedback response into gap queries, or empty list if no gaps."""
    text = response.strip()
    if text == "NO_GAPS":
        return []
    queries = [line.strip() for line in text.splitlines() if line.strip()]
    return queries[:3]


def _deduplicate_results(
    existing: list[SearchResult], new: list[SearchResult]
) -> list[SearchResult]:
    """Merge new results into existing, deduplicating by chunk ID."""
    seen = set()
    for r in existing:
        chunk_id = f"{r.metadata.get('paper_id', '')}::chunk{r.metadata.get('chunk_index', '')}"
        seen.add(chunk_id)

    merged = list(existing)
    for r in new:
        chunk_id = f"{r.metadata.get('paper_id', '')}::chunk{r.metadata.get('chunk_index', '')}"
        if chunk_id not in seen:
            seen.add(chunk_id)
            merged.append(r)
    return merged


def self_feedback_loop(
    question: str,
    answer: str,
    results: list[SearchResult],
    max_rounds: int | None = None,
    feedback_top_k: int | None = None,
    project: str | None = None,
    core_only: bool = False,
) -> tuple[str, list[SearchResult]]:
    """Run self-feedback re-query loop to fill gaps in the answer.

    Returns the (possibly improved) answer and the (possibly expanded) results.
    """
    settings = backend.config.settings
    if max_rounds is None:
        max_rounds = settings.max_feedback_rounds
    if feedback_top_k is None:
        feedback_top_k = settings.feedback_top_k

    if max_rounds <= 0:
        return answer, results

    for _ in range(max_rounds):
        try:
            feedback_text = generate_text(
                prompt=FEEDBACK_PROMPT.format(question=question, answer=answer),
                model=settings.active_llm_model,
                max_tokens=settings.feedback_max_output_tokens,
                temperature=settings.llm_temperature,
                system_prompt=None,
                gemini_thinking_level=settings.gemini_feedback_thinking_level,
            )
        except Exception:
            logger.warning("Feedback LLM call failed, stopping loop.", exc_info=True)
            break

        gap_queries = _parse_feedback(feedback_text)
        if not gap_queries:
            break

        # Re-retrieve for each gap query and merge
        for gap_query in gap_queries:
            new_results = retrieve(gap_query, top_k=feedback_top_k, project=project, core_only=core_only)
            results = _deduplicate_results(results, new_results)

        # Regenerate answer with expanded evidence
        try:
            answer = generate_answer(question, results)
        except Exception:
            logger.warning("Answer regeneration failed during feedback, keeping prior answer.", exc_info=True)
            break

    return answer, results
