#!/usr/bin/env python3
"""
Find backbone papers: papers frequently cited by Skala lab papers
but NOT first/last authored by Melissa Skala.
Uses the Crossref API to get structured reference data.
"""
import json
import time
import sys
import os
from collections import Counter
from pathlib import Path

# Suppress SSL warnings
import warnings
warnings.filterwarnings("ignore")

import requests

CROSSREF_API = "https://api.crossref.org/works"
HEADERS = {
    "User-Agent": "SkalaLabAnalysis/1.0 (mailto:research@example.com)"
}

def load_skala_papers():
    """Load the list of Skala lab papers."""
    with open(Path(__file__).parent / "skala_papers.json") as f:
        return json.load(f)

def get_crossref_references(doi, retries=3):
    """Fetch references for a paper from Crossref API."""
    url = f"{CROSSREF_API}/{doi}"
    for attempt in range(retries):
        try:
            resp = requests.get(url, headers=HEADERS, timeout=30)
            if resp.status_code == 200:
                data = resp.json()["message"]
                return data.get("reference", [])
            elif resp.status_code == 404:
                return []
            elif resp.status_code == 429:
                time.sleep(2 ** attempt)
                continue
            else:
                return []
        except Exception as e:
            if attempt < retries - 1:
                time.sleep(1)
            else:
                print(f"  Error fetching {doi}: {e}", file=sys.stderr)
                return []
    return []

def normalize_doi(doi_str):
    """Normalize a DOI string."""
    if not doi_str:
        return None
    doi_str = doi_str.strip().lower()
    # Remove common prefixes
    for prefix in ["https://doi.org/", "http://doi.org/", "http://dx.doi.org/", "https://dx.doi.org/"]:
        if doi_str.startswith(prefix):
            doi_str = doi_str[len(prefix):]
    return doi_str

def is_skala_author(authors_list):
    """Check if Melissa Skala is first or last author."""
    if not authors_list:
        return False
    for pos in [0, -1]:  # first and last
        author = authors_list[pos] if len(authors_list) > abs(pos) else ""
        author_lower = author.lower()
        if "skala" in author_lower:
            return True
    return False

