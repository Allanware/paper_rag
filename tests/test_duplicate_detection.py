import json
from unittest.mock import AsyncMock, patch

import pytest

from backend.ingestion.parser import ParsedDocument
from backend.ingestion.router import _ingest_pdf


def _mock_parsed(title="Test Paper", doi="10.1234/test"):
    return ParsedDocument(
        title=title,
        sections=[
            {"text": "We performed fluorescence imaging.", "section_path": "Methods", "chunk_type": "text"},
            {"text": "Results showed improvement.", "section_path": "Results", "chunk_type": "text"},
        ],
        metadata={"doi": doi} if doi else {},
    )


@pytest.mark.anyio
async def test_duplicate_doi_returns_existing(tmp_path):
    with patch("backend.ingestion.router.parse_pdf", return_value=_mock_parsed()), \
         patch("backend.ingestion.router.resolve_doi", new_callable=AsyncMock, return_value={"doi": "10.1234/test", "authors": ["Test A"], "year": 2024, "journal": "J"}):
        pdf = tmp_path / "test.pdf"
        pdf.write_bytes(b"%PDF-" + b"x" * 100_000)

        result1 = await _ingest_pdf(pdf, doi="10.1234/test")
        assert result1["chunks"] > 0
        assert "duplicate" not in result1

        result2 = await _ingest_pdf(pdf, doi="10.1234/test")
        assert result2.get("duplicate") is True
        assert result2["paper_id"] == result1["paper_id"]


@pytest.mark.anyio
async def test_force_reingest_replaces_paper(tmp_path):
    with patch("backend.ingestion.router.parse_pdf", return_value=_mock_parsed()), \
         patch("backend.ingestion.router.resolve_doi", new_callable=AsyncMock, return_value={"doi": "10.1234/test", "authors": ["Test A"], "year": 2024, "journal": "J"}):
        pdf = tmp_path / "test.pdf"
        pdf.write_bytes(b"%PDF-" + b"x" * 100_000)

        result1 = await _ingest_pdf(pdf, doi="10.1234/test")
        first_id = result1["paper_id"]

        result2 = await _ingest_pdf(pdf, doi="10.1234/test", force=True)
        assert result2.get("duplicate") is not True
        assert result2["paper_id"] != first_id
        assert result2["chunks"] > 0


@pytest.mark.anyio
async def test_no_doi_no_duplicate_check(tmp_path):
    with patch("backend.ingestion.router.parse_pdf", return_value=_mock_parsed(doi=None)), \
         patch("backend.ingestion.router.resolve_doi", new_callable=AsyncMock, side_effect=Exception("no doi")):
        pdf = tmp_path / "test.pdf"
        pdf.write_bytes(b"%PDF-" + b"x" * 100_000)

        result1 = await _ingest_pdf(pdf)
        result2 = await _ingest_pdf(pdf)
        assert result1["paper_id"] != result2["paper_id"]
