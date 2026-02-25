from __future__ import annotations

import re


def _sentence_split(text: str) -> list[str]:
    """Split text into sentences."""
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z])", text)
    return [p.strip() for p in parts if p.strip()]


def _merge_small_sections(
    sections: list[dict],
    min_chunk_size: int = 50,
) -> list[dict]:
    """Merge consecutive small text sections that share the same section_path.

    Tiny fragments (single characters, figure panel labels, OCR artifacts) are
    accumulated until the merged text reaches *min_chunk_size* or the
    section_path / chunk_type changes.  Non-text chunks (tables, figure
    captions) are emitted as-is and act as merge boundaries.
    """
    merged: list[dict] = []
    buf_texts: list[str] = []
    buf_path: str | None = None
    buf_type: str | None = None

    def _flush() -> None:
        if not buf_texts:
            return
        merged.append({
            "text": " ".join(buf_texts),
            "section_path": buf_path,
            "chunk_type": buf_type,
        })
        buf_texts.clear()

    for section in sections:
        text = section["text"]
        section_path = section["section_path"]
        chunk_type = section["chunk_type"]

        # Non-text chunks are never merged — flush and emit directly.
        if chunk_type in ("table", "figure_caption"):
            _flush()
            merged.append(section.copy())
            buf_path = None
            buf_type = None
            continue

        # Boundary: section_path or chunk_type changed.
        if section_path != buf_path or chunk_type != buf_type:
            _flush()
            buf_path = section_path
            buf_type = chunk_type

        buf_texts.append(text)

        # Once the buffer is large enough, flush it.
        buf_len = sum(len(t) for t in buf_texts) + len(buf_texts) - 1
        if buf_len >= min_chunk_size:
            _flush()
            buf_path = section_path
            buf_type = chunk_type

    _flush()
    return merged


def chunk_sections(
    sections: list[dict],
    max_chunk_size: int = 1000,
    overlap: int = 200,
    min_chunk_size: int = 50,
) -> list[dict]:
    """Merge small sections then split large ones into chunks.

    Tables and figure captions are never split or merged.

    Each input section dict has: text, section_path, chunk_type.
    Output adds the same keys (text may be a sub-section).
    """
    sections = _merge_small_sections(sections, min_chunk_size=min_chunk_size)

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
