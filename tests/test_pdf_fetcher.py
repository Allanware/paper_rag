from unittest.mock import AsyncMock, patch

import httpx
import pytest

import backend.config
from backend.ingestion.pdf_fetcher import (
    MIN_PDF_SIZE,
    CandidateDiscovery,
    DownloadResult,
    PdfUrlCandidate,
    _collect_crossref_candidates,
    _extract_pdf_links_from_html,
    _expand_landing_candidate,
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
async def test_crossref_candidates_include_pdf_and_landing_links():
    class FakeClient:
        async def get(self, url, **kwargs):
            assert "crossref" in url
            return httpx.Response(
                200,
                json={
                    "message": {
                        "link": [
                            {
                                "URL": "https://publisher.example/article.pdf",
                                "content-type": "application/pdf",
                                "intended-application": "text-mining",
                            }
                        ],
                        "resource": {"primary": {"URL": "https://publisher.example/article"}},
                        "URL": "https://doi.org/10.1234/example",
                    }
                },
            )

    bundle = await _collect_crossref_candidates("10.1234/example", FakeClient())
    urls = {(candidate.url, candidate.kind) for candidate in bundle.candidates}
    assert ("https://publisher.example/article.pdf", "pdf") in urls
    assert ("https://publisher.example/article", "landing") in urls


@pytest.mark.anyio
async def test_expand_landing_candidate_extracts_citation_pdf_url():
    landing_html = """
    <html>
      <head>
        <meta name="citation_pdf_url" content="/content/example.pdf">
      </head>
      <body>Paper</body>
    </html>
    """

    class FakeClient:
        async def get(self, url, **kwargs):
            return httpx.Response(
                200,
                content=landing_html.encode(),
                headers={"content-type": "text/html; charset=utf-8"},
                request=httpx.Request("GET", url),
            )

    expanded, reason, blocked = await _expand_landing_candidate(
        FakeClient(),
        PdfUrlCandidate(
            url="https://repository.example/landing",
            source="Test",
            kind="landing",
            host_type="repository",
        ),
    )

    assert not reason
    assert blocked is False
    assert [c.url for c in expanded] == ["https://repository.example/content/example.pdf"]


def test_extract_pdf_links_prioritizes_main_pdf_before_supplementary():
    html = """
    <html>
      <head>
        <meta name="citation_pdf_url" content="/articles/PMC123/pdf/main.pdf">
      </head>
      <body>
        <a href="/articles/instance/123/bin/mmc1.pdf">Supplementary</a>
      </body>
    </html>
    """

    urls = _extract_pdf_links_from_html(html, "https://pmc.ncbi.nlm.nih.gov/articles/PMC123/")
    assert urls == [
        "https://pmc.ncbi.nlm.nih.gov/articles/PMC123/pdf/main.pdf",
        "https://pmc.ncbi.nlm.nih.gov/articles/instance/123/bin/mmc1.pdf",
    ]


@pytest.mark.anyio
async def test_fetcher_prefers_repository_candidates_before_publisher(tmp_path):
    dest = tmp_path / "10.1234_pref.pdf"

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

    calls: list[str] = []

    async def stream_side_effect(_client, url, _dest, _source_name):
        calls.append(url)
        if "europepmc" in url:
            dest.write_bytes(b"%PDF-" + b"x" * MIN_PDF_SIZE)
            return DownloadResult(dest)
        return DownloadResult(None, "publisher blocked", blocked=True)

    with patch(
        "backend.ingestion.pdf_fetcher._discover_candidates",
        new_callable=AsyncMock,
        return_value=CandidateDiscovery(
            candidates=[
                PdfUrlCandidate(
                    url="https://onlinelibrary.wiley.com/doi/pdfdirect/10.1234/test",
                    source="Unpaywall",
                    kind="pdf",
                    host_type="publisher",
                ),
                PdfUrlCandidate(
                    url="https://europepmc.org/backend/ptpmcrender.fcgi?accid=PMC123&blobtype=pdf",
                    source="Europe PMC",
                    kind="pdf",
                    host_type="repository",
                ),
            ]
        ),
    ), patch("backend.ingestion.pdf_fetcher.httpx.AsyncClient", return_value=FakeClient()), patch(
        "backend.ingestion.pdf_fetcher._stream_download",
        new_callable=AsyncMock,
        side_effect=stream_side_effect,
    ):
        result = await fetch_pdf_for_doi("10.1234/pref", dest_dir=tmp_path)

    assert result == dest
    # First call is doi.org content negotiation (fast path), then repository before publisher
    non_doi_org = [u for u in calls if "doi.org" not in u]
    assert non_doi_org[0].startswith("https://europepmc.org/")


@pytest.mark.anyio
async def test_fetcher_uses_discovered_pmid_for_pmc_fallback(tmp_path):
    dest = tmp_path / "10.1234_pmid.pdf"

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

    async def stream_side_effect(_client, url, _dest, _source_name):
        if "doi.org" in url:
            return DownloadResult(None, "HTML response instead of PDF")
        assert "PMC999" in url
        dest.write_bytes(b"%PDF-" + b"x" * MIN_PDF_SIZE)
        return DownloadResult(dest)

    with patch(
        "backend.ingestion.pdf_fetcher._discover_candidates",
        new_callable=AsyncMock,
        return_value=CandidateDiscovery(candidates=[], pmid="12345"),
    ), patch("backend.ingestion.pdf_fetcher.httpx.AsyncClient", return_value=FakeClient()), patch(
        "backend.ingestion.pdf_fetcher._try_pmc_via_pmid",
        new_callable=AsyncMock,
        return_value="https://europepmc.org/backend/ptpmcrender.fcgi?accid=PMC999&blobtype=pdf",
    ) as mock_pmid, patch(
        "backend.ingestion.pdf_fetcher._stream_download",
        new_callable=AsyncMock,
        side_effect=stream_side_effect,
    ):
        result = await fetch_pdf_for_doi("10.1234/pmid", dest_dir=tmp_path)

    assert result == dest
    assert mock_pmid.await_count == 1
    assert mock_pmid.await_args.args[0] == "12345"


@pytest.mark.anyio
async def test_fetcher_uses_playwright_fallback_when_enabled(tmp_path):
    dest = tmp_path / "10.1234_browser.pdf"

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

    async def stream_side_effect(_client, _url, _dest, _source_name):
        return DownloadResult(None, "publisher challenge page", blocked=True)

    with patch.object(
        backend.config.settings,
        "enable_browser_pdf_fallback",
        True,
    ), patch(
        "backend.ingestion.pdf_fetcher._discover_candidates",
        new_callable=AsyncMock,
        return_value=CandidateDiscovery(
            candidates=[
                PdfUrlCandidate(
                    url="https://onlinelibrary.wiley.com/doi/pdfdirect/10.1234/test",
                    source="Unpaywall",
                    kind="pdf",
                    host_type="publisher",
                )
            ]
        ),
    ), patch("backend.ingestion.pdf_fetcher.httpx.AsyncClient", return_value=FakeClient()), patch(
        "backend.ingestion.pdf_fetcher._stream_download",
        new_callable=AsyncMock,
        side_effect=stream_side_effect,
    ), patch(
        "backend.ingestion.pdf_fetcher._try_playwright_download",
        new_callable=AsyncMock,
        return_value=DownloadResult(dest),
    ) as mock_browser:
        result = await fetch_pdf_for_doi("10.1234/browser", dest_dir=tmp_path)

    assert result == dest
    mock_browser.assert_awaited_once()


@pytest.mark.anyio
async def test_all_sources_fail_returns_none(tmp_path):
    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

    with patch(
        "backend.ingestion.pdf_fetcher._discover_candidates",
        new_callable=AsyncMock,
        return_value=CandidateDiscovery(candidates=[]),
    ), patch("backend.ingestion.pdf_fetcher.httpx.AsyncClient", return_value=FakeClient()):
        result = await fetch_pdf_for_doi("10.9999/nothing", dest_dir=tmp_path)

    assert result is None
