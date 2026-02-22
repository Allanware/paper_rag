from __future__ import annotations

import logging
import re

import anthropic

import backend.config
from backend.models import ContextualSummary, SearchResult

logger = logging.getLogger(__name__)

RCS_PROMPT = """Given the query: {query}
And this passage from {paper_citation} (Section: {section_path}):

{chunk_text}

Respond in exactly this format:
1. Relevance: <score 1-5, where 1=irrelevant, 5=directly answers the query>
2. Summary: <query-focused summary of key information from this passage>
3. Citation key: <author citation in format "Author et al., Year">"""


def _parse_rcs_response(text: str, fallback_citation: str) -> tuple[int, str, str]:
    """Parse the structured RCS response."""
    score = 0
    summary = ""
    citation_key = fallback_citation

    score_match = re.search(r"Relevance:\s*(\d)", text)
    if score_match:
        score = int(score_match.group(1))

    summary_match = re.search(r"Summary:\s*(.+?)(?:\n3\.|$)", text, re.DOTALL)
    if summary_match:
        summary = summary_match.group(1).strip()

    citation_match = re.search(r"Citation key:\s*(.+)", text)
    if citation_match:
        citation_key = citation_match.group(1).strip()

    return score, summary, citation_key


def contextual_summarize(
    query: str,
    results: list[SearchResult],
    relevance_threshold: int | None = None,
) -> list[ContextualSummary]:
    """Score and summarize each chunk with an LLM (PaperQA2 RCS approach)."""
    settings = backend.config.settings
    if relevance_threshold is None:
        relevance_threshold = settings.rcs_relevance_threshold

    client = anthropic.Anthropic(api_key=settings.anthropic_api_key)
    summaries: list[ContextualSummary] = []

    for result in results:
        meta = result.metadata
        prompt = RCS_PROMPT.format(
            query=query,
            paper_citation=meta.get("paper_authors", "Unknown"),
            section_path=meta.get("section_path", "Unknown"),
            chunk_text=result.text,
        )

        try:
            resp = client.messages.create(
                model=settings.llm_model,
                max_tokens=512,
                messages=[{"role": "user", "content": prompt}],
            )
            response_text = resp.content[0].text
        except Exception:
            logger.warning("RCS call failed for chunk, skipping.")
            continue

        score, summary, citation_key = _parse_rcs_response(
            response_text, meta.get("paper_authors", "Unknown")
        )

        if score >= relevance_threshold:
            summaries.append(ContextualSummary(
                citation_key=citation_key,
                section_path=meta.get("section_path", ""),
                summary=summary,
                relevance_score=score,
                paper_title=meta.get("paper_title", ""),
                paper_id=meta.get("paper_id", ""),
            ))

    return summaries
