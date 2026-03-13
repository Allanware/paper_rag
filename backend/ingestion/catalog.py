from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from backend.metadata_db import MetadataDB


class PaperCatalog:
    """Catalog of all known core papers, backed by MetadataDB (SQLite)."""

    def __init__(self, db: MetadataDB):
        self._db = db

    def list_all(self) -> list[dict]:
        return self._db.catalog_list_all()

    def get_by_doi(self, doi: str) -> dict | None:
        return self._db.catalog_get_by_doi(doi)

    def append(self, entry: dict) -> bool:
        """Append a paper entry. Returns False if DOI already exists."""
        return self._db.catalog_append(entry)

    def remove(self, doi: str) -> bool:
        """Remove a paper by DOI. Returns True if found and removed."""
        return self._db.catalog_remove(doi)

    def merge(self, new_papers: list[dict]) -> int:
        """Merge new papers, deduplicating by DOI. Returns count of added papers."""
        return self._db.catalog_merge(new_papers)
