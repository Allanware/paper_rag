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
    fetch_pdf_for_doi_result,
    is_valid_pdf_bytes,
    is_valid_pdf_file,
    text_shows_paper,
)


@pytest.fixture(autouse=True)
def downloads_show_their_doi(monkeypatch):
    # The dummy PDFs below have no text layer; their file name ("10.1234_pref") stands in for a first page printing the DOI
    monkeypatch.setattr("backend.ingestion.pdf_fetcher._first_pages_text", lambda path: path.stem)
    monkeypatch.setattr("backend.ingestion.pdf_fetcher._first_pages_glyph_text", lambda path: "")


def test_text_shows_paper_by_doi_or_title_run():
    title = "Speckle variance detection of microvasculature using swept-source optical coherence tomography"
    page = "Speckle variance detection of micro-\nvasculature using swept-source optical coherence tomography\nA. Mariampillai"
    assert text_shows_paper(page, "10.1364/ol.33.001530", title)
    assert text_shows_paper("Opt. Lett. doi:10.1364/OL.33.001530", "10.1364/ol.33.001530", title)
    # another OCT paper shares the words, not the title
    other = "Swept-source optical coherence tomography for in vivo imaging of skin microvasculature with speckle"
    assert not text_shows_paper(other, "10.1364/ol.33.001530", title)
    assert not text_shows_paper("", "10.1364/ol.33.001530", "")


@pytest.mark.anyio
async def test_fetcher_deletes_another_papers_pdf_and_tries_the_next_source(tmp_path, monkeypatch):
    dest = tmp_path / "10.1234_wrong.pdf"
    pages = {  # first page of what each source serves
        "https://a.example/x.pdf": "Guide des bonnes pratiques",
        "https://b.example/y.pdf": "Mitochondrial metabolism sustains CD8+ T cell migration",
    }
    served: list[str] = []

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

    async def stream_side_effect(_client, url, _dest, _source_name):
        if url not in pages:
            return DownloadResult(None, "HTTP 404")
        served.append(url)
        dest.write_bytes(b"%PDF-" + b"x" * MIN_PDF_SIZE)
        return DownloadResult(dest)

    monkeypatch.setattr("backend.ingestion.pdf_fetcher._first_pages_text", lambda path: pages[served[-1]])
    with patch(
        "backend.ingestion.pdf_fetcher._discover_candidates",
        new_callable=AsyncMock,
        return_value=CandidateDiscovery(candidates=[
            PdfUrlCandidate(url=url, source=f"S{i}", kind="pdf", rank=i) for i, url in enumerate(pages)
        ]),
    ), patch("backend.ingestion.pdf_fetcher.httpx.AsyncClient", return_value=FakeClient()), patch(
        "backend.ingestion.pdf_fetcher._stream_download", new_callable=AsyncMock, side_effect=stream_side_effect,
    ), patch(
        "backend.ingestion.pdf_fetcher._crossref_title", new_callable=AsyncMock,
        return_value="Mitochondrial metabolism sustains CD8+ T cell migration",
    ) as title:
        outcome = await fetch_pdf_for_doi_result("10.1234/wrong", dest_dir=tmp_path)

    assert outcome.path == dest and served == list(pages)
    assert "S0 https://a.example/x.pdf: PDF is another paper" in outcome.attempts
    title.assert_awaited_once()

    # a PDF without a character map: only its decoded glyph codes show the title
    served.clear()
    dest.unlink()
    monkeypatch.setattr("backend.ingestion.pdf_fetcher._first_pages_text", lambda path: "\x01\x04\x05\x06")
    monkeypatch.setattr("backend.ingestion.pdf_fetcher._first_pages_glyph_text", lambda path: pages[served[-1]])
    with patch(
        "backend.ingestion.pdf_fetcher._discover_candidates", new_callable=AsyncMock,
        return_value=CandidateDiscovery(candidates=[PdfUrlCandidate(url="https://b.example/y.pdf", source="S1")]),
    ), patch("backend.ingestion.pdf_fetcher.httpx.AsyncClient", return_value=FakeClient()), patch(
        "backend.ingestion.pdf_fetcher._stream_download", new_callable=AsyncMock, side_effect=stream_side_effect,
    ), patch(
        "backend.ingestion.pdf_fetcher._crossref_title", new_callable=AsyncMock,
        return_value="Mitochondrial metabolism sustains CD8+ T cell migration",
    ):
        assert (await fetch_pdf_for_doi_result("10.1234/wrong", dest_dir=tmp_path)).path == dest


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
