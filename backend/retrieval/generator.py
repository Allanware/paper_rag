from __future__ import annotations

import backend.config
from backend.llm import generate_text
from backend.models import SearchResult

SYSTEM_PROMPT = """You are a scientific literature assistant. Synthesize an answer from the provided evidence passages. Follow these rules:
1. Use inline citations in [Author et al., Year] format for every factual claim.
2. Every claim must be supported by the provided evidence.
3. If the evidence is insufficient, say so honestly.
4. Preserve supported detail from the evidence. Do not compress a detailed answer into a terse summary.
5. Default to a well-developed response with multiple paragraphs when the evidence supports it. Cover the direct answer first, then important mechanisms, distinctions across studies, and limitations or uncertainty where relevant.
6. If the evidence shows nuance, disagreement, or scope conditions, explain them instead of flattening them into a single short statement.
7. Inline citations must contain ONLY the citation key, never paper titles, notes, numbering, or extra text inside the brackets.
8. If multiple citations appear together, separate them with semicolons inside one bracket, for example [Author et al., 2023; Other et al., 2021].
9. End with a References section listing all cited papers with their full titles.
10. In the References section, do not wrap entries in citation brackets or numeric labels."""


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
    user_msg = (
        f"Question: {question}\n\nEvidence:\n{evidence}\n\n"
        "Answer the question in a detailed, evidence-grounded way with inline citations."
    )

    settings = backend.config.settings
    return generate_text(
        prompt=user_msg,
        model=settings.active_llm_model,
        max_tokens=settings.llm_max_output_tokens,
        temperature=settings.llm_temperature,
        system_prompt=SYSTEM_PROMPT,
    )