def main():
    skala_papers = load_skala_papers()
    print(f"Loaded {len(skala_papers)} Skala lab papers")

    # Build a set of Skala paper DOIs (normalized) for exclusion
    skala_dois = set()
    for p in skala_papers:
        if p.get("doi"):
            skala_dois.add(normalize_doi(p["doi"]))

    # Collect all references from all Skala papers
    # ref_key -> { info about the reference, list of citing papers }
    ref_counter = Counter()  # ref_key -> count
    ref_info = {}  # ref_key -> best info we have
    ref_citing_papers = {}  # ref_key -> list of citing paper titles

    for i, paper in enumerate(skala_papers):
        doi = paper.get("doi")
        if not doi:
            print(f"  [{i+1}/{len(skala_papers)}] No DOI for: {paper['title'][:60]}...")
            continue

        print(f"  [{i+1}/{len(skala_papers)}] Fetching refs for: {paper['title'][:60]}...")
        refs = get_crossref_references(doi)
        print(f"    Found {len(refs)} references")

        for ref in refs:
            # Try to identify the reference uniquely
            ref_doi = normalize_doi(ref.get("DOI", ""))

            # Build a key: prefer DOI, fallback to title-based key
            if ref_doi:
                key = f"doi:{ref_doi}"
            else:
                # Use unstructured string or article-title
                title = ref.get("article-title", ref.get("unstructured", "")).strip()
                if not title or len(title) < 10:
                    continue  # Skip unidentifiable references
                key = f"title:{title.lower()[:120]}"

            ref_counter[key] += 1

            if key not in ref_citing_papers:
                ref_citing_papers[key] = []
            ref_citing_papers[key].append(paper["title"][:80])

            # Store/update reference info
            if key not in ref_info or ref_doi:  # prefer entries with DOI
                ref_info[key] = {
                    "doi": ref_doi or ref_info.get(key, {}).get("doi"),
                    "title": ref.get("article-title", ref.get("unstructured", ""))[:200],
                    "author": ref.get("author", ""),
                    "year": ref.get("year", ""),
                    "journal": ref.get("journal-title", ""),
                    "volume": ref.get("volume", ""),
                    "first_page": ref.get("first-page", ""),
                }

        # Be polite to Crossref API
        time.sleep(0.5)

    print(f"\nTotal unique references found: {len(ref_counter)}")

    # Now filter: exclude references that ARE Skala lab papers
    # and enrich top references with Crossref metadata to check authorship
    print("\n--- Enriching top references with author data ---")

    # Get top candidates (cited >= 3 times)
    top_candidates = [(key, count) for key, count in ref_counter.most_common(200) if count >= 3]
    print(f"References cited >= 3 times: {len(top_candidates)}")

    results = []
    for key, count in top_candidates:
        info = ref_info[key]
        ref_doi = info.get("doi")

        # Skip if this IS a Skala lab paper (by DOI match)
        if ref_doi and ref_doi in skala_dois:
            print(f"  Skipping (is Skala paper): {info['title'][:60]}")
            continue

        # For DOI-identified refs, fetch full metadata to check authorship
        is_skala = False
        full_authors = []
        enriched_title = info.get("title", "")
        enriched_journal = info.get("journal", "")
        enriched_year = info.get("year", "")

        if ref_doi:
            try:
                resp = requests.get(f"{CROSSREF_API}/{ref_doi}", headers=HEADERS, timeout=30)
                if resp.status_code == 200:
                    full_data = resp.json()["message"]
                    # Get authors
                    authors_raw = full_data.get("author", [])
                    full_authors = []
                    for a in authors_raw:
                        given = a.get("given", "")
                        family = a.get("family", "")
                        full_authors.append(f"{given} {family}".strip())

                    # Check first/last author
                    if full_authors:
                        first_author = full_authors[0].lower()
                        last_author = full_authors[-1].lower()
                        if "skala" in first_author or "skala" in last_author:
                            is_skala = True

                    # Get better title/journal
                    titles = full_data.get("title", [])
                    if titles:
                        enriched_title = titles[0]
                    container = full_data.get("container-title", [])
                    if container:
                        enriched_journal = container[0]
                    pub_date = full_data.get("published-print", full_data.get("published-online", {}))
                    if pub_date and pub_date.get("date-parts"):
                        enriched_year = pub_date["date-parts"][0][0]

                time.sleep(0.3)
            except Exception as e:
                print(f"  Error enriching {ref_doi}: {e}", file=sys.stderr)

        if is_skala:
            print(f"  Skipping (Skala first/last author): {enriched_title[:60]}")
            continue

        results.append({
            "title": enriched_title,
            "authors": full_authors if full_authors else [info.get("author", "unknown")],
            "year": enriched_year,
            "journal": enriched_journal,
            "doi": ref_doi,
            "times_cited_by_skala_papers": count,
            "citing_papers": ref_citing_papers[key],
        })

    # Sort by citation count
    results.sort(key=lambda x: x["times_cited_by_skala_papers"], reverse=True)

    # Save full results
    output_path = Path(__file__).parent / "backbone_papers.json"
    with open(output_path, "w") as f:
        json.dump(results, f, indent=2, default=str)
    print(f"\nSaved {len(results)} backbone papers to {output_path}")

    # Print top results
    print("\n" + "="*80)
    print("TOP BACKBONE PAPERS (cited by multiple Skala lab papers, NOT Skala first/last)")
    print("="*80)
    for i, r in enumerate(results[:40], 1):
        authors_str = ", ".join(r["authors"][:3])
        if len(r["authors"]) > 3:
            authors_str += " et al."
        print(f"\n{i}. [{r['times_cited_by_skala_papers']} citations] {r['title'][:100]}")
        print(f"   Authors: {authors_str}")
        print(f"   Year: {r['year']}  Journal: {r['journal'][:60]}")
        if r['doi']:
            print(f"   DOI: {r['doi']}")
        print(f"   Cited by: {', '.join(p[:50] for p in r['citing_papers'][:3])}")
        if len(r['citing_papers']) > 3:
            print(f"            ...and {len(r['citing_papers'])-3} more")


if __name__ == "__main__":
    main()
