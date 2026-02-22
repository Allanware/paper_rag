from __future__ import annotations

import re


def _sentence_split(text: str) -> list[str]:
    """Split text into sentences."""
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z])", text)
    return [p.strip() for p in parts if p.strip()]


def chunk_sections(
    sections: list[dict],
    max_chunk_size: int = 1000,
    overlap: int = 200,
) -> list[dict]:
    """Split sections into chunks. Tables and figure captions are never split.

    Each input section dict has: text, section_path, chunk_type.
    Output adds the same keys (text may be a sub-section).
    """
    chunks: list[dict] = []

    for section in sections:
        text = section["text"]
        section_path = section["section_path"]
        chunk_type = section["chunk_type"]

        # Tables and figure captions: keep as-is
        if chunk_type in ("table", "figure_caption"):
            chunks.append(section.copy())
            continue

        # Short text sections: keep as-is
        if len(text) <= max_chunk_size:
            chunks.append(section.copy())
            continue

        # Long text: sentence-aware splitting with overlap
        sentences = _sentence_split(text)
        if not sentences:
            chunks.append(section.copy())
            continue

        current: list[str] = []
        current_len = 0

        for sentence in sentences:
            if current_len + len(sentence) > max_chunk_size and current:
                chunks.append({
                    "text": " ".join(current),
                    "section_path": section_path,
                    "chunk_type": chunk_type,
                })
                # Overlap: keep trailing sentences
                overlap_text = ""
                overlap_sents: list[str] = []
                for s in reversed(current):
                    if len(overlap_text) + len(s) > overlap:
                        break
                    overlap_sents.insert(0, s)
                    overlap_text = " ".join(overlap_sents)
                current = overlap_sents
                current_len = len(overlap_text)

            current.append(sentence)
            current_len += len(sentence) + 1

        if current:
            chunks.append({
                "text": " ".join(current),
                "section_path": section_path,
                "chunk_type": chunk_type,
            })

    return chunks
