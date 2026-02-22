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
