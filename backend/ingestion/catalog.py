from __future__ import annotations

import json
import logging
from pathlib import Path

logger = logging.getLogger(__name__)


class PaperCatalog:
    """JSON-backed catalog of all known papers, keyed by DOI."""

    def __init__(self, path: Path):
        self._path = path
        self._papers: list[dict] = []
        self._doi_index: set[str] = set()
        if path.exists():
            try:
                self._papers = json.loads(path.read_text())
                self._doi_index = {
                    p["doi"].lower().strip()
                    for p in self._papers
                    if p.get("doi")
                }
            except (json.JSONDecodeError, OSError) as e:
                logger.warning("Failed to load paper catalog from %s: %s", path, e)

    def list_all(self) -> list[dict]:
        return list(self._papers)

    def get_by_doi(self, doi: str) -> dict | None:
        doi_lower = doi.lower().strip()
        for p in self._papers:
            if p.get("doi", "").lower().strip() == doi_lower:
                return p
        return None

    def append(self, entry: dict) -> bool:
        """Append a paper entry. Returns False if DOI already exists."""
        doi = entry.get("doi", "")
        if doi:
            doi_lower = doi.lower().strip()
            if doi_lower in self._doi_index:
                return False
            self._doi_index.add(doi_lower)
        self._papers.append(entry)
        self._save()
        return True

    def remove(self, doi: str) -> bool:
        """Remove a paper by DOI. Returns True if found and removed."""
        doi_lower = doi.lower().strip()
        if doi_lower not in self._doi_index:
            return False
        self._papers = [
            p for p in self._papers
            if (p.get("doi") or "").lower().strip() != doi_lower
        ]
        self._doi_index.discard(doi_lower)
        self._save()
        return True

    def merge(self, new_papers: list[dict]) -> int:
        """Merge new papers, deduplicating by DOI. Returns count of added papers."""
        added = 0
        for p in new_papers:
            if self.append(p):
                added += 1
        return added

    def _save(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_text(json.dumps(self._papers, indent=2, ensure_ascii=False))
