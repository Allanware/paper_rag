from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from backend.ingestion.pdf_fetcher import (
    MIN_PDF_SIZE,
    fetch_pdf_for_doi,
    is_valid_pdf_bytes,
    is_valid_pdf_file,
)


def test_is_valid_pdf_bytes_valid():
    content = b"%PDF-" + b"x" * MIN_PDF_SIZE
    assert is_valid_pdf_bytes(content) is True


def test_is_valid_pdf_bytes_too_small():
    assert is_valid_pdf_bytes(b"%PDF-small") is False


def test_is_valid_pdf_bytes_wrong_magic():
    assert is_valid_pdf_bytes(b"<html>" + b"x" * MIN_PDF_SIZE) is False


def test_is_valid_pdf_file_valid(tmp_path):
    pdf = tmp_path / "test.pdf"
    pdf.write_bytes(b"%PDF-" + b"x" * MIN_PDF_SIZE)
    assert is_valid_pdf_file(pdf) is True


def test_is_valid_pdf_file_missing(tmp_path):
    assert is_valid_pdf_file(tmp_path / "nope.pdf") is False


def test_is_valid_pdf_file_too_small(tmp_path):
    pdf = tmp_path / "small.pdf"
    pdf.write_bytes(b"%PDF-tiny")
    assert is_valid_pdf_file(pdf) is False


@pytest.mark.anyio
async def test_cached_pdf_returns_immediately(tmp_path):
    dest = tmp_path / "10.1234_cached.pdf"
    dest.write_bytes(b"%PDF-" + b"x" * MIN_PDF_SIZE)

    with patch("backend.ingestion.pdf_fetcher.httpx") as mock_httpx:
        result = await fetch_pdf_for_doi("10.1234/cached", dest_dir=tmp_path)

    assert result == dest
    mock_httpx.AsyncClient.assert_not_called()


@pytest.mark.anyio
async def test_unpaywall_fallback_to_semantic_scholar(tmp_path):
    pdf_content = b"%PDF-" + b"x" * MIN_PDF_SIZE

    async def mock_get(url, **kwargs):
        resp = MagicMock()
        if "unpaywall" in url:
            resp.status_code = 404
        elif "semanticscholar" in url:
            resp.status_code = 200
            resp.json.return_value = {"openAccessPdf": {"url": "https://example.com/paper.pdf"}}
        elif url == "https://example.com/paper.pdf":
            resp.status_code = 200
            resp.content = pdf_content
        else:
            resp.status_code = 404
        return resp

    mock_client = AsyncMock()
    mock_client.get = mock_get
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=False)

    with patch("backend.ingestion.pdf_fetcher.httpx.AsyncClient", return_value=mock_client):
        result = await fetch_pdf_for_doi("10.1234/fallback", dest_dir=tmp_path)

    assert result is not None
    assert result.exists()
    assert is_valid_pdf_bytes(result.read_bytes())


@pytest.mark.anyio
async def test_all_sources_fail_returns_none(tmp_path):
    async def mock_get(url, **kwargs):
        resp = MagicMock()
        resp.status_code = 404
        resp.json.return_value = {}
        return resp

    mock_client = AsyncMock()
    mock_client.get = mock_get
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=False)

    with patch("backend.ingestion.pdf_fetcher.httpx.AsyncClient", return_value=mock_client):
        result = await fetch_pdf_for_doi("10.9999/nothing", dest_dir=tmp_path)

    assert result is None
