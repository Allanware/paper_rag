from __future__ import annotations

import json
import logging
from dataclasses import asdict
from pathlib import Path

from backend.models import IngestionRecord

logger = logging.getLogger(__name__)


class IngestionLog:
    """JSON-backed log of all ingestion attempts, keyed by DOI.

    Automatically re-reads from disk when the file is modified by another
    worker process (mtime-based invalidation).
    """

    def __init__(self, path: Path):
        self._path = path
        self._records: dict[str, dict] = {}
        self._mtime: float = 0.0
        self._reload()

    def _reload(self) -> None:
        """Re-read from disk if the file has been modified externally."""
        try:
            current_mtime = self._path.stat().st_mtime if self._path.exists() else 0.0
        except OSError:
            current_mtime = 0.0

        if current_mtime != self._mtime:
            if self._path.exists():
                try:
                    self._records = json.loads(self._path.read_text())
                except (json.JSONDecodeError, OSError) as e:
                    logger.warning("Failed to load ingestion log from %s: %s", self._path, e)
            self._mtime = current_mtime

    def get_by_doi(self, doi: str) -> dict | None:
        """Return the ingestion record for a DOI, or None."""
        self._reload()
        return self._records.get(doi.lower().strip())

    def record(self, entry: IngestionRecord) -> None:
        """Write or overwrite a record. Keyed by DOI if available, else by paper_id."""
        self._reload()
        key = entry.doi.lower().strip() if entry.doi else entry.paper_id
        self._records[key] = asdict(entry)
        self._save()

    def delete(self, key: str) -> bool:
        self._reload()
        normalized = key.lower().strip()
        if normalized in self._records:
            del self._records[normalized]
            self._save()
            return True
        return False

    def all_records(self) -> list[dict]:
        self._reload()
        return list(self._records.values())

    def _save(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_text(json.dumps(self._records, indent=2))
        try:
            self._mtime = self._path.stat().st_mtime
        except OSError:
            pass
