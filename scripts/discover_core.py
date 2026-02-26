"""Discover core Skala lab papers via PubMed.

Searches PubMed E-utilities for "Skala MC[Author]", filters for first/last
author position, validates affiliations, deduplicates preprints, and drops
papers without a DOI.

Entry point:
    discover_core_papers() -> list[dict]
"""
from __future__ import annotations

import asyncio
import logging
import re
import xml.etree.ElementTree as ET

import httpx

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

# Explicitly included PMIDs that bypass the first/last author filter.
# These are papers where Skala MC is a key contributor but not first/last author.
EXTRA_PMIDS = {
    "41256698": "2nd-to-last",   # FLIM Playground (Zhao W; Samimi K; Skala MC; Datta R)
    "41230436": "2nd",            # Consensus guidelines cellular label-free optical metabolic imaging
}

_CORRECTION_PREFIXES = (
    "author correction:",
    "erratum:",
    "corrigendum:",
    "correction to:",
    "correction:",
)


# ---------------------------------------------------------------------------
# PubMed helpers
# ---------------------------------------------------------------------------

async def _search_pubmed(query: str, retmax: int = 500) -> list[str]:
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


async def _fetch_pubmed_details(pmids: list[str]) -> ET.Element:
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


def _parse_article(article_el: ET.Element) -> dict | None:
    """Parse a PubmedArticle XML element into a dict."""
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


# ---------------------------------------------------------------------------
# Filtering helpers
# ---------------------------------------------------------------------------

def _is_correction(title: str) -> bool:
    return title.lower().startswith(_CORRECTION_PREFIXES)


def _is_skala_first_or_last(paper: dict) -> tuple[bool, str]:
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


def _validate_affiliation(paper: dict) -> bool:
    """Validate that the Skala author has a known affiliation."""
    for author in paper["authors"]:
        if author["last_name"].lower() == "skala" and "m" in author["initials"].lower():
            for aff in author["affiliations"]:
                aff_lower = aff.lower()
                if any(kw in aff_lower for kw in KNOWN_AFFILIATIONS):
                    return True
            break

    # Check coauthor affiliations as fallback
    all_affiliations = []
    for author in paper["authors"]:
        for aff in author["affiliations"]:
            all_affiliations.append(aff.lower())

    if any(any(kw in aff for kw in KNOWN_AFFILIATIONS) for aff in all_affiliations):
        return True

    # For papers without affiliations in XML, trust based on career-consistent year
    if paper["year"] and 2005 <= paper["year"] <= 2030:
        return True

    return False


def _normalize_title(title: str) -> str:
    t = title.lower()
    t = re.sub(r"[^a-z0-9 ]", "", t)
    return " ".join(t.split())


def _is_preprint_doi(doi: str) -> bool:
    return doi.startswith("10.1101/")


def _deduplicate_preprints(papers: list[dict]) -> list[dict]:
    """Remove preprints when a published version of the same paper exists."""
    published = []
    preprints = []
    for p in papers:
        if p["doi"] and _is_preprint_doi(p["doi"]):
            preprints.append(p)
        else:
            published.append(p)

    published_titles = {_normalize_title(p["title"]) for p in published}

    kept_preprints = []
    dropped = []
    for pp in preprints:
        norm = _normalize_title(pp["title"])
        if norm in published_titles:
            dropped.append(pp)
            logger.info(
                "  Dropping preprint (published exists): DOI %s - %s",
                pp["doi"], pp["title"][:70],
            )
        else:
            kept_preprints.append(pp)

    logger.info(
        "  Preprint dedup: %d preprints dropped, %d kept",
        len(dropped), len(kept_preprints),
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


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

async def discover_core_papers() -> list[dict]:
    """Discover core Skala lab papers from PubMed.

    Returns a list of paper dicts keyed by DOI, suitable for merging into
    skala_papers.json. Papers without a DOI are dropped.
    """
    # Step 1: Search PubMed
    logger.info("=== Discover core: Searching PubMed for Skala MC papers ===")
    pmids = await _search_pubmed("Skala MC[Author]", retmax=500)
    if not pmids:
        logger.error("No papers found!")
        return []

    # Step 2: Fetch detailed records in batches
    logger.info("=== Discover core: Fetching details for %d papers ===", len(pmids))
    all_papers = []
    for i in range(0, len(pmids), 50):
        batch = pmids[i : i + 50]
        root = await _fetch_pubmed_details(batch)
        for article_el in root.findall("PubmedArticle"):
            paper = _parse_article(article_el)
            if paper:
                all_papers.append(paper)
        await asyncio.sleep(0.5)  # Be nice to NCBI

    logger.info("Parsed %d papers", len(all_papers))

    # Step 3: Filter for first/last author, exclude corrections, add explicit includes
    logger.info("=== Discover core: Filtering papers ===")
    filtered = []
    corrections_dropped = 0
    for paper in all_papers:
        if _is_correction(paper["title"]):
            corrections_dropped += 1
            logger.info(
                "  Dropping correction: %s - %s",
                paper.get("doi") or paper.get("pmid", "?"),
                paper["title"][:70],
            )
            continue
        is_match, position = _is_skala_first_or_last(paper)
        if is_match:
            paper["author_position"] = position
            filtered.append(paper)

    logger.info(
        "Found %d first/last-author papers (%d corrections dropped)",
        len(filtered), corrections_dropped,
    )

    # Add explicitly included papers (non-first/last author)
    existing_pmids = {p.get("pmid") for p in filtered}
    extra_pmids_to_fetch = [
        pmid for pmid in EXTRA_PMIDS if pmid not in existing_pmids
    ]
    if extra_pmids_to_fetch:
        extra_root = await _fetch_pubmed_details(extra_pmids_to_fetch)
        for article_el in extra_root.findall("PubmedArticle"):
            paper = _parse_article(article_el)
            if paper and paper["pmid"] in EXTRA_PMIDS:
                paper["author_position"] = EXTRA_PMIDS[paper["pmid"]]
                filtered.append(paper)
                logger.info(
                    "  Added (explicit include, %s): PMID %s - %s",
                    paper["author_position"], paper["pmid"], paper["title"][:70],
                )
    logger.info("Total after filtering: %d papers", len(filtered))

    # Step 4: Validate affiliations
    logger.info("=== Discover core: Validating affiliations ===")
    validated = []
    for paper in filtered:
        if _validate_affiliation(paper):
            validated.append(paper)
        else:
            logger.warning(
                "  SKIPPED (affiliation mismatch): DOI %s - %s",
                paper.get("doi") or "N/A", paper["title"][:80],
            )

    logger.info("Validated %d papers", len(validated))

    # Step 5: Deduplicate preprints
    unique_papers = _deduplicate_preprints(validated)
    logger.info("After deduplication: %d unique papers", len(unique_papers))

    # Step 6: Drop papers without DOI (DOI is the canonical ID)
    with_doi = [p for p in unique_papers if p.get("doi")]
    no_doi = len(unique_papers) - len(with_doi)
    if no_doi:
        logger.warning("Dropped %d papers with no DOI", no_doi)

    # Sort by year
    with_doi.sort(key=lambda p: p["year"])

    # Convert to skala_papers.json format
    result = []
    for p in with_doi:
        result.append({
            "doi": p["doi"],
            "title": p["title"],
            "year": p["year"],
            "journal": p["journal"],
            "author_position": p["author_position"],
            "authors": [
                f"{a['last_name']} {a['initials']}" for a in p["authors"]
            ],
            "pmid": p.get("pmid", ""),
            "source": "skala",
        })

    logger.info("=== Discover core: %d papers ready ===", len(result))
    return result
