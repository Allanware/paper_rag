from backend.ingestion.chunker import chunk_sections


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
