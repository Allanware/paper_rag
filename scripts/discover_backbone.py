"""Discover backbone papers: frequently cited by Skala lab papers but NOT Skala first/last author.

Uses the Crossref API to harvest structured reference data from core papers,
counts citation frequency, and enriches top candidates with full metadata.

Entry point:
    discover_backbone_papers(core_papers, min_citations=5) -> list[dict]
"""
from __future__ import annotations

import asyncio
import logging
from collections import Counter

import httpx

logger = logging.getLogger(__name__)

CROSSREF_API = "https://api.crossref.org/works"
HEADERS = {"User-Agent": "SkalaLabVault/1.0 (mailto:skalalab@wisc.edu)"}

BOOK_DOI_PREFIXES = ["10.1007/978-", "10.1201/", "10.1017/cbo"]


def _normalize_doi(doi_str: str | None) -> str | None:
    """Normalize a DOI string."""
    if not doi_str:
        return None
    doi_str = doi_str.strip().lower()
    for prefix in (
        "https://doi.org/",
        "http://doi.org/",
        "http://dx.doi.org/",
        "https://dx.doi.org/",
    ):
        if doi_str.startswith(prefix):
            doi_str = doi_str[len(prefix):]
    return doi_str


def _is_book_doi(doi: str) -> bool:
    doi_lower = doi.lower()
    return any(doi_lower.startswith(p) for p in BOOK_DOI_PREFIXES)


def _to_abbreviated_authors(authors: list[str]) -> list[str]:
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


async def _get_crossref_references(
    doi: str, client: httpx.AsyncClient, retries: int = 3,
) -> list[dict]:
    """Fetch references for a paper from Crossref API."""
    url = f"{CROSSREF_API}/{doi}"
    for attempt in range(retries):
        try:
            resp = await client.get(url, headers=HEADERS)
            if resp.status_code == 200:
                data = resp.json()["message"]
                return data.get("reference", [])
            elif resp.status_code == 404:
                return []
            elif resp.status_code == 429:
                await asyncio.sleep(2 ** attempt)
                continue
            else:
                return []
        except Exception as e:
            if attempt < retries - 1:
                await asyncio.sleep(1)
            else:
                logger.warning("Error fetching refs for %s: %s", doi, e)
                return []
    return []


async def _enrich_from_crossref(
    doi: str, client: httpx.AsyncClient,
) -> dict | None:
    """Fetch full metadata for a DOI from Crossref."""
    try:
        resp = await client.get(f"{CROSSREF_API}/{doi}", headers=HEADERS)
        if resp.status_code != 200:
            return None
        full_data = resp.json()["message"]

        authors_raw = full_data.get("author", [])
        full_authors = [
            f"{a.get('given', '')} {a.get('family', '')}".strip()
            for a in authors_raw
        ]

        titles = full_data.get("title", [])
        title = titles[0] if titles else ""

        container = full_data.get("container-title", [])
        journal = container[0] if container else ""

        pub_date = full_data.get("published-print", full_data.get("published-online", {}))
        year = ""
        if pub_date and pub_date.get("date-parts"):
            year = pub_date["date-parts"][0][0]

        return {
            "authors": full_authors,
            "title": title,
            "journal": journal,
            "year": year,
            "is_skala_first_last": _is_skala_first_or_last(full_authors),
        }
    except Exception as e:
        logger.warning("Error enriching %s: %s", doi, e)
        return None


def _is_skala_first_or_last(authors: list[str]) -> bool:
    """Check if Melissa Skala is first or last author."""
    if not authors:
        return False
    for pos in (0, -1):
        if "skala" in authors[pos].lower():
            return True
    return False


