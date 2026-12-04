from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from html import unescape
from pathlib import Path
from urllib.parse import urljoin, urlparse

import httpx

import backend.config

logger = logging.getLogger(__name__)

MIN_PDF_SIZE = 50_000  # 50 KB minimum for a valid PDF
MAX_PDF_DOWNLOAD_BYTES = 100 * 1024 * 1024  # 100 MB cap for PDF downloads
HTML_PREVIEW_BYTES = 8 * 1024

CHALLENGE_PRONE_HOSTS = {
    "doi.org",
    "onlinelibrary.wiley.com",
    "link.springer.com",
    "link.springeropen.com",
    "pmc.ncbi.nlm.nih.gov",
    "www.ncbi.nlm.nih.gov",
    "www.nature.com",
    "nature.com",
    "www.sciencedirect.com",
    "sciencedirect.com",
    "journals.sagepub.com",
    "www.tandfonline.com",
}
REPOSITORY_HOST_HINTS = (
    "pmc.ncbi.nlm.nih.gov",
    "europepmc.org",
    "arxiv.org",
    "biorxiv.org",
    "medrxiv.org",
    "zenodo.org",
    "osf.io",
    "figshare.com",
    "core.ac.uk",
)
LANDING_META_NAMES = (
    "citation_pdf_url",
    "wkhealth_pdf_url",
    "pdf_url",
)
PDF_PATH_HINTS = (
    ".pdf",
    "/pdf",
    "pdfdirect",
    "blobtype=pdf",
    "downloadpdf",
    "download/pdf",
    "fullpdf",
    "article-pdf",
)
SUPPLEMENTARY_PDF_HINTS = (
    "/bin/mmc",
    "supplement",
    "supplementary",
    "supp-info",
    "suppinfo",
    "appendix",
)


@dataclass(frozen=True)
class PdfUrlCandidate:
    url: str
    source: str
    kind: str = "pdf"  # "pdf" | "landing"
    host_type: str = ""
    note: str = ""
    rank: int = 100


@dataclass
class CandidateDiscovery:
    candidates: list[PdfUrlCandidate] = field(default_factory=list)
    pmid: str | None = None
    pmcid: str | None = None


@dataclass
class DownloadResult:
    path: Path | None
    reason: str = ""
    blocked: bool = False


@dataclass
class FetchOutcome:
    path: Path | None
    attempts: list[str] = field(default_factory=list)


def is_valid_pdf_bytes(content: bytes) -> bool:
    """Check that downloaded content looks like a real PDF."""
    return len(content) >= MIN_PDF_SIZE and content.lstrip()[:5] == b"%PDF-"


def is_valid_pdf_file(path: Path) -> bool:
    """Check that a file on disk is a valid PDF."""
    if not path.exists():
        return False
    if path.stat().st_size < MIN_PDF_SIZE:
        return False
    with open(path, "rb") as f:
        return f.read(1024).lstrip()[:5] == b"%PDF-"


