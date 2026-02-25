from __future__ import annotations

import anthropic

import backend.config
from backend.models import SearchResult

VERIFY_PROMPT = """Review this answer for citation accuracy.

Answer:
{answer}

Available evidence:
{evidence}

For each [Author et al., Year] citation in the answer, verify it is supported by the corresponding evidence. Remove any citations that are not supported by the evidence. Do not add new information. Output ONLY the corrected answer text with the same formatting, including the References section. Do not include any preamble, commentary, or meta-text about your review process."""


def verify_citations(answer: str, results: list[SearchResult]) -> str:
    """Post-hoc citation verification (OpenScholar approach)."""
    if not results:
        return answer

    evidence_parts = []
    for r in results:
        citation_key = r.metadata.get("paper_authors", "Unknown")
        evidence_parts.append(f"- {citation_key}: {r.text}")
    evidence = "\n".join(evidence_parts)

    settings = backend.config.settings
    client = settings.get_anthropic_client()
    resp = client.messages.create(
        model=settings.llm_model,
        max_tokens=2048,
        messages=[{
            "role": "user",
            "content": VERIFY_PROMPT.format(answer=answer, evidence=evidence),
        }],
    )
    return resp.content[0].text