async def discover_backbone_papers(
    core_papers: list[dict],
    min_citations: int = 5,
) -> list[dict]:
    """Discover backbone papers cited by multiple core papers.

    Args:
        core_papers: List of paper dicts (must have "doi" and "title" fields).
        min_citations: Minimum number of citing core papers to qualify.

    Returns:
        List of backbone paper dicts, sorted by citation count descending.
    """
    # Build set of core DOIs for exclusion
    core_dois = set()
    for p in core_papers:
        doi = p.get("doi")
        if doi:
            core_dois.add(_normalize_doi(doi))

    # Collect references from all core papers
    ref_counter: Counter[str] = Counter()
    ref_info: dict[str, dict] = {}
    ref_citing_papers: dict[str, list[str]] = {}

    async with httpx.AsyncClient(timeout=30) as client:
        for i, paper in enumerate(core_papers):
            doi = paper.get("doi")
            if not doi:
                logger.info(
                    "  [%d/%d] No DOI for: %s", i + 1, len(core_papers),
                    paper["title"][:60],
                )
                continue

            logger.info(
                "  [%d/%d] Fetching refs for: %s",
                i + 1, len(core_papers), paper["title"][:60],
            )
            refs = await _get_crossref_references(doi, client)
            logger.info("    Found %d references", len(refs))

            for ref in refs:
                ref_doi = _normalize_doi(ref.get("DOI", ""))

                if ref_doi:
                    key = f"doi:{ref_doi}"
                else:
                    title = ref.get("article-title", ref.get("unstructured", "")).strip()
                    if not title or len(title) < 10:
                        continue
                    key = f"title:{title.lower()[:120]}"

                ref_counter[key] += 1

                if key not in ref_citing_papers:
                    ref_citing_papers[key] = []
                ref_citing_papers[key].append(paper["title"][:80])

                if key not in ref_info or ref_doi:
                    ref_info[key] = {
                        "doi": ref_doi or ref_info.get(key, {}).get("doi"),
                        "title": ref.get("article-title", ref.get("unstructured", ""))[:200],
                        "author": ref.get("author", ""),
                        "year": ref.get("year", ""),
                        "journal": ref.get("journal-title", ""),
                    }

            await asyncio.sleep(0.5)  # Be polite to Crossref

        # Enrich top candidates with full metadata
        logger.info("=== Discover backbone: Enriching top references ===")
        top_candidates = [
            (key, count)
            for key, count in ref_counter.most_common(200)
            if count >= min_citations
        ]
        logger.info(
            "References cited >= %d times: %d", min_citations, len(top_candidates),
        )

        results = []
        for key, count in top_candidates:
            info = ref_info[key]
            ref_doi = info.get("doi")

            # Skip if this IS a core paper (by DOI match)
            if ref_doi and ref_doi in core_dois:
                logger.info("  Skipping (is core paper): %s", info["title"][:60])
                continue

            # Skip book DOIs
            if ref_doi and _is_book_doi(ref_doi):
                logger.info("  Skipping (book DOI): %s", info["title"][:60])
                continue

            # Enrich with full Crossref metadata
            enriched_title = info.get("title", "")
            enriched_journal = info.get("journal", "")
            enriched_year = info.get("year", "")
            full_authors: list[str] = []
            is_skala = False

            if ref_doi:
                enriched = await _enrich_from_crossref(ref_doi, client)
                if enriched:
                    full_authors = enriched["authors"]
                    is_skala = enriched["is_skala_first_last"]
                    if enriched["title"]:
                        enriched_title = enriched["title"]
                    if enriched["journal"]:
                        enriched_journal = enriched["journal"]
                    if enriched["year"]:
                        enriched_year = enriched["year"]
                await asyncio.sleep(0.3)

            if is_skala:
                logger.info("  Skipping (Skala first/last author): %s", enriched_title[:60])
                continue

            year_int = 0
            if isinstance(enriched_year, int):
                year_int = enriched_year
            elif str(enriched_year).isdigit():
                year_int = int(enriched_year)

            results.append({
                "doi": ref_doi or "",
                "title": enriched_title,
                "authors": _to_abbreviated_authors(full_authors) if full_authors else [info.get("author", "unknown")],
                "year": year_int,
                "journal": (enriched_journal or "").replace("&amp;", "&"),
                "times_cited_by_skala_papers": count,
                "citing_papers": ref_citing_papers[key],
                "source": "backbone",
                "author_position": "n/a",
                "pmid": "",
            })

    results.sort(key=lambda x: x["times_cited_by_skala_papers"], reverse=True)
    logger.info("=== Discover backbone: %d papers found ===", len(results))
    return results
