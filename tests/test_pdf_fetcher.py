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
        else:
            resp.status_code = 404
        return resp

    class FakeStreamResponse:
        status_code = 200
        headers = {}

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def aiter_bytes(self, chunk_size=64 * 1024):
            yield pdf_content

    mock_client = AsyncMock()
    mock_client.get = mock_get
    mock_client.stream = MagicMock(return_value=FakeStreamResponse())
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


@pytest.mark.anyio
async def test_pdf_download_uses_streaming_instead_of_buffering_full_response(tmp_path):
    """Large PDF downloads should be streamed in chunks, not loaded via response.content."""

    class FakeStreamResponse:
        status_code = 200
        headers = {}

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def aiter_bytes(self, chunk_size=64 * 1024):
            yield b"%PDF-"
            yield b"x" * MIN_PDF_SIZE

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def get(self, url, **kwargs):
            raise AssertionError("buffered PDF download should not use client.get(...).content")

        def stream(self, method, url, **kwargs):
            assert method == "GET"
            assert url == "https://example.com/paper.pdf"
            return FakeStreamResponse()

    with patch("backend.ingestion.pdf_fetcher._try_unpaywall", new_callable=AsyncMock, return_value="https://example.com/paper.pdf"), \
         patch("backend.ingestion.pdf_fetcher._try_semantic_scholar", new_callable=AsyncMock, return_value=None), \
         patch("backend.ingestion.pdf_fetcher._try_openalex", new_callable=AsyncMock, return_value=None), \
         patch("backend.ingestion.pdf_fetcher._try_europepmc", new_callable=AsyncMock, return_value=None), \
         patch("backend.ingestion.pdf_fetcher.httpx.AsyncClient", return_value=FakeClient()):
        result = await fetch_pdf_for_doi("10.1234/streamed", dest_dir=tmp_path)

    assert result is not None
    assert result.exists()
    assert is_valid_pdf_file(result) is True
