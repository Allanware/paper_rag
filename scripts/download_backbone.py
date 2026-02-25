#!/usr/bin/env python3
"""Download backbone papers (5+ citations, no books) and integrate into skala_papers.json.

Reuses the same Unpaywall + PMC download logic from populate_skala.py.
Saves PDFs to data/raw/backbone/ and adds entries to skala_papers.json with
a "source" field to differentiate them from Skala lab papers.

Usage:
    python scripts/download_backbone.py [--crossref-email EMAIL] [--dry-run]
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import re
import sys
from pathlib import Path

import httpx

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger(__name__)

UNPAYWALL_URL = "https://api.unpaywall.org/v2"
MIN_PDF_SIZE = 100_000  # 100 KB
MIN_CITATIONS = 5
BOOK_DOI_PREFIXES = ["10.1007/978-", "10.1201/", "10.1017/cbo"]

SCRIPTS_DIR = Path(__file__).resolve().parent
BACKBONE_JSON = SCRIPTS_DIR / "backbone_papers.json"
SKALA_JSON = SCRIPTS_DIR / "skala_papers.json"


def _pdf_path_for_doi(doi: str, dest_dir: Path) -> Path:
    safe_name = doi.replace("/", "_").replace("\\", "_")
    return dest_dir / f"{safe_name}.pdf"


def _is_valid_pdf(path: Path) -> bool:
    if not path.exists():
        return False
    if path.stat().st_size < MIN_PDF_SIZE:
        return False
    with open(path, "rb") as f:
        return f.read(5) == b"%PDF-"


def is_book(paper: dict) -> bool:
    """Heuristic: book DOIs or entries with no journal."""
    doi = (paper.get("doi") or "").lower()
    for prefix in BOOK_DOI_PREFIXES:
        if doi.startswith(prefix):
            return True
    # No journal and no DOI → can't download anyway
    if not paper.get("journal") and not paper.get("doi"):
        return True
    return False


def to_abbreviated_authors(authors: list[str]) -> list[str]:
    """Convert 'Given Family' to 'Family GI' (PubMed-style initials)."""
    abbreviated = []
    for name in authors:
        parts = name.strip().split()
        if len(parts) >= 2:
            family = parts[-1]
            initials = "".join(p[0].upper() for p in parts[:-1])
            abbreviated.append(f"{family} {initials}")
        elif parts:
            abbreviated.append(parts[0])
    return abbreviated


async def try_download_pdf(doi: str, email: str, dest_dir: Path) -> Path | None:
    if not doi:
        return None

    dest_path = _pdf_path_for_doi(doi, dest_dir)
    if _is_valid_pdf(dest_path):
        logger.info("  PDF already exists: %s", dest_path.name)
        return dest_path

    try:
        async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
            resp = await client.get(
                f"{UNPAYWALL_URL}/{doi}",
                params={"email": email},
            )
            if resp.status_code != 200:
                return None

            data = resp.json()
            oa_loc = data.get("best_oa_location") or {}
            pdf_url = oa_loc.get("url_for_pdf")

            if not pdf_url:
                for loc in data.get("oa_locations", []):
                    if loc.get("url_for_pdf"):
                        pdf_url = loc["url_for_pdf"]
                        break

            if not pdf_url:
                return None

            pdf_resp = await client.get(pdf_url)
            if (
                pdf_resp.status_code == 200
                and len(pdf_resp.content) >= MIN_PDF_SIZE
                and pdf_resp.content[:5] == b"%PDF-"
            ):
                dest_path.write_bytes(pdf_resp.content)
                logger.info("  Downloaded PDF: %s (%d bytes)", dest_path.name, len(pdf_resp.content))
                return dest_path
            else:
                logger.info("  Unpaywall returned invalid/stub PDF (%d bytes), skipping", len(pdf_resp.content))
    except Exception as e:
        logger.warning("  Failed to download PDF for %s: %s", doi, e)
    return None


async def try_resolve_pmid(doi: str) -> str | None:
    """Try to resolve a DOI to a PubMed ID via NCBI."""
    if not doi:
        return None
    try:
        async with httpx.AsyncClient(timeout=15, follow_redirects=True) as client:
            resp = await client.get(
                "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi",
                params={"db": "pubmed", "term": f"{doi}[doi]", "retmode": "json"},
            )
            if resp.status_code == 200:
                data = resp.json()
                ids = data.get("esearchresult", {}).get("idlist", [])
                if ids:
                    return ids[0]
    except Exception:
        pass
    return None


async def try_download_pmc_pdf(pmid: str, doi: str, dest_dir: Path) -> Path | None:
    dest_path = _pdf_path_for_doi(doi, dest_dir) if doi else dest_dir / f"pmc_{pmid}.pdf"
    if _is_valid_pdf(dest_path):
        logger.info("  PDF already exists: %s", dest_path.name)
        return dest_path

    try:
        async with httpx.AsyncClient(timeout=60, follow_redirects=True) as client:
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
            pmc_id = None
            for linkset in data.get("linksets", []):
                for linksetdb in linkset.get("linksetdbs", []):
                    if linksetdb.get("dbto") == "pmc":
                        links = linksetdb.get("links", [])
                        if links:
                            pmc_id = links[0]
                            break

            if not pmc_id:
                return None

            pdf_url = f"https://europepmc.org/backend/ptpmcrender.fcgi?accid=PMC{pmc_id}&blobtype=pdf"
            pdf_resp = await client.get(pdf_url)
            if pdf_resp.status_code == 200 and pdf_resp.content[:5] == b"%PDF-":
                dest_path.write_bytes(pdf_resp.content)
                logger.info("  Downloaded PMC PDF: %s (%d bytes)", dest_path.name, len(pdf_resp.content))
                return dest_path
    except Exception as e:
        logger.warning("  Failed to download PMC PDF for PMID %s: %s", pmid, e)
    return None


async def main():
    parser = argparse.ArgumentParser(description="Download backbone papers")
    parser.add_argument("--crossref-email", default="skalalab@wisc.edu")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    # Load backbone papers
    with open(BACKBONE_JSON) as f:
        backbone_all = json.load(f)

    # Filter: 5+ citations, no books, must have DOI
    candidates = [
        p for p in backbone_all
        if p["times_cited_by_skala_papers"] >= MIN_CITATIONS
        and not is_book(p)
        and p.get("doi")
    ]
    logger.info(
        "Backbone papers with %d+ citations (excl. books): %d / %d",
        MIN_CITATIONS, len(candidates), len(backbone_all),
    )

    if args.dry_run:
        for i, p in enumerate(candidates, 1):
            print(f"  {i}. [{p['times_cited_by_skala_papers']}x] {p['title'][:80]}")
        return

    # Create backbone PDF directory
    backbone_dir = SCRIPTS_DIR.parent / "data" / "raw" / "backbone"
    backbone_dir.mkdir(parents=True, exist_ok=True)

    # Load existing skala_papers.json
    with open(SKALA_JSON) as f:
        skala_papers = json.load(f)

    # Add "source" field to existing Skala papers if not present
    for p in skala_papers:
        if "source" not in p:
            p["source"] = "skala"

    # Track existing DOIs to avoid duplicates
    existing_dois = {
        p["doi"].lower().strip()
        for p in skala_papers
        if p.get("doi")
    }

    # Download and integrate each backbone paper
    downloaded = 0
    failed = 0
    skipped_dup = 0
    new_entries = []

    for i, paper in enumerate(candidates, 1):
        doi = paper["doi"]
        if doi.lower().strip() in existing_dois:
            logger.info("[%d/%d] Already in JSON, skipping: %s", i, len(candidates), doi)
            skipped_dup += 1
            continue

        logger.info("[%d/%d] Processing: %s", i, len(candidates), paper["title"][:70])

        # Try Unpaywall first
        pdf_path = await try_download_pdf(doi, args.crossref_email, backbone_dir)

        # Fallback: resolve PMID and try PMC
        if not pdf_path:
            pmid = await try_resolve_pmid(doi)
            if pmid:
                pdf_path = await try_download_pmc_pdf(pmid, doi, backbone_dir)

        if pdf_path:
            downloaded += 1
            logger.info("  -> Saved: %s", pdf_path.name)
        else:
            failed += 1
            logger.warning("  -> Could not download PDF for DOI: %s", doi)

        # Build entry in skala_papers.json format
        # Resolve PMID if we don't have it yet
        pmid = None
        if not pdf_path:
            # Already tried above
            pass
        else:
            pmid_resolved = await try_resolve_pmid(doi)
            pmid = pmid_resolved

        entry = {
            "pmid": pmid or "",
            "doi": doi,
            "title": paper["title"],
            "year": paper["year"] if isinstance(paper["year"], int) else int(paper["year"]) if str(paper.get("year", "")).isdigit() else 0,
            "journal": (paper.get("journal") or "").replace("&amp;", "&"),
            "author_position": "n/a",
            "authors": to_abbreviated_authors(paper["authors"]) if paper.get("authors") else [],
            "source": "backbone",
            "times_cited_by_skala_papers": paper["times_cited_by_skala_papers"],
            "pdf_downloaded": pdf_path is not None,
        }
        new_entries.append(entry)
        existing_dois.add(doi.lower().strip())

        # Rate limiting
        await asyncio.sleep(0.5)

    # Append new backbone entries to skala_papers.json
    skala_papers.extend(new_entries)

    with open(SKALA_JSON, "w") as f:
        json.dump(skala_papers, f, indent=2, ensure_ascii=False)

    logger.info("")
    logger.info("=" * 60)
    logger.info("SUMMARY")
    logger.info("=" * 60)
    logger.info("Backbone candidates (5+ citations, no books): %d", len(candidates))
    logger.info("Already in JSON (skipped):  %d", skipped_dup)
    logger.info("PDFs downloaded:            %d", downloaded)
    logger.info("PDF download failed:        %d", failed)
    logger.info("New entries added to JSON:  %d", len(new_entries))
    logger.info("Total papers in JSON now:   %d", len(skala_papers))
    logger.info("PDFs saved to:              %s", backbone_dir)


if __name__ == "__main__":
    asyncio.run(main())
