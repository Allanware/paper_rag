from __future__ import annotations

import anthropic

import backend.config
from backend.models import ContextualSummary

VERIFY_PROMPT = """Review this answer for citation accuracy.

Answer:
{answer}

Available evidence:
{evidence}

For each [Author et al., Year] citation in the answer, verify it is supported by the corresponding evidence. Remove any citations that are not supported by the evidence. Do not add new information. Return the corrected answer with the same formatting, including the References section."""


def verify_citations(answer: str, summaries: list[ContextualSummary]) -> str:
    """Post-hoc citation verification (OpenScholar approach)."""
    if not summaries:
        return answer

    evidence_parts = []
    for s in summaries:
        evidence_parts.append(f"- {s.citation_key}: {s.summary}")
    evidence = "\n".join(evidence_parts)

    settings = backend.config.settings
    client = anthropic.Anthropic(api_key=settings.anthropic_api_key)
    resp = client.messages.create(
        model=settings.llm_model,
        max_tokens=2048,
        messages=[{
            "role": "user",
            "content": VERIFY_PROMPT.format(answer=answer, evidence=evidence),
        }],
    )
    return resp.content[0].text
