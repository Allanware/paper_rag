from __future__ import annotations

from typing import TYPE_CHECKING

from backend.models import IngestionRecord

if TYPE_CHECKING:
    from backend.metadata_db import MetadataDB


class IngestionLog:
    """Log of all ingestion attempts, backed by MetadataDB (SQLite)."""

    def __init__(self, db: MetadataDB):
        self._db = db

    def get_by_doi(self, doi: str) -> dict | None:
        """Return the ingestion record for a DOI (or paper_id key), or None."""
        return self._db.log_get_by_doi(doi)

    def record(self, entry: IngestionRecord) -> None:
        """Write or overwrite a record. Keyed by DOI if available, else by paper_id."""
        self._db.log_record(entry)

    def try_claim(self, doi: str) -> bool:
        """Atomically claim a DOI for ingestion, preventing concurrent duplicates.

        Returns True if this worker successfully claimed the DOI.
        Returns False if another worker already claimed it or it was already ingested.
        """
        return self._db.log_try_claim(doi)

    def delete(self, key: str) -> bool:
        return self._db.log_delete(key)

    def all_records(self) -> list[dict]:
        return self._db.log_all_records()