def _alnum(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", re.sub(r"<[^>]+>", "", text).lower())


def text_shows_paper(text: str, doi: str, title: str) -> bool:
    """Whether a PDF's first pages print the DOI, or at least half the title as one unbroken run.

    On the vault's PDFs, 145 of 146 correct ones pass. Misfiled ones (often papers on the same
    topic) reached at most 0.31 of the title.
    """
    text, title = _alnum(text), _alnum(title)
    if _alnum(doi) in text:
        return True
    run = SequenceMatcher(None, title, text, autojunk=False).find_longest_match(0, len(title), 0, len(text))
    return bool(title) and run.size >= len(title) / 2


def _first_pages_text(path: Path, pages: int = 2) -> str:
    import pypdfium2 as pdfium
    try:
        pdf = pdfium.PdfDocument(path)
    except Exception:
        return ""
    try:
        return " ".join(pdf[i].get_textpage().get_text_range() for i in range(min(pages, len(pdf))))
    finally:
        pdf.close()


def _first_pages_glyph_text(path: Path, pages: int = 2) -> str:
    """The same pages read by docling-parse: a PDF without a character map gives pypdfium2 only control
    codes, but its glyph codes ("/C70/C108") decode to text."""
    from docling_parse.pdf_parser import DoclingPdfParser

    from backend.ingestion.parser import decode_glyph_names
    try:
        doc = DoclingPdfParser(loglevel="fatal").load(path)
        last = min(pages, doc.number_of_pages())
        return decode_glyph_names(" ".join(c.text for n in range(1, last + 1) for c in doc.get_page(n).textline_cells))
    except Exception:
        return ""


async def _crossref_title(doi: str) -> str:
    from backend.ingestion.metadata import resolve_doi
    try:
        return (await resolve_doi(doi))["title"]
    except Exception as e:
        logger.warning("Crossref title lookup failed for %s: %s", doi, e)
        return ""


def _default_headers(*, accept: str) -> dict[str, str]:
    email = backend.config.settings.crossref_email
    if email:
        user_agent = f"SkalaLabVault/1.0 (mailto:{email})"
    else:
        user_agent = "SkalaLabVault/1.0"
    return {
        "User-Agent": user_agent,
        "Accept": accept,
    }


def _normalize_url(url: str | None) -> str | None:
    if not url:
        return None
    cleaned = url.strip().strip("<>")
    if not cleaned or not cleaned.startswith(("http://", "https://")):
        return None
    return cleaned


def _extract_numeric_id(value: str | None) -> str | None:
    if not value:
        return None
    match = re.search(r"(\d+)$", value)
    return match.group(1) if match else None


def _extract_pmcid(value: str | None) -> str | None:
    if not value:
        return None
    match = re.search(r"(PMC\d+)", value, re.IGNORECASE)
    if not match:
        return None
    return match.group(1).upper()


def _url_host(url: str) -> str:
    return urlparse(url).netloc.lower()


def _looks_like_pdf_url(url: str) -> bool:
    lower = url.lower()
    return any(hint in lower for hint in PDF_PATH_HINTS)


def _is_challenge_prone_host(host: str) -> bool:
    return any(host == blocked or host.endswith(f".{blocked}") for blocked in CHALLENGE_PRONE_HOSTS)


def _is_supplementary_pdf_url(url: str) -> bool:
    lower = url.lower()
    return lower.endswith(".pdf") and any(hint in lower for hint in SUPPLEMENTARY_PDF_HINTS)


def _is_repository_candidate(candidate: PdfUrlCandidate) -> bool:
    if candidate.host_type == "repository":
        return True
    host = _url_host(candidate.url)
    return any(hint in host for hint in REPOSITORY_HOST_HINTS)


def _candidate_sort_key(candidate: PdfUrlCandidate) -> tuple[int, int, int, int, str]:
    return (
        0 if _is_repository_candidate(candidate) else 1,
        1 if _is_challenge_prone_host(_url_host(candidate.url)) else 0,
        0 if candidate.kind == "pdf" else 1,
        1 if _is_supplementary_pdf_url(candidate.url) else 0,
        candidate.rank,
        candidate.url,
    )


def _merge_discovery(target: CandidateDiscovery, other: CandidateDiscovery) -> None:
    target.candidates.extend(other.candidates)
    if not target.pmid and other.pmid:
        target.pmid = other.pmid
    if not target.pmcid and other.pmcid:
        target.pmcid = other.pmcid


def _dedupe_candidates(candidates: list[PdfUrlCandidate]) -> list[PdfUrlCandidate]:
    seen: dict[tuple[str, str], PdfUrlCandidate] = {}
    for candidate in sorted(candidates, key=_candidate_sort_key):
        key = (_normalize_url(candidate.url) or candidate.url, candidate.kind)
        if key not in seen:
            seen[key] = candidate
    return list(seen.values())


def _pmc_pdf_url(pmcid: str) -> str:
    return f"https://europepmc.org/backend/ptpmcrender.fcgi?accid={pmcid}&blobtype=pdf"


async def _collect_unpaywall_candidates(doi: str, client: httpx.AsyncClient) -> CandidateDiscovery:
    bundle = CandidateDiscovery()
    email = backend.config.settings.crossref_email or "skalalab@wisc.edu"
    try:
        resp = await client.get(
            f"https://api.unpaywall.org/v2/{doi}",
            params={"email": email},
            headers=_default_headers(accept="application/json"),
        )
        if resp.status_code != 200:
            logger.info("Unpaywall returned %d for %s", resp.status_code, doi)
            return bundle
        data = resp.json()
        locations = []
        best = data.get("best_oa_location")
        if isinstance(best, dict):
            locations.append(best)
        locations.extend(loc for loc in data.get("oa_locations", []) if isinstance(loc, dict))
        for loc in locations:
            host_type = loc.get("host_type", "")
            pdf_url = _normalize_url(loc.get("url_for_pdf"))
            if pdf_url:
                bundle.candidates.append(
                    PdfUrlCandidate(
                        url=pdf_url,
                        source="Unpaywall",
                        kind="pdf",
                        host_type=host_type,
                        note=loc.get("license", ""),
                        rank=5 if host_type == "repository" else 30,
                    )
                )
            landing_url = _normalize_url(loc.get("url_for_landing_page") or loc.get("url"))
            if landing_url:
                bundle.candidates.append(
                    PdfUrlCandidate(
                        url=landing_url,
                        source="Unpaywall",
                        kind="landing",
                        host_type=host_type,
                        note=loc.get("license", ""),
                        rank=8 if host_type == "repository" else 35,
                    )
                )
    except Exception as e:
        logger.warning("Unpaywall error for %s: %s", doi, e)
    return bundle


async def _collect_semantic_scholar_candidates(doi: str, client: httpx.AsyncClient) -> CandidateDiscovery:
    bundle = CandidateDiscovery()
    try:
        resp = await client.get(
            f"https://api.semanticscholar.org/graph/v1/paper/DOI:{doi}",
            params={"fields": "openAccessPdf,isOpenAccess"},
            headers=_default_headers(accept="application/json"),
        )
        if resp.status_code == 200:
            oa = resp.json().get("openAccessPdf") or {}
            url = _normalize_url(oa.get("url"))
            if url:
                bundle.candidates.append(
                    PdfUrlCandidate(
                        url=url,
                        source="Semantic Scholar",
                        kind="pdf" if _looks_like_pdf_url(url) else "landing",
                        note=oa.get("status", ""),
                        rank=50,
                    )
                )
    except Exception as e:
        logger.warning("Semantic Scholar error for %s: %s", doi, e)
    return bundle


async def _collect_openalex_candidates(doi: str, client: httpx.AsyncClient) -> CandidateDiscovery:
    bundle = CandidateDiscovery()
    try:
        resp = await client.get(
            f"https://api.openalex.org/works/doi:{doi}",
            headers=_default_headers(accept="application/json"),
        )
        if resp.status_code != 200:
            return bundle
        data = resp.json()
        bundle.pmid = _extract_numeric_id((data.get("ids") or {}).get("pmid"))
        bundle.pmcid = _extract_pmcid((data.get("ids") or {}).get("pmcid"))

        locations: list[dict] = []
        for key in ("best_oa_location", "primary_location"):
            loc = data.get(key)
            if isinstance(loc, dict):
                locations.append(loc)
        locations.extend(loc for loc in data.get("locations", []) if isinstance(loc, dict))

        oa_url = _normalize_url((data.get("open_access") or {}).get("oa_url"))
        if oa_url:
            if _looks_like_pdf_url(oa_url):
                locations.append({"pdf_url": oa_url})
            else:
                locations.append({"landing_page_url": oa_url})

        for loc in locations:
            source_meta = loc.get("source") or {}
            source_type = source_meta.get("type", "")
            host_type = "repository" if source_type == "repository" else ""

            pdf_url = _normalize_url(loc.get("pdf_url"))
            if pdf_url:
                bundle.candidates.append(
                    PdfUrlCandidate(
                        url=pdf_url,
                        source="OpenAlex",
                        kind="pdf",
                        host_type=host_type,
                        note=source_meta.get("display_name", ""),
                        rank=10 if host_type == "repository" else 32,
                    )
                )
            landing_url = _normalize_url(
                loc.get("landing_page_url")
                or loc.get("url")
                or loc.get("url_for_landing_page")
            )
            if landing_url:
                bundle.candidates.append(
                    PdfUrlCandidate(
                        url=landing_url,
                        source="OpenAlex",
                        kind="landing",
                        host_type=host_type,
                        note=source_meta.get("display_name", ""),
                        rank=15 if host_type == "repository" else 36,
                    )
                )
    except Exception as e:
        logger.warning("OpenAlex error for %s: %s", doi, e)
    return bundle


async def _collect_europepmc_candidates(doi: str, client: httpx.AsyncClient) -> CandidateDiscovery:
    bundle = CandidateDiscovery()
    try:
        resp = await client.get(
            "https://www.ebi.ac.uk/europepmc/webservices/rest/search",
            params={"query": f"DOI:{doi}", "format": "json", "resultType": "core"},
            headers=_default_headers(accept="application/json"),
        )
        if resp.status_code != 200:
            return bundle
        results = resp.json().get("resultList", {}).get("result", [])
        for result in results:
            bundle.pmid = bundle.pmid or _extract_numeric_id(result.get("pmid"))
            bundle.pmcid = bundle.pmcid or _extract_pmcid(result.get("pmcid"))
            pmcid = _extract_pmcid(result.get("pmcid"))
            if pmcid:
                bundle.candidates.append(
                    PdfUrlCandidate(
                        url=_pmc_pdf_url(pmcid),
                        source="Europe PMC",
                        kind="pdf",
                        host_type="repository",
                        rank=0,
                    )
                )
    except Exception as e:
        logger.warning("Europe PMC error for %s: %s", doi, e)
    return bundle


async def _collect_crossref_candidates(doi: str, client: httpx.AsyncClient) -> CandidateDiscovery:
    bundle = CandidateDiscovery()
    try:
        resp = await client.get(
            f"https://api.crossref.org/works/{doi}",
            headers=_default_headers(accept="application/json"),
        )
        if resp.status_code != 200:
            logger.info("Crossref returned %d for %s", resp.status_code, doi)
            return bundle
        message = resp.json().get("message", {})
        for link in message.get("link", []):
            url = _normalize_url(link.get("URL"))
            if not url:
                continue
            content_type = (link.get("content-type") or "").lower()
            kind = "pdf" if "pdf" in content_type or _looks_like_pdf_url(url) else "landing"
            bundle.candidates.append(
                PdfUrlCandidate(
                    url=url,
                    source="Crossref",
                    kind=kind,
                    host_type="publisher",
                    note=link.get("intended-application", ""),
                    rank=45 if kind == "pdf" else 60,
                )
            )
        primary_url = _normalize_url((message.get("resource") or {}).get("primary", {}).get("URL"))
        if primary_url:
            bundle.candidates.append(
                PdfUrlCandidate(
                    url=primary_url,
                    source="Crossref",
                    kind="landing",
                    host_type="publisher",
                    rank=55,
                )
            )
        doi_url = _normalize_url(message.get("URL"))
        if doi_url:
            bundle.candidates.append(
                PdfUrlCandidate(
                    url=doi_url,
                    source="Crossref",
                    kind="landing",
                    host_type="publisher",
                    rank=65,
                )
            )
    except Exception as e:
        logger.warning("Crossref error for %s: %s", doi, e)
    return bundle


async def _try_pmc_via_pmid(pmid: str, client: httpx.AsyncClient) -> str | None:
    """Try to get a PDF URL via PubMed Central using a PMID (elink → PMC ID → Europe PMC render)."""
    try:
        resp = await client.get(
            "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/elink.fcgi",
            params={
                "dbfrom": "pubmed",
                "db": "pmc",
                "id": pmid,
                "retmode": "json",
            },
            headers=_default_headers(accept="application/json"),
        )
        if resp.status_code != 200:
            return None

        data = resp.json()
        for linkset in data.get("linksets", []):
            for linksetdb in linkset.get("linksetdbs", []):
                if linksetdb.get("dbto") == "pmc":
                    links = linksetdb.get("links", [])
                    if links:
                        pmc_id = f"PMC{links[0]}"
                        return _pmc_pdf_url(pmc_id)
    except Exception as e:
        logger.warning("PMC-via-PMID error for PMID %s: %s", pmid, e)
    return None


def _extract_pdf_links_from_html(html: str, base_url: str) -> list[str]:
    urls: list[str] = []
    for meta_name in LANDING_META_NAMES:
        pattern = re.compile(
            rf"""<meta[^>]+(?:name|property)\s*=\s*["']{re.escape(meta_name)}["'][^>]+content\s*=\s*["']([^"']+)["']""",
            re.IGNORECASE,
        )
        for match in pattern.finditer(html):
            url = _normalize_url(urljoin(base_url, unescape(match.group(1))))
            if url:
                urls.append(url)
        reverse_pattern = re.compile(
            rf"""<meta[^>]+content\s*=\s*["']([^"']+)["'][^>]+(?:name|property)\s*=\s*["']{re.escape(meta_name)}["']""",
            re.IGNORECASE,
        )
        for match in reverse_pattern.finditer(html):
            url = _normalize_url(urljoin(base_url, unescape(match.group(1))))
            if url:
                urls.append(url)

    for match in re.finditer(r"""(?:href|data-pdf-url)\s*=\s*["']([^"']+)["']""", html, re.IGNORECASE):
        raw_url = unescape(match.group(1))
        url = _normalize_url(urljoin(base_url, raw_url))
        if url and _looks_like_pdf_url(url):
            urls.append(url)

    deduped = list(dict.fromkeys(urls))
    primary = [url for url in deduped if not _is_supplementary_pdf_url(url)]
    supplementary = [url for url in deduped if _is_supplementary_pdf_url(url)]
    return primary + supplementary


def _looks_like_html_response(content_type: str, preview: bytes) -> bool:
    lower = preview.lstrip().lower()
    return (
        "text/html" in content_type
        or "application/xhtml" in content_type
        or lower.startswith(b"<!doctype html")
        or lower.startswith(b"<html")
    )


def _looks_like_challenge_page(headers: httpx.Headers, preview: str) -> bool:
    lowered = preview.lower()
    return bool(
        headers.get("cf-mitigated")
        or "just a moment" in lowered
        or "enable javascript and cookies to continue" in lowered
        or "cf_chl_" in lowered
        or "challenge-platform" in lowered
        or "preparing to download" in lowered
        or "cloudpmc-viewer-pow" in lowered
        or "window.ncbi.pmc.pow.init" in lowered
        or "pow_challenge" in lowered
    )


async def _expand_landing_candidate(
    client: httpx.AsyncClient,
    candidate: PdfUrlCandidate,
) -> tuple[list[PdfUrlCandidate], str, bool]:
    try:
        resp = await client.get(
            candidate.url,
            headers=_default_headers(accept="text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"),
        )
        content_type = (resp.headers.get("content-type") or "").lower()
        preview = resp.text[:HTML_PREVIEW_BYTES]
        if resp.status_code != 200:
            blocked = resp.status_code in {401, 403, 429} and _is_challenge_prone_host(_url_host(str(resp.url)))
            return [], f"landing HTTP {resp.status_code}", blocked
        if _looks_like_html_response(content_type, resp.content[:HTML_PREVIEW_BYTES]):
            blocked = _looks_like_challenge_page(resp.headers, preview)
            pdf_links = _extract_pdf_links_from_html(resp.text, str(resp.url))
            if pdf_links:
                return [
                    PdfUrlCandidate(
                        url=link,
                        source=f"{candidate.source} landing",
                        kind="pdf" if _looks_like_pdf_url(link) else "landing",
                        host_type=candidate.host_type,
                        rank=max(candidate.rank - 5, 0),
                    )
                    for link in pdf_links
                ], "", blocked
            return [], "landing page had no extractable PDF link", blocked
        if "pdf" in content_type or resp.content.lstrip()[:5] == b"%PDF-":
            return [
                PdfUrlCandidate(
                    url=str(resp.url),
                    source=f"{candidate.source} landing",
                    kind="pdf",
                    host_type=candidate.host_type,
                    rank=max(candidate.rank - 5, 0),
                )
            ], "", False
        return [], f"landing returned content-type {content_type or 'unknown'}", False
    except Exception as e:
        return [], f"landing fetch failed: {e}", False


def _write_pdf_bytes(dest: Path, content: bytes) -> Path | None:
    if len(content) > MAX_PDF_DOWNLOAD_BYTES:
        return None
    tmp = dest.with_suffix(".tmp")
    tmp.write_bytes(content)
    if is_valid_pdf_file(tmp):
        tmp.replace(dest)
        return dest
    tmp.unlink(missing_ok=True)
    return None


async def _stream_download(
    client: httpx.AsyncClient,
    url: str,
    dest: Path,
    source_name: str,
) -> DownloadResult:
    """Download a PDF via streaming with a size cap."""
    host = _url_host(url)
    try:
        async with client.stream(
            "GET",
            url,
            headers=_default_headers(accept="application/pdf,application/octet-stream;q=0.9,text/html;q=0.8,*/*;q=0.5"),
        ) as resp:
            if resp.status_code != 200:
                blocked = resp.status_code in {401, 403, 429} and _is_challenge_prone_host(host)
                logger.info("%s: HTTP %d for %s", source_name, resp.status_code, url[:80])
                return DownloadResult(None, f"HTTP {resp.status_code}", blocked=blocked)

            content_length = resp.headers.get("content-length")
            if content_length and int(content_length) > MAX_PDF_DOWNLOAD_BYTES:
                logger.warning(
                    "%s: Content-Length %s exceeds %d byte cap",
                    source_name,
                    content_length,
                    MAX_PDF_DOWNLOAD_BYTES,
                )
                return DownloadResult(None, "response exceeded size cap")

            content_type = (resp.headers.get("content-type") or "").lower()
            tmp = dest.with_suffix(".tmp")
            size = 0
            saw_first_chunk = False

            try:
                with open(tmp, "wb") as f:
                    async for chunk in resp.aiter_bytes(chunk_size=64 * 1024):
                        if not saw_first_chunk:
                            preview_bytes = chunk[:HTML_PREVIEW_BYTES]
                            if _looks_like_html_response(content_type, preview_bytes):
                                preview = preview_bytes.decode("utf-8", errors="ignore")
                                blocked = _looks_like_challenge_page(resp.headers, preview)
                                tmp.unlink(missing_ok=True)
                                return DownloadResult(
                                    None,
                                    "publisher challenge page" if blocked else "HTML response instead of PDF",
                                    blocked=blocked,
                                )
                            saw_first_chunk = True

                        size += len(chunk)
                        if size > MAX_PDF_DOWNLOAD_BYTES:
                            logger.warning(
                                "%s: download exceeded %d byte cap at %d bytes",
                                source_name,
                                MAX_PDF_DOWNLOAD_BYTES,
                                size,
                            )
                            f.close()
                            tmp.unlink(missing_ok=True)
                            return DownloadResult(None, "download exceeded size cap")
                        f.write(chunk)
            except Exception:
                tmp.unlink(missing_ok=True)
                raise

            if is_valid_pdf_file(tmp):
                tmp.rename(dest)
                logger.info("Downloaded PDF via %s: %s (%d bytes)", source_name, dest.name, size)
                return DownloadResult(dest)

            logger.info("%s: invalid PDF response (size=%d)", source_name, size)
            tmp.unlink(missing_ok=True)
            return DownloadResult(None, "response did not validate as a PDF")
    except Exception as e:
        logger.warning("%s: download failed for %s: %s", source_name, url[:80], e)
        return DownloadResult(None, f"download failed: {e}")


async def _try_playwright_download(
    candidates: list[PdfUrlCandidate],
    dest: Path,
) -> DownloadResult:
    settings = backend.config.settings
    if not settings.enable_browser_pdf_fallback:
        return DownloadResult(None, "browser fallback disabled")

    try:
        from playwright.async_api import Error as PlaywrightError
        from playwright.async_api import TimeoutError as PlaywrightTimeoutError
        from playwright.async_api import async_playwright
    except ImportError:
        return DownloadResult(None, "Playwright is not installed")

    async def _save_download_file(download) -> Path | None:
        tmp = dest.with_suffix(".tmp")
        try:
            await download.save_as(str(tmp))
        except Exception:
            tmp.unlink(missing_ok=True)
            return None
        if is_valid_pdf_file(tmp):
            tmp.replace(dest)
            return dest
        tmp.unlink(missing_ok=True)
        return None

    async def _goto_or_capture_download(page, url: str) -> tuple[object | None, DownloadResult | None]:
        response = None
        if _looks_like_pdf_url(url):
            try:
                async with page.expect_download(
                    timeout=min(settings.browser_pdf_fallback_timeout_ms, 5000)
                ) as download_info:
                    try:
                        response = await page.goto(
                            url,
                            wait_until="domcontentloaded",
                            timeout=settings.browser_pdf_fallback_timeout_ms,
                        )
                    except PlaywrightError as e:
                        if "Download is starting" not in str(e):
                            raise
                download = await download_info.value
                saved = await _save_download_file(download)
                if saved:
                    logger.info("Downloaded PDF via Playwright download event: %s", url[:120])
                    return response, DownloadResult(saved)
                return response, DownloadResult(None, "browser download did not validate as a PDF")
            except PlaywrightTimeoutError:
                pass

        response = await page.goto(
            url,
            wait_until="domcontentloaded",
            timeout=settings.browser_pdf_fallback_timeout_ms,
        )
        return response, None

    try:
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(headless=True)
            context = await browser.new_context(accept_downloads=True)
            try:
                for candidate in candidates:
                    page = await context.new_page()
                    try:
                        settle_ms = min(settings.browser_pdf_fallback_timeout_ms, 5000)
                        response, download_result = await _goto_or_capture_download(page, candidate.url)
                        if download_result and download_result.path:
                            return download_result
                        await page.wait_for_timeout(settle_ms)
                        if response:
                            content_type = (response.headers.get("content-type") or "").lower()
                            if "pdf" in content_type:
                                body = await response.body()
                                saved = _write_pdf_bytes(dest, body)
                                if saved:
                                    logger.info("Downloaded PDF via Playwright: %s", candidate.url[:120])
                                    return DownloadResult(saved)

                        html = await page.content()
                        if _looks_like_challenge_page(httpx.Headers(), html[:HTML_PREVIEW_BYTES]):
                            try:
                                await page.reload(
                                    wait_until="domcontentloaded",
                                    timeout=settings.browser_pdf_fallback_timeout_ms,
                                )
                                await page.wait_for_timeout(settle_ms)
                            except PlaywrightError:
                                pass
                            html = await page.content()
                        if _looks_like_challenge_page(httpx.Headers(), html[:HTML_PREVIEW_BYTES]):
                            continue

                        pdf_links = _extract_pdf_links_from_html(html, page.url)
                        if not pdf_links and _looks_like_pdf_url(page.url):
                            pdf_links = [page.url]
                        for pdf_url in pdf_links:
                            pdf_response, download_result = await _goto_or_capture_download(page, pdf_url)
                            if download_result and download_result.path:
                                return download_result
                            if not pdf_response:
                                continue
                            await page.wait_for_timeout(settle_ms)
                            content_type = (pdf_response.headers.get("content-type") or "").lower()
                            if "pdf" not in content_type:
                                continue
                            body = await pdf_response.body()
                            saved = _write_pdf_bytes(dest, body)
                            if saved:
                                logger.info("Downloaded PDF via Playwright landing fallback: %s", pdf_url[:120])
                                return DownloadResult(saved)
                    except PlaywrightError as e:
                        logger.info("Playwright candidate failed for %s: %s", candidate.url[:120], e)
                        continue
                    finally:
                        await page.close()
            finally:
                await context.close()
                await browser.close()
    except PlaywrightError as e:
        logger.warning("Playwright PDF fallback failed: %s", e)
        return DownloadResult(None, f"Playwright failed: {e}")
    except Exception as e:
        logger.warning("Playwright PDF fallback failed: %s", e)
        return DownloadResult(None, f"Playwright failed: {e}")

    return DownloadResult(None, "Playwright could not obtain a PDF")


async def _discover_candidates(doi: str, client: httpx.AsyncClient) -> CandidateDiscovery:
    bundle = CandidateDiscovery()
    results = await asyncio.gather(
        _collect_unpaywall_candidates(doi, client),
        _collect_openalex_candidates(doi, client),
        _collect_semantic_scholar_candidates(doi, client),
        _collect_crossref_candidates(doi, client),
        _collect_europepmc_candidates(doi, client),
        return_exceptions=True,
    )
    for result in results:
        if isinstance(result, CandidateDiscovery):
            _merge_discovery(bundle, result)
        elif isinstance(result, Exception):
            logger.warning("Discovery collector failed: %s", result)

    if bundle.pmcid:
        bundle.candidates.append(
            PdfUrlCandidate(
                url=_pmc_pdf_url(bundle.pmcid),
                source="PMC",
                kind="pdf",
                host_type="repository",
                rank=0,
            )
        )

    bundle.candidates = _dedupe_candidates(bundle.candidates)
    return bundle


async def fetch_pdf_for_doi_result(
    doi: str,
    dest_dir: Path | None = None,
    pmid: str | None = None,
    pmcid: str | None = None,
) -> FetchOutcome:
    """Try multiple OA sources, landing pages, and optional browser fallback."""
    if dest_dir is None:
        dest_dir = backend.config.settings.raw_dir

    dest = dest_dir / f"{doi.replace('/', '_')}.pdf"
    if dest.exists() and is_valid_pdf_file(dest):
        logger.info("PDF already cached: %s", dest.name)
        return FetchOutcome(dest)

    dest_dir.mkdir(parents=True, exist_ok=True)

    browser_candidates: list[PdfUrlCandidate] = []
    attempts: list[str] = []
    title: list[str] = []  # looked up once, only when a download does not print the DOI

    async def is_this_paper(result: DownloadResult, source: str) -> bool:
        """Keep a fresh download only if it is this paper: sources do serve other papers' PDFs."""
        if not result.path:
            return False
        text = _first_pages_text(result.path)
        if _alnum(doi) in _alnum(text):
            return True
        if not title:
            title.append(await _crossref_title(doi))
        if not title[0] or text_shows_paper(text, doi, title[0]):  # no title: nothing to check against
            return True
        if text_shows_paper(_first_pages_glyph_text(result.path), doi, title[0]):
            return True
        result.path.unlink(missing_ok=True)
        logger.warning("%s: PDF for %s is another paper (no DOI or title on its first pages)", source, doi)
        result.path, result.reason = None, "PDF is another paper"  # each caller records the reason
        return False

    async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
        # Fast path: doi.org content negotiation — many OA publishers
        # serve the PDF directly when asked with Accept: application/pdf
        doi_pdf_result = await _stream_download(
            client,
            f"https://doi.org/{doi}",
            dest,
            "doi.org content-negotiation",
        )
        if await is_this_paper(doi_pdf_result, "doi.org content-negotiation"):
            return FetchOutcome(doi_pdf_result.path, attempts=attempts)
        if doi_pdf_result.reason:
            attempts.append(f"doi.org content-negotiation: {doi_pdf_result.reason}")

        discovery = await _discover_candidates(doi, client)
        pmid = pmid or discovery.pmid
        pmcid = pmcid or discovery.pmcid

        queue = sorted(discovery.candidates, key=_candidate_sort_key)
        seen_queue: set[tuple[str, str]] = {(candidate.url, candidate.kind) for candidate in queue}

        while queue:
            candidate = queue.pop(0)
            if candidate.kind == "landing":
                expanded, reason, blocked = await _expand_landing_candidate(client, candidate)
                if reason:
                    attempts.append(f"{candidate.source} landing {candidate.url}: {reason}")
                if blocked or _is_challenge_prone_host(_url_host(candidate.url)):
                    browser_candidates.append(candidate)
                for new_candidate in reversed(sorted(_dedupe_candidates(expanded), key=_candidate_sort_key)):
                    key = (new_candidate.url, new_candidate.kind)
                    if key not in seen_queue:
                        seen_queue.add(key)
                        queue.insert(0, new_candidate)
                continue

            result = await _stream_download(client, candidate.url, dest, candidate.source)
            if await is_this_paper(result, candidate.source):
                return FetchOutcome(result.path, attempts=attempts)
            attempts.append(f"{candidate.source} {candidate.url}: {result.reason}")
            if result.blocked or _is_challenge_prone_host(_url_host(candidate.url)):
                browser_candidates.append(candidate)

        if pmcid:
            pmc_candidate = PdfUrlCandidate(
                url=_pmc_pdf_url(pmcid),
                source="PMC",
                kind="pdf",
                host_type="repository",
                rank=0,
            )
            result = await _stream_download(client, pmc_candidate.url, dest, pmc_candidate.source)
            if await is_this_paper(result, pmc_candidate.source):
                return FetchOutcome(result.path, attempts=attempts)
            attempts.append(f"PMC {pmc_candidate.url}: {result.reason}")
            if result.blocked:
                browser_candidates.append(pmc_candidate)

        if pmid:
            pmc_url = await _try_pmc_via_pmid(pmid, client)
            if pmc_url:
                result = await _stream_download(client, pmc_url, dest, "PMC-via-PMID")
                if await is_this_paper(result, "PMC-via-PMID"):
                    return FetchOutcome(result.path, attempts=attempts)
                attempts.append(f"PMC-via-PMID {pmc_url}: {result.reason}")
                if result.blocked:
                    browser_candidates.append(
                        PdfUrlCandidate(
                            url=pmc_url,
                            source="PMC-via-PMID",
                            kind="pdf",
                            host_type="repository",
                            rank=0,
                        )
                    )

    browser_candidates = _dedupe_candidates(browser_candidates)
    if browser_candidates:
        browser_result = await _try_playwright_download(
            sorted(browser_candidates, key=_candidate_sort_key),
            dest,
        )
        if await is_this_paper(browser_result, "Playwright"):
            return FetchOutcome(browser_result.path, attempts=attempts)
        if browser_result.reason:
            attempts.append(f"Playwright fallback: {browser_result.reason}")

    if attempts:
        logger.info("PDF fetch failed for %s after attempts: %s", doi, " | ".join(attempts))
    return FetchOutcome(None, attempts=attempts)


async def fetch_pdf_for_doi(
    doi: str,
    dest_dir: Path | None = None,
    pmid: str | None = None,
    pmcid: str | None = None,
) -> Path | None:
    """Backwards-compatible wrapper that returns only the downloaded path."""
    result = await fetch_pdf_for_doi_result(doi, dest_dir=dest_dir, pmid=pmid, pmcid=pmcid)
    return result.path
