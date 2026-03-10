from __future__ import annotations

import logging
import re

import httpx

import backend.config

logger = logging.getLogger(__name__)

CROSSREF_API = "https://api.crossref.org/works"


def extract_doi(text: str) -> str | None:
    """Extract a DOI from a URL or raw string."""
    match = re.search(r"(10\.\d{4,}/[^\s]+)", text)
    if match:
        doi = match.group(1).rstrip(".,;:)]\">}'")
        # Strip concatenated words from PDF line-break artifacts (e.g. ".-The")
        doi = re.sub(r"(?<=[^A-Za-z])[.\-][A-Z][a-zA-Z]*$", "", doi)
        doi = doi.rstrip(".-")
        return doi.lower()
    return None


async def resolve_doi(doi: str) -> dict:
    """Resolve a DOI via Crossref API and return paper metadata."""
    settings = backend.config.settings
    headers = {}
    if settings.crossref_email:
        headers["User-Agent"] = f"SkalalabVault/1.0 (mailto:{settings.crossref_email})"

    async with httpx.AsyncClient(timeout=15) as client:
        resp = await client.get(f"{CROSSREF_API}/{doi}", headers=headers)
        resp.raise_for_status()
        data = resp.json()["message"]

    raw_title = data.get("title", ["Untitled"])[0]
    # Crossref titles may contain HTML tags with excess whitespace; normalize
    title = re.sub(r"\s+", " ", raw_title).strip()

    authors = []
    for a in data.get("author", []):
        family = a.get("family", "")
        given = a.get("given", "")
        authors.append(f"{family}, {given}" if given else family)

    year = 0
    for date_field in ("published-print", "published-online", "created"):
        if date_field in data and data[date_field].get("date-parts"):
            parts = data[date_field]["date-parts"][0]
            if parts and parts[0]:
                year = parts[0]
                break

    journal = ""
    ct = data.get("container-title", [])
    if ct:
        journal = ct[0]

    return {
        "title": title,
        "authors": authors,
        "year": year,
        "journal": journal,
        "doi": doi,
    }
