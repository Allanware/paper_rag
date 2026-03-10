from __future__ import annotations

import anthropic

import backend.config
from backend.models import SearchResult

VERIFY_PROMPT = """Review this answer for citation accuracy and reference consistency.

Answer:
{answer}

Available evidence (citation key → paper title, with supporting text):
{evidence}

Perform ALL of the following checks:

1. INLINE CITATION CHECK: For each [Author et al., Year] citation in the answer body, verify it is supported by the corresponding evidence. Remove any inline citation that is NOT supported by evidence.

2. REFERENCES-TO-BODY CHECK: Every entry in the References section must correspond to at least one inline citation in the body. Remove any reference that is not cited inline.

3. BODY-TO-REFERENCES CHECK: Every inline [Author et al., Year] citation that remains after step 1 must have a matching entry in the References section. Add any missing reference entries using the paper titles from the evidence above.

4. METADATA ACCURACY CHECK: Ensure reference titles and author names in the References section match the evidence metadata above. Correct any mismatches.

Do not add new information or claims. Output ONLY the corrected answer text with the same formatting, including the corrected References section. Do not include any preamble, commentary, or meta-text about your review process."""


def verify_citations(answer: str, results: list[SearchResult]) -> str:
    """Post-hoc citation verification (OpenScholar approach)."""
    if not results:
        return answer

    evidence_parts = []
    for r in results:
        citation_key = r.metadata.get("paper_authors", "Unknown")
        title = r.metadata.get("paper_title", "Unknown")
        evidence_parts.append(
            f"- {citation_key} | Paper: {title}\n  {r.text}"
        )
    evidence = "\n".join(evidence_parts)

    settings = backend.config.settings
    client = settings.get_anthropic_client()
    resp = client.messages.create(
        model=settings.verifier_model,
        max_tokens=4096,
        temperature=settings.llm_temperature,
        messages=[{
            "role": "user",
            "content": VERIFY_PROMPT.format(answer=answer, evidence=evidence),
        }],
    )
    return resp.content[0].text
