from __future__ import annotations

import logging
from pathlib import Path

import httpx

import backend.config

logger = logging.getLogger(__name__)

MIN_PDF_SIZE = 50_000  # 50 KB minimum for a valid PDF
MAX_PDF_DOWNLOAD_BYTES = 100 * 1024 * 1024  # 100 MB cap for PDF downloads


def is_valid_pdf_bytes(content: bytes) -> bool:
    """Check that downloaded content looks like a real PDF."""
    return len(content) >= MIN_PDF_SIZE and content[:5] == b"%PDF-"


def is_valid_pdf_file(path: Path) -> bool:
    """Check that a file on disk is a valid PDF."""
    if not path.exists():
        return False
    if path.stat().st_size < MIN_PDF_SIZE:
        return False
    with open(path, "rb") as f:
        return f.read(5) == b"%PDF-"


async def _try_unpaywall(doi: str, client: httpx.AsyncClient) -> str | None:
    """Try Unpaywall API for open-access PDF URL."""
    email = backend.config.settings.crossref_email or "skalalab@wisc.edu"
    try:
        resp = await client.get(
            f"https://api.unpaywall.org/v2/{doi}",
            params={"email": email},
        )
        if resp.status_code != 200:
            logger.info("Unpaywall returned %d for %s", resp.status_code, doi)
            return None
        data = resp.json()
        best = data.get("best_oa_location") or {}
        if best.get("url_for_pdf"):
            return best["url_for_pdf"]
        for loc in data.get("oa_locations", []):
            if loc.get("url_for_pdf"):
                return loc["url_for_pdf"]
    except Exception as e:
        logger.warning("Unpaywall error for %s: %s", doi, e)
    return None


async def _try_semantic_scholar(doi: str, client: httpx.AsyncClient) -> str | None:
    """Try Semantic Scholar API for open-access PDF URL."""
    try:
        resp = await client.get(
            f"https://api.semanticscholar.org/graph/v1/paper/DOI:{doi}",
            params={"fields": "openAccessPdf,isOpenAccess"},
        )
        if resp.status_code == 200:
            oa = resp.json().get("openAccessPdf")
            if oa and oa.get("url"):
                return oa["url"]
    except Exception as e:
        logger.warning("Semantic Scholar error for %s: %s", doi, e)
    return None


async def _try_openalex(doi: str, client: httpx.AsyncClient) -> str | None:
    """Try OpenAlex API for open-access PDF URL."""
    try:
        resp = await client.get(
            f"https://api.openalex.org/works/doi:{doi}",
            headers={"User-Agent": "SkalaLabVault/1.0 (mailto:skalalab@wisc.edu)"},
        )
        if resp.status_code == 200:
            data = resp.json()
            best = data.get("best_oa_location") or {}
            if best.get("pdf_url"):
                return best["pdf_url"]
            for loc in data.get("locations", []):
                if loc.get("pdf_url"):
                    return loc["pdf_url"]
    except Exception as e:
        logger.warning("OpenAlex error for %s: %s", doi, e)
    return None


async def _try_europepmc(doi: str, client: httpx.AsyncClient) -> str | None:
    """Try Europe PMC for open-access PDF URL."""
    try:
        resp = await client.get(
            "https://www.ebi.ac.uk/europepmc/webservices/rest/search",
            params={"query": f"DOI:{doi}", "format": "json", "resultType": "core"},
        )
        if resp.status_code == 200:
            results = resp.json().get("resultList", {}).get("result", [])
            for r in results:
                pmcid = r.get("pmcid")
                if pmcid:
                    return f"https://europepmc.org/backend/ptpmcrender.fcgi?accid={pmcid}&blobtype=pdf"
    except Exception as e:
        logger.warning("Europe PMC error for %s: %s", doi, e)
    return None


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
        )
        if resp.status_code != 200:
            return None

        data = resp.json()
        for linkset in data.get("linksets", []):
            for linksetdb in linkset.get("linksetdbs", []):
                if linksetdb.get("dbto") == "pmc":
                    links = linksetdb.get("links", [])
                    if links:
                        pmc_id = links[0]
                        return f"https://europepmc.org/backend/ptpmcrender.fcgi?accid=PMC{pmc_id}&blobtype=pdf"
    except Exception as e:
        logger.warning("PMC-via-PMID error for PMID %s: %s", pmid, e)
    return None


