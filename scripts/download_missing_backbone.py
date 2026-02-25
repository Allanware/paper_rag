#!/usr/bin/env python3
"""Try multiple OA sources to download the 9 backbone papers that failed Unpaywall.

Sources tried in order:
1. Semantic Scholar API (often has direct PDF links)
2. PubMed Central (via Europe PMC)
3. Direct publisher URLs (some old journals are now fully OA)
4. OpenAlex API (another OA discovery service)
"""
from __future__ import annotations

import asyncio
import json
import logging
import sys
from pathlib import Path

import httpx

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

MIN_PDF_SIZE = 50_000  # Lower threshold for older papers
BACKBONE_DIR = Path(__file__).resolve().parent.parent / "data" / "raw" / "backbone"
SKALA_JSON = Path(__file__).resolve().parent / "skala_papers.json"


def _pdf_path_for_doi(doi: str) -> Path:
    safe_name = doi.replace("/", "_").replace("\\", "_")
    return BACKBONE_DIR / f"{safe_name}.pdf"


def _is_valid_pdf(path: Path) -> bool:
    if not path.exists():
        return False
    if path.stat().st_size < MIN_PDF_SIZE:
        return False
    with open(path, "rb") as f:
        return f.read(5) == b"%PDF-"


async def try_semantic_scholar(doi: str, client: httpx.AsyncClient) -> str | None:
    """Query Semantic Scholar for open access PDF URL."""
    try:
        resp = await client.get(
            f"https://api.semanticscholar.org/graph/v1/paper/DOI:{doi}",
            params={"fields": "openAccessPdf,isOpenAccess"},
        )
        if resp.status_code == 200:
            data = resp.json()
            oa = data.get("openAccessPdf")
            if oa and oa.get("url"):
                return oa["url"]
    except Exception as e:
        logger.debug("  S2 error: %s", e)
    return None


async def try_openalex(doi: str, client: httpx.AsyncClient) -> str | None:
    """Query OpenAlex for OA PDF URL."""
    try:
        resp = await client.get(
            f"https://api.openalex.org/works/doi:{doi}",
            headers={"User-Agent": "SkalaLabAnalysis/1.0 (mailto:skalalab@wisc.edu)"},
        )
        if resp.status_code == 200:
            data = resp.json()
            # Check best_oa_location
            best_oa = data.get("best_oa_location") or {}
            pdf_url = best_oa.get("pdf_url")
            if pdf_url:
                return pdf_url
            # Check all locations
            for loc in data.get("locations", []):
                if loc.get("pdf_url"):
                    return loc["pdf_url"]
    except Exception as e:
        logger.debug("  OpenAlex error: %s", e)
    return None


async def try_europepmc_by_doi(doi: str, client: httpx.AsyncClient) -> str | None:
    """Search Europe PMC by DOI for a free full text PDF."""
    try:
        resp = await client.get(
            "https://www.ebi.ac.uk/europepmc/webservices/rest/search",
            params={"query": f"DOI:{doi}", "format": "json", "resultType": "core"},
        )
        if resp.status_code == 200:
            data = resp.json()
            results = data.get("resultList", {}).get("result", [])
            for r in results:
                pmcid = r.get("pmcid")
                if pmcid:
                    return f"https://europepmc.org/backend/ptpmcrender.fcgi?accid={pmcid}&blobtype=pdf"
    except Exception as e:
        logger.debug("  EuropePMC error: %s", e)
    return None


# Direct publisher URLs known to work for specific old papers
DIRECT_URLS: dict[str, str] = {
    # J Biol Chem papers pre-2021 are OA on the publisher site
    "10.1016/s0021-9258(17)30079-0": "https://www.jbc.org/article/S0021-9258(17)30079-0/pdf",
    "10.1016/s0021-9258(19)70779-0": "https://www.jbc.org/article/S0021-9258(19)70779-0/pdf",
    # JMASM is OA
    "10.22237/jmasm/1257035100": "https://digitalcommons.wayne.edu/cgi/viewcontent.cgi?article=1251&context=jmasm",
}


async def try_direct_url(doi: str, client: httpx.AsyncClient) -> str | None:
    """Try known direct PDF URLs."""
    return DIRECT_URLS.get(doi)


async def download_pdf(url: str, dest: Path, client: httpx.AsyncClient) -> bool:
    """Download a PDF from a URL, validate it."""
    try:
        resp = await client.get(url, follow_redirects=True, timeout=60)
        if resp.status_code == 200 and len(resp.content) >= MIN_PDF_SIZE and resp.content[:5] == b"%PDF-":
            dest.write_bytes(resp.content)
            logger.info("    Downloaded: %s (%d bytes)", dest.name, len(resp.content))
            return True
        else:
            logger.info("    Invalid response: status=%d, size=%d, magic=%s",
                       resp.status_code, len(resp.content), resp.content[:5])
    except Exception as e:
        logger.warning("    Download failed: %s", e)
    return False


async def main():
    with open(SKALA_JSON) as f:
        all_papers = json.load(f)

    failed = [p for p in all_papers if p.get("source") == "backbone" and not p.get("pdf_downloaded")]
    logger.info("Attempting to find OA for %d papers", len(failed))

    BACKBONE_DIR.mkdir(parents=True, exist_ok=True)
    results = {}

    async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
        for i, paper in enumerate(failed, 1):
            doi = paper["doi"]
            dest = _pdf_path_for_doi(doi)
            logger.info("[%d/%d] %s", i, len(failed), paper["title"][:70])
            logger.info("  DOI: %s", doi)

            if _is_valid_pdf(dest):
                logger.info("  Already downloaded!")
                results[doi] = True
                continue

            sources = [
                ("Direct URL", try_direct_url),
                ("Semantic Scholar", try_semantic_scholar),
                ("OpenAlex", try_openalex),
                ("Europe PMC", try_europepmc_by_doi),
            ]

            downloaded = False
            for source_name, source_fn in sources:
                logger.info("  Trying %s...", source_name)
                pdf_url = await source_fn(doi, client)
                if pdf_url:
                    logger.info("    Found URL: %s", pdf_url[:100])
                    if await download_pdf(pdf_url, dest, client):
                        downloaded = True
                        results[doi] = True
                        break
                    else:
                        logger.info("    URL didn't yield valid PDF")
                else:
                    logger.info("    No URL found")
                await asyncio.sleep(0.3)

            if not downloaded:
                results[doi] = False
                logger.warning("  FAILED: No OA source found for %s", doi)

            await asyncio.sleep(0.5)

    # Update skala_papers.json
    updated = 0
    for p in all_papers:
        if p.get("source") == "backbone" and p["doi"] in results:
            if results[p["doi"]]:
                p["pdf_downloaded"] = True
                updated += 1

    with open(SKALA_JSON, "w") as f:
        json.dump(all_papers, f, indent=2, ensure_ascii=False)

    logger.info("")
    logger.info("=" * 60)
    logger.info("SUMMARY")
    logger.info("=" * 60)
    succeeded = sum(1 for v in results.values() if v)
    still_failed = sum(1 for v in results.values() if not v)
    logger.info("Newly downloaded:  %d", succeeded)
    logger.info("Still missing:     %d", still_failed)
    logger.info("JSON updated:      %d entries", updated)

    if still_failed:
        logger.info("")
        logger.info("Papers still missing:")
        for p in failed:
            if not results.get(p["doi"]):
                logger.info("  - [%dx] %s", p["times_cited_by_skala_papers"], p["title"][:70])


if __name__ == "__main__":
    asyncio.run(main())
