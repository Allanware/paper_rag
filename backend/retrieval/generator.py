from __future__ import annotations

import anthropic

import backend.config
from backend.models import SearchResult

SYSTEM_PROMPT = """You are a scientific literature assistant. Synthesize an answer from the provided evidence passages. Follow these rules:
1. Use inline citations in [Author et al., Year] format for every factual claim.
2. Every claim must be supported by the provided evidence.
3. If the evidence is insufficient, say so honestly.
4. End with a References section listing all cited papers with their full titles."""


def _build_evidence(results: list[SearchResult]) -> str:
    parts = []
    for i, r in enumerate(results, 1):
        meta = r.metadata
        citation_key = meta.get("paper_authors", "Unknown")
        section = meta.get("section_path", "Unknown")
        title = meta.get("paper_title", "Unknown")
        parts.append(
            f"[{i}] {citation_key} (Section: {section})\n"
            f"Paper: {title}\n"
            f"{r.text}"
        )
    return "\n\n---\n\n".join(parts)


def generate_answer(question: str, results: list[SearchResult]) -> str:
    """Generate a cited answer from search results."""
    if not results:
        return "No relevant evidence found in the vault to answer this question."

    evidence = _build_evidence(results)
    user_msg = f"Question: {question}\n\nEvidence:\n{evidence}\n\nAnswer the question with inline citations."

    settings = backend.config.settings
    client = settings.get_anthropic_client()
    resp = client.messages.create(
        model=settings.llm_model,
        max_tokens=4096,
        temperature=settings.llm_temperature,
        system=SYSTEM_PROMPT,
        messages=[{"role": "user", "content": user_msg}],
    )
    return resp.content[0].text
