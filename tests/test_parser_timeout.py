import time
from unittest.mock import MagicMock, patch

from backend.ingestion.parser import ParsedDocument, parse_pdf


def _slow_convert(*args, **kwargs):
    time.sleep(10)
    return MagicMock()


def _memory_error_convert(*args, **kwargs):
    raise MemoryError("out of memory")


def _generic_error_convert(*args, **kwargs):
    raise RuntimeError("Invalid buffer size: 63.39 GiB")


def test_parse_timeout(tmp_path, monkeypatch):
    pdf = tmp_path / "test.pdf"
    pdf.write_bytes(b"%PDF-" + b"x" * 1000)

    with patch("backend.ingestion.parser.DocumentConverter") as mock_cls:
        mock_cls.return_value.convert = _slow_convert
        result = parse_pdf(pdf, timeout=1)

    assert result.error is not None
    assert "timed out" in result.error
    assert result.sections == []


def test_parse_memory_error(tmp_path):
    pdf = tmp_path / "test.pdf"
    pdf.write_bytes(b"%PDF-" + b"x" * 1000)

    with patch("backend.ingestion.parser.DocumentConverter") as mock_cls:
        mock_cls.return_value.convert = _memory_error_convert
        result = parse_pdf(pdf, timeout=10)

    assert result.error is not None
    assert "memory" in result.error.lower()
    assert result.sections == []


def test_parse_generic_error(tmp_path):
    pdf = tmp_path / "test.pdf"
    pdf.write_bytes(b"%PDF-" + b"x" * 1000)

    with patch("backend.ingestion.parser.DocumentConverter") as mock_cls:
        mock_cls.return_value.convert = _generic_error_convert
        result = parse_pdf(pdf, timeout=10)

    assert result.error is not None
    assert "63.39 GiB" in result.error
    assert result.sections == []


def test_parse_error_field_none_on_success(tmp_path):
    """ParsedDocument.error is None by default."""
    doc = ParsedDocument(title="Good Paper", sections=[{"text": "data", "section_path": "Body", "chunk_type": "text"}])
    assert doc.error is None
