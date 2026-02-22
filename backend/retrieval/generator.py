from __future__ import annotations

import anthropic

import backend.config
from backend.models import ContextualSummary

SYSTEM_PROMPT = """You are a scientific literature assistant. Synthesize an answer from the provided evidence summaries. Follow these rules:
1. Use inline citations in [Author et al., Year] format for every factual claim.
2. Every claim must be supported by the provided evidence.
3. If the evidence is insufficient, say so honestly.
4. End with a References section listing all cited papers with their full titles."""


def _build_evidence(summaries: list[ContextualSummary]) -> str:
    parts = []
    for i, s in enumerate(summaries, 1):
        parts.append(
            f"[{i}] {s.citation_key} (Section: {s.section_path})\n"
            f"Paper: {s.paper_title}\n"
            f"{s.summary}"
        )
    return "\n\n---\n\n".join(parts)


def generate_answer(question: str, summaries: list[ContextualSummary]) -> str:
    """Generate a cited answer from contextual summaries."""
    if not summaries:
        return "No relevant evidence found in the vault to answer this question."

    evidence = _build_evidence(summaries)
    user_msg = f"Question: {question}\n\nEvidence:\n{evidence}\n\nAnswer the question with inline citations."

    settings = backend.config.settings
    client = anthropic.Anthropic(api_key=settings.anthropic_api_key)
    resp = client.messages.create(
        model=settings.llm_model,
        max_tokens=2048,
        system=SYSTEM_PROMPT,
        messages=[{"role": "user", "content": user_msg}],
    )
    return resp.content[0].text
