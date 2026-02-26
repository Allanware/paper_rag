from __future__ import annotations

import json
import logging
from dataclasses import asdict
from pathlib import Path

from backend.models import IngestionRecord

logger = logging.getLogger(__name__)


class IngestionLog:
    """JSON-backed log of all ingestion attempts, keyed by DOI."""

    def __init__(self, path: Path):
        self._path = path
        self._records: dict[str, dict] = {}
        if path.exists():
            try:
                self._records = json.loads(path.read_text())
            except (json.JSONDecodeError, OSError) as e:
                logger.warning("Failed to load ingestion log from %s: %s", path, e)

    def get_by_doi(self, doi: str) -> dict | None:
        """Return the ingestion record for a DOI, or None."""
        return self._records.get(doi.lower().strip())

    def record(self, entry: IngestionRecord) -> None:
        """Write or overwrite a record. Keyed by DOI if available, else by paper_id."""
        key = entry.doi.lower().strip() if entry.doi else entry.paper_id
        self._records[key] = asdict(entry)
        self._save()

    def delete(self, key: str) -> bool:
        normalized = key.lower().strip()
        if normalized in self._records:
            del self._records[normalized]
            self._save()
            return True
        return False

    def all_records(self) -> list[dict]:
        return list(self._records.values())

    def _save(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_text(json.dumps(self._records, indent=2))
