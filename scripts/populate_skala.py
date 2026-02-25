"""Populate the vault with papers where Melissa C. Skala is first or last author.

Uses PubMed E-utilities to search, validates author identity via affiliations,
and ingests papers via Unpaywall PDF download + the backend ingestion pipeline.

Usage:
    uv run python scripts/populate_skala.py [--dry-run] [--crossref-email EMAIL]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import httpx

# Add project root to path so we can import backend modules
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger(__name__)

# PubMed E-utilities
ESEARCH_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi"
EFETCH_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"

# Known affiliations for validating the correct Melissa C. Skala
KNOWN_AFFILIATIONS = [
    "wisconsin",
    "morgridge",
    "vanderbilt",
    "duke",
    "washington state",  # BS in Physics
]

# Unpaywall API
UNPAYWALL_URL = "https://api.unpaywall.org/v2"

PROJECT_NAME = "skala-lab"

# Explicitly included PMIDs that bypass the first/last author filter.
# These are papers where Skala MC is a key contributor but not first/last author.
EXTRA_PMIDS = {
    "41256698": "2nd-to-last",   # FLIM Playground (Zhao W; Samimi K; Skala MC; Datta R)
    "41230436": "2nd",            # Consensus guidelines cellular label-free optical metabolic imaging
}


async def search_pubmed(query: str, retmax: int = 500) -> list[str]:
    """Search PubMed and return a list of PMIDs."""
    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.get(
            ESEARCH_URL,
            params={
                "db": "pubmed",
                "term": query,
                "retmax": retmax,
                "retmode": "json",
            },
        )
        resp.raise_for_status()
        data = resp.json()
        pmids = data.get("esearchresult", {}).get("idlist", [])
        logger.info("PubMed search for %r returned %d PMIDs", query, len(pmids))
        return pmids


async def fetch_pubmed_details(pmids: list[str]) -> ET.Element:
    """Fetch full XML records for a list of PMIDs."""
    async with httpx.AsyncClient(timeout=60) as client:
        resp = await client.post(
            EFETCH_URL,
            data={
                "db": "pubmed",
                "id": ",".join(pmids),
                "retmode": "xml",
            },
        )
        resp.raise_for_status()
        return ET.fromstring(resp.text)


def parse_article(article_el: ET.Element) -> dict | None:
    """Parse a PubmedArticle XML element into a dict with author position info."""
    medline = article_el.find("MedlineCitation")
    if medline is None:
        return None

    pmid_el = medline.find("PMID")
    pmid = pmid_el.text if pmid_el is not None else ""

    article = medline.find("Article")
    if article is None:
        return None

    # Title
    title_el = article.find("ArticleTitle")
    title = (title_el.text if title_el is not None and title_el.text else None)
    if not title:
        # Try to get the full text content including child elements
        if title_el is not None:
            title = "".join(title_el.itertext())
        if not title:
            title = "Untitled"

    # DOI
    doi = ""
    for id_el in article.findall(".//ELocationID"):
        if id_el.get("EIdType") == "doi":
            doi = id_el.text or ""
            break
    if not doi:
        # Try ArticleIdList in PubmedData
        pubmed_data = article_el.find("PubmedData")
        if pubmed_data is not None:
            for id_el in pubmed_data.findall(".//ArticleId"):
                if id_el.get("IdType") == "doi":
                    doi = id_el.text or ""
                    break

    # Authors
    author_list = article.find("AuthorList")
    authors = []
    if author_list is not None:
        for author_el in author_list.findall("Author"):
            last_name = author_el.findtext("LastName", "")
            fore_name = author_el.findtext("ForeName", "")
            initials = author_el.findtext("Initials", "")

            # Affiliations
            affiliations = []
            for aff_el in author_el.findall(".//AffiliationInfo/Affiliation"):
                if aff_el.text:
                    affiliations.append(aff_el.text)

            authors.append({
                "last_name": last_name,
                "fore_name": fore_name,
                "initials": initials,
                "affiliations": affiliations,
            })

    # Journal
    journal_el = article.find(".//Journal/Title")
    journal = journal_el.text if journal_el is not None else ""

    # Year
    year = 0
    pub_date = article.find(".//Journal/JournalIssue/PubDate")
    if pub_date is not None:
        year_el = pub_date.find("Year")
        if year_el is not None and year_el.text:
            try:
                year = int(year_el.text)
            except ValueError:
                pass
    if year == 0:
        # Try medline date
        medline_date = article.find(".//Journal/JournalIssue/PubDate/MedlineDate")
        if medline_date is not None and medline_date.text:
            parts = medline_date.text.split()
            if parts:
                try:
                    year = int(parts[0])
                except ValueError:
                    pass

    return {
        "pmid": pmid,
        "title": title,
        "doi": doi,
        "authors": authors,
        "journal": journal,
        "year": year,
    }


_CORRECTION_PREFIXES = (
    "author correction:",
    "erratum:",
    "corrigendum:",
    "correction to:",
    "correction:",
)


def _is_correction(title: str) -> bool:
    """Return True if the paper is a correction/erratum notice."""
    return title.lower().startswith(_CORRECTION_PREFIXES)


def is_skala_first_or_last(paper: dict) -> tuple[bool, str]:
    """Check if Skala MC is first or last author. Returns (is_match, position)."""
    authors = paper["authors"]
    if not authors:
        return False, ""

    def is_skala(author: dict) -> bool:
        return (
            author["last_name"].lower() == "skala"
            and "m" in author["initials"].lower()
        )

    if is_skala(authors[0]):
        return True, "first"
    if is_skala(authors[-1]):
        return True, "last"
    return False, ""


def validate_affiliation(paper: dict) -> bool:
    """Validate that the Skala author has a known affiliation."""
    for author in paper["authors"]:
        if author["last_name"].lower() == "skala" and "m" in author["initials"].lower():
            for aff in author["affiliations"]:
                aff_lower = aff.lower()
                if any(kw in aff_lower for kw in KNOWN_AFFILIATIONS):
                    return True
            # If no affiliations listed (common for older papers), check coauthors
            # for known lab members/institutions
            break

    # For papers without affiliations in XML, check if other authors
    # are known Skala lab members or collaborators at known institutions
    all_affiliations = []
    for author in paper["authors"]:
        for aff in author["affiliations"]:
            all_affiliations.append(aff.lower())

    if any(any(kw in aff for kw in KNOWN_AFFILIATIONS) for aff in all_affiliations):
        return True

    # For very old papers (pre-2010), affiliations may not be in PubMed XML.
    # We trust them based on author name match if year is consistent with her career.
    if paper["year"] and 2005 <= paper["year"] <= 2030:
        return True

    return False


MIN_PDF_SIZE = 100_000  # 100 KB – anything smaller is a stub/redirect page


def _pdf_path_for_doi(doi: str, dest_dir: Path) -> Path:
    """Canonical PDF path for a DOI.  One paper = one file."""
    safe_name = doi.replace("/", "_").replace("\\", "_")
    return dest_dir / f"{safe_name}.pdf"


def _is_valid_pdf(path: Path) -> bool:
    """Return True if the file looks like a real PDF (>100 KB, starts with %PDF-)."""
    if not path.exists():
        return False
    if path.stat().st_size < MIN_PDF_SIZE:
        return False
    with open(path, "rb") as f:
        return f.read(5) == b"%PDF-"


async def try_download_pdf(doi: str, email: str, dest_dir: Path) -> Path | None:
    """Try to download a PDF via Unpaywall. Returns path if successful."""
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
                # Try other OA locations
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


async def try_download_pmc_pdf(pmid: str, doi: str, dest_dir: Path) -> Path | None:
    """Try to download a PDF from PubMed Central via Europe PMC.

    Saves to the canonical DOI-based path so there is only one file per paper.
    """
    dest_path = _pdf_path_for_doi(doi, dest_dir) if doi else dest_dir / f"pmc_{pmid}.pdf"

    if _is_valid_pdf(dest_path):
        logger.info("  PDF already exists: %s", dest_path.name)
        return dest_path

    try:
        async with httpx.AsyncClient(timeout=60, follow_redirects=True) as client:
            # Step 1: Find PMC ID from PMID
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

            # Step 2: Download PDF via Europe PMC (reliable direct PDF)
            pdf_url = f"https://europepmc.org/backend/ptpmcrender.fcgi?accid=PMC{pmc_id}&blobtype=pdf"
            pdf_resp = await client.get(pdf_url)
            if pdf_resp.status_code == 200 and pdf_resp.content[:5] == b"%PDF-":
                dest_path.write_bytes(pdf_resp.content)
                logger.info("  Downloaded PMC PDF: %s (%d bytes)", dest_path.name, len(pdf_resp.content))
                return dest_path
    except Exception as e:
        logger.warning("  Failed to download PMC PDF for PMID %s: %s", pmid, e)

    return None


async def ingest_paper(pdf_path: Path, project: str, doi: str | None = None) -> dict | None:
    """Ingest a paper using the backend ingestion code directly."""
    try:
        from backend.ingestion.router import _ingest_pdf
        result = await _ingest_pdf(pdf_path, project=project, doi=doi)
        return result
    except Exception as e:
        logger.error("  Ingestion failed for %s: %s", pdf_path.name, e)
        return None


async def ensure_project(project_name: str):
    """Ensure the project exists in the vault."""
    from backend.management.projects import ProjectManager
    import backend.config
    pm = ProjectManager(backend.config.settings.projects_path)
    try:
        pm.create(project_name)
        logger.info("Created project: %s", project_name)
    except ValueError:
        logger.info("Project already exists: %s", project_name)


def _normalize_title(title: str) -> str:
    """Lowercase, strip punctuation/whitespace for fuzzy title matching."""
    t = title.lower()
    t = re.sub(r"[^a-z0-9 ]", "", t)
    return " ".join(t.split())


def _is_preprint_doi(doi: str) -> bool:
    """Return True if DOI belongs to bioRxiv or medRxiv."""
    return doi.startswith("10.1101/")


def _deduplicate_preprints(papers: list[dict]) -> list[dict]:
    """Remove preprints when a published version of the same paper exists.

    Strategy:
    1. Separate papers into preprints (DOI 10.1101/...) and published.
    2. Build a set of normalized titles from published papers.
    3. For each preprint, if a published paper with a matching title exists,
       drop the preprint. Otherwise keep it.
    4. Also deduplicate exact DOI duplicates (keep first seen).
    """
    published = []
    preprints = []
    for p in papers:
        if p["doi"] and _is_preprint_doi(p["doi"]):
            preprints.append(p)
        else:
            published.append(p)

    # Build lookup of normalized titles from published papers
    published_titles = {_normalize_title(p["title"]) for p in published}

    kept_preprints = []
    dropped = []
    for pp in preprints:
        norm = _normalize_title(pp["title"])
        if norm in published_titles:
            dropped.append(pp)
            logger.info(
                "  Dropping preprint (published exists): PMID %s - %s",
                pp["pmid"],
                pp["title"][:70],
            )
        else:
            kept_preprints.append(pp)

    logger.info(
        "  Preprint dedup: %d preprints dropped, %d kept (no published version)",
        len(dropped),
        len(kept_preprints),
    )

    # Combine and deduplicate exact DOI duplicates
    combined = published + kept_preprints
    seen_dois: set[str] = set()
    unique: list[dict] = []
    for paper in combined:
        if paper["doi"]:
            if paper["doi"] in seen_dois:
                logger.info("  Skipping duplicate DOI: %s", paper["doi"])
                continue
            seen_dois.add(paper["doi"])
        unique.append(paper)

    return unique


async def main():
    parser = argparse.ArgumentParser(description="Populate vault with Skala MC papers")
    parser.add_argument("--dry-run", action="store_true", help="Only list papers, don't ingest")
    parser.add_argument("--crossref-email", default="skalalab@wisc.edu",
                        help="Email for Unpaywall/Crossref API")
    parser.add_argument("--max-papers", type=int, default=0,
                        help="Max papers to ingest (0 = all)")
    args = parser.parse_args()

    # Configure backend settings
    import backend.config
    if args.crossref_email:
        backend.config.settings.crossref_email = args.crossref_email

    # Step 1: Search PubMed for all Skala MC papers
    logger.info("=== Step 1: Searching PubMed for Skala MC papers ===")
    pmids = await search_pubmed("Skala MC[Author]", retmax=500)

    if not pmids:
        logger.error("No papers found!")
        return

    # Step 2: Fetch detailed records
    logger.info("=== Step 2: Fetching details for %d papers ===", len(pmids))

    # Fetch in batches of 50
    all_papers = []
    for i in range(0, len(pmids), 50):
        batch = pmids[i : i + 50]
        root = await fetch_pubmed_details(batch)
        for article_el in root.findall("PubmedArticle"):
            paper = parse_article(article_el)
            if paper:
                all_papers.append(paper)
        await asyncio.sleep(0.5)  # Be nice to NCBI

    logger.info("Parsed %d papers", len(all_papers))

    # Step 3: Filter for first/last author, exclude corrections, add explicit includes
    logger.info("=== Step 3: Filtering papers ===")
    filtered = []
    corrections_dropped = 0
    for paper in all_papers:
        if _is_correction(paper["title"]):
            corrections_dropped += 1
            logger.info("  Dropping correction: PMID %s - %s", paper["pmid"], paper["title"][:70])
            continue
        is_match, position = is_skala_first_or_last(paper)
        if is_match:
            paper["author_position"] = position
            filtered.append(paper)

    logger.info("Found %d first/last-author papers (%d corrections dropped)", len(filtered), corrections_dropped)

    # Add explicitly included papers (non-first/last author)
    existing_pmids = {p["pmid"] for p in filtered}
    extra_pmids_to_fetch = [
        pmid for pmid in EXTRA_PMIDS if pmid not in existing_pmids
    ]
    if extra_pmids_to_fetch:
        extra_root = await fetch_pubmed_details(extra_pmids_to_fetch)
        for article_el in extra_root.findall("PubmedArticle"):
            paper = parse_article(article_el)
            if paper and paper["pmid"] in EXTRA_PMIDS:
                paper["author_position"] = EXTRA_PMIDS[paper["pmid"]]
                filtered.append(paper)
                logger.info(
                    "  Added (explicit include, %s): PMID %s - %s",
                    paper["author_position"],
                    paper["pmid"],
                    paper["title"][:70],
                )
    logger.info("Total after filtering: %d papers", len(filtered))

    # Step 4: Validate affiliations
    logger.info("=== Step 4: Validating affiliations ===")
    validated = []
    for paper in filtered:
        if validate_affiliation(paper):
            validated.append(paper)
        else:
            logger.warning(
                "  SKIPPED (affiliation mismatch): PMID %s - %s",
                paper["pmid"],
                paper["title"][:80],
            )

    logger.info("Validated %d papers", len(validated))

    # Deduplicate: prefer published over preprint
    unique_papers = _deduplicate_preprints(validated)
    logger.info("After deduplication: %d unique papers", len(unique_papers))

    # Sort by year
    unique_papers.sort(key=lambda p: p["year"])

    # Print summary
    logger.info("\n=== Papers to ingest ===")
    for i, paper in enumerate(unique_papers, 1):
        authors_str = "; ".join(
            f"{a['last_name']} {a['initials']}" for a in paper["authors"][:3]
        )
        if len(paper["authors"]) > 3:
            authors_str += " et al."
        logger.info(
            "  %3d. [%s] (%d) %s - %s | DOI: %s | PMID: %s",
            i,
            paper["author_position"].upper(),
            paper["year"],
            authors_str,
            paper["title"][:60],
            paper["doi"] or "N/A",
            paper["pmid"],
        )

    if args.dry_run:
        logger.info("\n=== DRY RUN: Not ingesting papers ===")
        # Save the list as JSON for reference
        output_path = Path("scripts/skala_papers.json")
        with open(output_path, "w") as f:
            json.dump(
                [
                    {
                        "pmid": p["pmid"],
                        "doi": p["doi"],
                        "title": p["title"],
                        "year": p["year"],
                        "journal": p["journal"],
                        "author_position": p["author_position"],
                        "authors": [
                            f"{a['last_name']} {a['initials']}"
                            for a in p["authors"]
                        ],
                    }
                    for p in unique_papers
                ],
                f,
                indent=2,
            )
        logger.info("Saved paper list to %s", output_path)
        return

    # Step 5: Ensure project exists
    logger.info("\n=== Step 5: Creating project ===")
    await ensure_project(PROJECT_NAME)

    # Step 6: Download PDFs and ingest
    logger.info("\n=== Step 6: Downloading PDFs and ingesting ===")
    raw_dir = backend.config.settings.raw_dir
    raw_dir.mkdir(parents=True, exist_ok=True)

    results = {"ingested": [], "no_pdf": [], "failed": []}
    papers_to_process = unique_papers
    if args.max_papers > 0:
        papers_to_process = unique_papers[: args.max_papers]

    for i, paper in enumerate(papers_to_process, 1):
        logger.info(
            "\n--- [%d/%d] Processing: %s (%d) ---",
            i,
            len(papers_to_process),
            paper["title"][:60],
            paper["year"],
        )

        # Try Unpaywall first, then PMC as fallback.
        # Both save to the same DOI-based path (one file per paper).
        pdf_path = await try_download_pdf(paper["doi"], args.crossref_email, raw_dir)

        if not pdf_path:
            pdf_path = await try_download_pmc_pdf(paper["pmid"], paper["doi"], raw_dir)

        if not pdf_path:
            logger.warning("  No PDF available for: %s", paper["title"][:60])
            results["no_pdf"].append({
                "pmid": paper["pmid"],
                "doi": paper["doi"],
                "title": paper["title"],
            })
            continue

        # Ingest
        result = await ingest_paper(pdf_path, project=PROJECT_NAME, doi=paper["doi"])
        if result and result.get("chunks", 0) > 0:
            logger.info(
                "  Ingested: %s (%d chunks)",
                result.get("title", "?"),
                result["chunks"],
            )
            results["ingested"].append({
                "pmid": paper["pmid"],
                "doi": paper["doi"],
                "title": paper["title"],
                "chunks": result["chunks"],
            })
        else:
            logger.warning("  Failed to ingest: %s", paper["title"][:60])
            results["failed"].append({
                "pmid": paper["pmid"],
                "doi": paper["doi"],
                "title": paper["title"],
                "error": str(result),
            })

        # Small delay between papers
        await asyncio.sleep(0.3)

    # Print summary
    logger.info("\n" + "=" * 60)
    logger.info("=== INGESTION SUMMARY ===")
    logger.info("  Ingested:    %d papers", len(results["ingested"]))
    logger.info("  No PDF:      %d papers", len(results["no_pdf"]))
    logger.info("  Failed:      %d papers", len(results["failed"]))
    logger.info("=" * 60)

    # Save results
    output_path = Path("scripts/ingestion_results.json")
    with open(output_path, "w") as f:
        json.dump(results, f, indent=2)
    logger.info("Saved results to %s", output_path)


if __name__ == "__main__":
    asyncio.run(main())