async def fetch_pdf_for_doi(
    doi: str, dest_dir: Path | None = None, pmid: str | None = None,
) -> Path | None:
    """Try multiple OA sources to download a PDF for a DOI.

    Sources tried in order: Unpaywall, Semantic Scholar, OpenAlex, Europe PMC.
    If *pmid* is provided, PMC-via-PMID is tried as a 5th fallback.
    """
    if dest_dir is None:
        dest_dir = backend.config.settings.raw_dir

    dest = dest_dir / f"{doi.replace('/', '_')}.pdf"
    if dest.exists() and is_valid_pdf_file(dest):
        logger.info("PDF already cached: %s", dest.name)
        return dest

    dest_dir.mkdir(parents=True, exist_ok=True)

    sources: list[tuple[str, str | None]] = [
        ("Unpaywall", None),
        ("Semantic Scholar", None),
        ("OpenAlex", None),
        ("Europe PMC", None),
    ]
    source_fns = {
        "Unpaywall": _try_unpaywall,
        "Semantic Scholar": _try_semantic_scholar,
        "OpenAlex": _try_openalex,
        "Europe PMC": _try_europepmc,
    }

    async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
        for source_name in ("Unpaywall", "Semantic Scholar", "OpenAlex", "Europe PMC"):
            source_fn = source_fns[source_name]
            pdf_url = await source_fn(doi, client)
            if not pdf_url:
                logger.info("%s: no PDF URL for %s", source_name, doi)
                continue
            logger.info("%s: found URL %s", source_name, pdf_url[:120])
            result = await _stream_download(client, pdf_url, dest, source_name)
            if result:
                return result

        # 5th fallback: PMC via PMID
        if pmid:
            pdf_url = await _try_pmc_via_pmid(pmid, client)
            if pdf_url:
                logger.info("PMC-via-PMID: found URL %s", pdf_url[:120])
                result = await _stream_download(client, pdf_url, dest, "PMC-via-PMID")
                if result:
                    return result
            else:
                logger.info("PMC-via-PMID: no PMC ID found for PMID %s", pmid)
    return None


async def _stream_download(
    client: httpx.AsyncClient, url: str, dest: Path, source_name: str,
) -> Path | None:
    """Download a PDF via streaming with a size cap.

    Returns the destination path on success, or None if the download fails,
    exceeds the size cap, or doesn't look like a valid PDF.
    """
    try:
        # Check Content-Length header for early rejection
        async with client.stream("GET", url) as resp:
            if resp.status_code != 200:
                logger.info("%s: HTTP %d for %s", source_name, resp.status_code, url[:80])
                return None
            content_length = resp.headers.get("content-length")
            if content_length and int(content_length) > MAX_PDF_DOWNLOAD_BYTES:
                logger.warning("%s: Content-Length %s exceeds %d byte cap", source_name, content_length, MAX_PDF_DOWNLOAD_BYTES)
                return None

            tmp = dest.with_suffix(".tmp")
            size = 0
            try:
                with open(tmp, "wb") as f:
                    async for chunk in resp.aiter_bytes(chunk_size=64 * 1024):
                        size += len(chunk)
                        if size > MAX_PDF_DOWNLOAD_BYTES:
                            logger.warning("%s: download exceeded %d byte cap at %d bytes", source_name, MAX_PDF_DOWNLOAD_BYTES, size)
                            f.close()
                            tmp.unlink(missing_ok=True)
                            return None
                        f.write(chunk)
            except Exception:
                tmp.unlink(missing_ok=True)
                raise

            if is_valid_pdf_file(tmp):
                tmp.rename(dest)
                logger.info("Downloaded PDF via %s: %s (%d bytes)", source_name, dest.name, size)
                return dest

            logger.info("%s: invalid PDF response (size=%d)", source_name, size)
            tmp.unlink(missing_ok=True)
            return None
    except Exception as e:
        logger.warning("%s: download failed for %s: %s", source_name, url[:80], e)
        return None
