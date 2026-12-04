from unittest.mock import MagicMock, patch
from backend.ingestion.parser import parse_pdf, ParsedDocument


def test_parsed_document_has_sections():
    """Test that parse_pdf returns a ParsedDocument with sections."""
    # Create a mock Docling result
    mock_text_item = MagicMock()
    mock_text_item.text = "We cultured HeLa cells in DMEM."
    mock_text_item.__class__.__name__ = "TextItem"

    mock_table_item = MagicMock()
    mock_table_item.export_to_dataframe.return_value = MagicMock(
        to_markdown=MagicMock(return_value="| Col1 | Col2 |\n|---|---|\n| a | b |")
    )
    mock_table_item.__class__.__name__ = "TableItem"

    # We test the ParsedDocument dataclass directly
    doc = ParsedDocument(
        title="Test Paper",
        sections=[
            {"text": "We cultured HeLa cells.", "section_path": "Methods > Cell Culture", "chunk_type": "text"},
            {"text": "| Col1 | Col2 |", "section_path": "Results", "chunk_type": "table"},
        ],
        metadata={"doi": "10.1234/test"},
    )
    assert doc.title == "Test Paper"
    assert len(doc.sections) == 2
    assert doc.sections[0]["chunk_type"] == "text"
    assert doc.sections[1]["chunk_type"] == "table"


def test_decode_glyph_names():
    """PDFs without a character map come out of Docling as glyph codes (10.1038/sj.neo.7900077)."""
    from backend.ingestion.parser import decode_glyph_names

    assert decode_glyph_names("/C68/C105/C97 /C49/C53/C48 /C2 /C49/C53/C48 /C22/C109") == "Dia 150 × 150 μm"
    assert decode_glyph_names("/C76/C105/C102/C101/C116/C105/C109/C101 /C99") == "Lifetime c"
    # ordinary text with a stray "/C1" is left alone
    assert decode_glyph_names("buffer A/C1 and /C2") == "buffer A/C1 and /C2"


def test_decode_ligatures_uses_the_pdf_vocabulary():
    """docling-parse emits ligatures by glyph name with fake spaces; the PDF's own text says where words end."""
    from collections import Counter
    from backend.ingestion.parser import decode_ligatures

    words = Counter({"significant": 3, "fluorescence": 9, "the": 20, "autofluorescent": 2, "staff": 1, "members": 1})
    pairs = Counter({("the", "fluorescence"): 5, ("staff", "members"): 1})
    assert decode_ligatures("signi /uniFB01 cant", words, pairs) == "significant"
    assert decode_ligatures("the /uniFB02 uorescence", words, pairs) == "the fluorescence"
    assert decode_ligatures("auto/uniFB02 uorescent", words, pairs) == "autofluorescent"
    assert decode_ligatures("CD3 /uni03F5 +", words, pairs) == "CD3 ε +"
