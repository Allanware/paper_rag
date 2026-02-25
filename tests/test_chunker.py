from backend.ingestion.chunker import _merge_small_sections, chunk_sections


def test_short_sections_not_split():
    sections = [
        {"text": "Short text.", "section_path": "Intro", "chunk_type": "text"},
    ]
    chunks = chunk_sections(sections)
    assert len(chunks) == 1
    assert chunks[0]["text"] == "Short text."
    assert chunks[0]["section_path"] == "Intro"


def test_long_section_split():
    long_text = "Sentence one. " * 100  # ~1400 chars
    sections = [
        {"text": long_text, "section_path": "Methods", "chunk_type": "text"},
    ]
    chunks = chunk_sections(sections, max_chunk_size=500, overlap=100)
    assert len(chunks) > 1
    for c in chunks:
        assert c["section_path"] == "Methods"
        assert c["chunk_type"] == "text"


def test_tables_not_split():
    sections = [
        {"text": "| A | B |\n|---|---|\n| 1 | 2 |" * 50, "section_path": "Results", "chunk_type": "table"},
    ]
    chunks = chunk_sections(sections)
    assert len(chunks) == 1  # tables are never split


def test_figure_captions_preserved():
    sections = [
        {"text": "Figure 1: FLIM phasor plot.", "section_path": "Results", "chunk_type": "figure_caption"},
    ]
    chunks = chunk_sections(sections)
    assert len(chunks) == 1
    assert chunks[0]["chunk_type"] == "figure_caption"


# --- merge small sections ---


def test_tiny_fragments_merged():
    """Single-character fragments under the same section_path are merged."""
    sections = [
        {"text": "A", "section_path": "Extended Data", "chunk_type": "text"},
        {"text": "B", "section_path": "Extended Data", "chunk_type": "text"},
        {"text": "C", "section_path": "Extended Data", "chunk_type": "text"},
        {"text": "D", "section_path": "Extended Data", "chunk_type": "text"},
    ]
    merged = _merge_small_sections(sections, min_chunk_size=50)
    assert len(merged) == 1
    assert merged[0]["text"] == "A B C D"
    assert merged[0]["section_path"] == "Extended Data"


def test_merge_respects_section_boundary():
    """Fragments under different section_paths are not merged together."""
    sections = [
        {"text": "A", "section_path": "Results", "chunk_type": "text"},
        {"text": "B", "section_path": "Results", "chunk_type": "text"},
        {"text": "C", "section_path": "Methods", "chunk_type": "text"},
        {"text": "D", "section_path": "Methods", "chunk_type": "text"},
    ]
    merged = _merge_small_sections(sections, min_chunk_size=50)
    assert len(merged) == 2
    assert merged[0]["section_path"] == "Results"
    assert merged[1]["section_path"] == "Methods"


def test_merge_flushes_at_threshold():
    """Buffer is flushed once it reaches min_chunk_size."""
    sections = [
        {"text": "Hello world", "section_path": "Intro", "chunk_type": "text"},
        {"text": "Another fragment here", "section_path": "Intro", "chunk_type": "text"},
        {"text": "This is a third piece of text", "section_path": "Intro", "chunk_type": "text"},
        {"text": "More text for testing", "section_path": "Intro", "chunk_type": "text"},
    ]
    merged = _merge_small_sections(sections, min_chunk_size=30)
    # Each flush happens once the buffer >= 30 chars
    assert all(m["section_path"] == "Intro" for m in merged)
    for m in merged[:-1]:  # all but the last must meet the threshold
        assert len(m["text"]) >= 30


def test_tables_not_merged():
    """Tables act as merge boundaries and are emitted as-is."""
    sections = [
        {"text": "A", "section_path": "Results", "chunk_type": "text"},
        {"text": "| col |", "section_path": "Results", "chunk_type": "table"},
        {"text": "B", "section_path": "Results", "chunk_type": "text"},
    ]
    merged = _merge_small_sections(sections, min_chunk_size=50)
    assert merged[0]["text"] == "A"
    assert merged[1]["chunk_type"] == "table"
    assert merged[2]["text"] == "B"


def test_merge_integrated_with_chunking():
    """End-to-end: tiny fragments get merged, then large merged text gets split."""
    # 30 short fragments under the same path, totaling ~600 chars
    sections = [
        {"text": f"Fragment number {i}.", "section_path": "Body", "chunk_type": "text"}
        for i in range(30)
    ]
    chunks = chunk_sections(sections, max_chunk_size=200, overlap=50, min_chunk_size=50)
    # Should produce far fewer chunks than 30
    assert len(chunks) < 30
    for c in chunks:
        assert c["section_path"] == "Body"
