from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from backend.models import IngestionRecord

logger = logging.getLogger(__name__)

_INIT_MAX_RETRIES = 5
_INIT_BASE_DELAY = 0.1  # seconds; doubles each retry


class MetadataDB:
    """SQLite-backed metadata store for papers, ingestion records, and project papers.

    Replaces JSON-file stores with WAL-mode SQLite for safe concurrent access
    across multiple uvicorn workers.  Follows the same pattern as AuthDB.
    """

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False, timeout=30)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        self._init_schema()

    def _init_schema(self) -> None:
        """Set PRAGMAs and create tables, retrying on 'database is locked'.

        On a brand-new DB file, PRAGMA journal_mode=WAL requires an exclusive
        lock.  When multiple worker processes start simultaneously and all
        first-touch the same new file, the loser gets OperationalError.
        A short retry loop with exponential back-off handles this gracefully.
        """
        delay = _INIT_BASE_DELAY
        for attempt in range(_INIT_MAX_RETRIES):
            try:
                self._conn.execute("PRAGMA busy_timeout=5000")
                self._conn.execute("PRAGMA journal_mode=WAL")
                self._conn.execute("PRAGMA foreign_keys=ON")
                self._create_tables()
                return
            except sqlite3.OperationalError as exc:
                if "locked" not in str(exc) or attempt == _INIT_MAX_RETRIES - 1:
                    raise
                logger.debug(
                    "MetadataDB init attempt %d/%d failed (%s), retrying in %.1fs",
                    attempt + 1, _INIT_MAX_RETRIES, exc, delay,
                )
                time.sleep(delay)
                delay *= 2

    def _create_tables(self) -> None:
        self._conn.executescript("""
            CREATE TABLE IF NOT EXISTS catalog_papers (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                doi             TEXT NOT NULL,
                doi_lower       TEXT NOT NULL UNIQUE,
                title           TEXT NOT NULL DEFAULT '',
                year            INTEGER DEFAULT 0,
                journal         TEXT DEFAULT '',
                authors         TEXT DEFAULT '[]',
                source          TEXT DEFAULT 'manual',
                author_position TEXT DEFAULT 'n/a',
                pmid            TEXT DEFAULT '',
                created_at      TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS ingestion_records (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                key         TEXT NOT NULL UNIQUE,
                doi         TEXT NOT NULL DEFAULT '',
                paper_id    TEXT NOT NULL DEFAULT '',
                status      TEXT NOT NULL,
                chunk_count INTEGER DEFAULT 0,
                title       TEXT DEFAULT '',
                filename    TEXT DEFAULT '',
                timestamp   TEXT NOT NULL,
                warnings    TEXT DEFAULT '[]',
                error       TEXT
            );

            CREATE TABLE IF NOT EXISTS project_papers (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                project     TEXT NOT NULL,
                doi         TEXT NOT NULL,
                doi_lower   TEXT NOT NULL,
                title       TEXT DEFAULT '',
                year        INTEGER DEFAULT 0,
                journal     TEXT DEFAULT '',
                authors     TEXT DEFAULT '[]',
                source      TEXT DEFAULT 'manual',
                UNIQUE(project, doi_lower)
            );

            CREATE TABLE IF NOT EXISTS force_locks (
                doi_lower   TEXT PRIMARY KEY,
                claimed_at  TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS ingestion_jobs (
                job_id       TEXT PRIMARY KEY,
                status       TEXT NOT NULL DEFAULT 'pending',
                stage_fetch  TEXT DEFAULT 'pending',
                stage_parse  TEXT DEFAULT 'pending',
                stage_embed  TEXT DEFAULT 'pending',
                stage_route  TEXT DEFAULT 'pending',
                result_json  TEXT,
                error        TEXT,
                created_at   TEXT NOT NULL,
                updated_at   TEXT NOT NULL
            );
        """)

    # ------------------------------------------------------------------ #
    # Catalog (replaces PaperCatalog JSON)
    # ------------------------------------------------------------------ #

    def catalog_list_all(self) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT doi, title, year, journal, authors, source, author_position, pmid, created_at "
                "FROM catalog_papers ORDER BY id"
            ).fetchall()
        return [
            {
                "doi": r["doi"],
                "title": r["title"],
                "year": r["year"],
                "journal": r["journal"],
                "authors": json.loads(r["authors"]),
                "source": r["source"],
                "author_position": r["author_position"],
                "pmid": r["pmid"],
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    def catalog_get_by_doi(self, doi: str) -> dict | None:
        doi_lower = doi.lower().strip()
        with self._lock:
            row = self._conn.execute(
                "SELECT doi, title, year, journal, authors, source, author_position, pmid, created_at "
                "FROM catalog_papers WHERE doi_lower = ?",
                (doi_lower,),
            ).fetchone()
        if row is None:
            return None
        return {
            "doi": row["doi"],
            "title": row["title"],
            "year": row["year"],
            "journal": row["journal"],
            "authors": json.loads(row["authors"]),
            "source": row["source"],
            "author_position": row["author_position"],
            "pmid": row["pmid"],
            "created_at": row["created_at"],
        }

    def catalog_append(self, entry: dict) -> bool:
        """Insert or update a catalog entry by DOI.

        Returns True if a new row was inserted, False if an existing row
        was updated (DOI already present).
        """
        doi = entry.get("doi", "")
        if not doi:
            return False
        doi_lower = doi.lower().strip()
        now = entry.get("created_at", datetime.now(timezone.utc).isoformat())
        authors = json.dumps(entry.get("authors", []))
        with self._lock:
            existing = self._conn.execute(
                "SELECT 1 FROM catalog_papers WHERE doi_lower = ?",
                (doi_lower,),
            ).fetchone()
            self._conn.execute(
                "INSERT INTO catalog_papers "
                "(doi, doi_lower, title, year, journal, authors, source, author_position, pmid, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(doi_lower) DO UPDATE SET "
                "title = excluded.title, year = excluded.year, journal = excluded.journal, "
                "authors = excluded.authors, source = excluded.source, "
                "author_position = excluded.author_position, pmid = excluded.pmid",
                (
                    doi,
                    doi_lower,
                    entry.get("title", ""),
                    entry.get("year", 0),
                    entry.get("journal", ""),
                    authors,
                    entry.get("source", "manual"),
                    entry.get("author_position", "n/a"),
                    entry.get("pmid", ""),
                    now,
                ),
            )
            self._conn.commit()
        return existing is None

    def catalog_remove(self, doi: str) -> bool:
        doi_lower = doi.lower().strip()
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM catalog_papers WHERE doi_lower = ?",
                (doi_lower,),
            )
            self._conn.commit()
        return cur.rowcount > 0

    def catalog_merge(self, papers: list[dict]) -> int:
        """Bulk-insert papers, deduplicating by DOI. Returns count of new papers."""
        added = 0
        for p in papers:
            if self.catalog_append(p):
                added += 1
        return added

    # ------------------------------------------------------------------ #
    # Ingestion log (replaces IngestionLog JSON)
    # ------------------------------------------------------------------ #

    def log_get_by_doi(self, doi: str) -> dict | None:
        key = doi.lower().strip()
        if not key:
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT key, doi, paper_id, status, chunk_count, title, filename, "
                "timestamp, warnings, error FROM ingestion_records WHERE key = ?",
                (key,),
            ).fetchone()
        if row is None:
            return None
        return {
            "doi": row["doi"],
            "paper_id": row["paper_id"],
            "status": row["status"],
            "chunk_count": row["chunk_count"],
            "title": row["title"],
            "filename": row["filename"],
            "timestamp": row["timestamp"],
            "warnings": json.loads(row["warnings"]),
            "error": row["error"],
        }

    def log_record(self, entry: IngestionRecord) -> None:
        """Write or overwrite a record. Keyed by DOI if available, else by paper_id."""
        key = entry.doi.lower().strip() if entry.doi else entry.paper_id
        warnings = json.dumps(entry.warnings)
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO ingestion_records "
                "(key, doi, paper_id, status, chunk_count, title, filename, timestamp, warnings, error) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    key,
                    entry.doi,
                    entry.paper_id,
                    entry.status,
                    entry.chunk_count,
                    entry.title,
                    entry.filename,
                    entry.timestamp,
                    warnings,
                    entry.error,
                ),
            )
            self._conn.commit()

    _STALE_CLAIM_SECONDS = 3600  # 1 hour

    def log_try_claim(self, doi: str) -> bool:
        """Atomically claim a DOI for ingestion.

        Returns True if claimed (no existing record, or existing failed record,
        or stale in_progress claim older than 1 hour from a dead worker).
        Returns False if already claimed by another worker (in_progress) or
        already successfully ingested (success).

        This closes the check-then-insert race: two workers that both pass the
        duplicate check will race on this INSERT — only one wins.
        """
        key = doi.lower().strip()
        if not key:
            return True  # no DOI to claim, allow ingestion
        now = datetime.now(timezone.utc)
        stale_cutoff = (now - timedelta(seconds=self._STALE_CLAIM_SECONDS)).isoformat()
        now_iso = now.isoformat()
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO ingestion_records (key, doi, status, timestamp) "
                "VALUES (?, ?, 'in_progress', ?) "
                "ON CONFLICT(key) DO UPDATE SET status = 'in_progress', timestamp = excluded.timestamp "
                "WHERE ingestion_records.status = 'failed' "
                "OR (ingestion_records.status = 'in_progress' AND ingestion_records.timestamp < ?)",
                (key, doi, now_iso, stale_cutoff),
            )
            self._conn.commit()
        return cur.rowcount == 1

    def log_force_claim(self, doi: str) -> bool:
        """Atomically claim exclusive force-reingest rights for a DOI.

        Uses a separate force_locks table so the old success record in
        ingestion_records stays untouched (paper remains visible in
        _build_paper_list throughout).  Returns True if this caller
        won the lock, False if another force-reingest is already running.
        Stale locks older than 1 hour are reclaimed (dead worker recovery).
        """
        key = doi.lower().strip()
        if not key:
            return True
        now = datetime.now(timezone.utc)
        stale_cutoff = (now - timedelta(seconds=self._STALE_CLAIM_SECONDS)).isoformat()
        now_iso = now.isoformat()
        with self._lock:
            # Delete stale lock first, then try to insert
            self._conn.execute(
                "DELETE FROM force_locks WHERE doi_lower = ? AND claimed_at < ?",
                (key, stale_cutoff),
            )
            cur = self._conn.execute(
                "INSERT OR IGNORE INTO force_locks (doi_lower, claimed_at) VALUES (?, ?)",
                (key, now_iso),
            )
            self._conn.commit()
        return cur.rowcount == 1

    def log_force_release(self, doi: str) -> None:
        """Release the force-reingest lock for a DOI."""
        key = doi.lower().strip()
        if not key:
            return
        with self._lock:
            self._conn.execute(
                "DELETE FROM force_locks WHERE doi_lower = ?",
                (key,),
            )
            self._conn.commit()

    def log_delete(self, key: str) -> bool:
        normalized = key.lower().strip()
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM ingestion_records WHERE key = ?",
                (normalized,),
            )
            self._conn.commit()
        return cur.rowcount > 0

    def log_all_records(self) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT key, doi, paper_id, status, chunk_count, title, filename, "
                "timestamp, warnings, error FROM ingestion_records ORDER BY id"
            ).fetchall()
        return [
            {
                "doi": r["doi"],
                "paper_id": r["paper_id"],
                "status": r["status"],
                "chunk_count": r["chunk_count"],
                "title": r["title"],
                "filename": r["filename"],
                "timestamp": r["timestamp"],
                "warnings": json.loads(r["warnings"]),
                "error": r["error"],
            }
            for r in rows
        ]

    # ------------------------------------------------------------------ #
    # Project papers (replaces ProjectManager papers.json)
    # ------------------------------------------------------------------ #

    def project_add_paper(self, project: str, paper: dict) -> None:
        doi = paper.get("doi", "")
        if not doi:
            return
        doi_lower = doi.lower().strip()
        authors = json.dumps(paper.get("authors", []))
        with self._lock:
            self._conn.execute(
                "INSERT INTO project_papers "
                "(project, doi, doi_lower, title, year, journal, authors, source) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(project, doi_lower) DO UPDATE SET "
                "title = excluded.title, year = excluded.year, journal = excluded.journal, "
                "authors = excluded.authors, source = excluded.source",
                (
                    project,
                    doi,
                    doi_lower,
                    paper.get("title", ""),
                    paper.get("year", 0),
                    paper.get("journal", ""),
                    authors,
                    paper.get("source", "manual"),
                ),
            )
            self._conn.commit()

    def project_remove_paper(self, project: str, doi: str) -> None:
        doi_lower = doi.lower().strip()
        with self._lock:
            self._conn.execute(
                "DELETE FROM project_papers WHERE project = ? AND doi_lower = ?",
                (project, doi_lower),
            )
            self._conn.commit()

    def project_remove_paper_from_all(self, doi: str) -> None:
        doi_lower = doi.lower().strip()
        with self._lock:
            self._conn.execute(
                "DELETE FROM project_papers WHERE doi_lower = ?",
                (doi_lower,),
            )
            self._conn.commit()

    def project_get_paper_dois(self, project: str) -> list[str]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT doi FROM project_papers WHERE project = ? ORDER BY id",
                (project,),
            ).fetchall()
        return [r["doi"] for r in rows]

    def project_get_papers(self, project: str) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT doi, title, year, journal, authors, source "
                "FROM project_papers WHERE project = ? ORDER BY id",
                (project,),
            ).fetchall()
        return [
            {
                "doi": r["doi"],
                "title": r["title"],
                "year": r["year"],
                "journal": r["journal"],
                "authors": json.loads(r["authors"]),
                "source": r["source"],
            }
            for r in rows
        ]

    def project_delete_all_papers(self, project: str) -> None:
        """Delete all paper records for a project."""
        with self._lock:
            self._conn.execute(
                "DELETE FROM project_papers WHERE project = ?",
                (project,),
            )
            self._conn.commit()

    # ------------------------------------------------------------------ #
    # Ingestion jobs (background job tracking)
    # ------------------------------------------------------------------ #

    _STALE_JOB_SECONDS = 1800  # 30 minutes

    def job_create(self, job_id: str) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._lock:
            self._conn.execute(
                "INSERT INTO ingestion_jobs (job_id, status, created_at, updated_at) "
                "VALUES (?, 'pending', ?, ?)",
                (job_id, now, now),
            )
            self._conn.commit()

    def job_get(self, job_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT job_id, status, stage_fetch, stage_parse, stage_embed, stage_route, "
                "result_json, error, created_at, updated_at FROM ingestion_jobs WHERE job_id = ?",
                (job_id,),
            ).fetchone()
        if row is None:
            return None
        return {
            "job_id": row["job_id"],
            "status": row["status"],
            "stages": {
                "fetch": row["stage_fetch"],
                "parse": row["stage_parse"],
                "embed": row["stage_embed"],
                "route": row["stage_route"],
            },
            "result": json.loads(row["result_json"]) if row["result_json"] else None,
            "error": row["error"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def job_update_stage(self, job_id: str, stage: str, stage_status: str) -> None:
        col = f"stage_{stage}"
        if col not in ("stage_fetch", "stage_parse", "stage_embed", "stage_route"):
            raise ValueError(f"Invalid stage: {stage}")
        now = datetime.now(timezone.utc).isoformat()
        # Also set overall status to 'running' when any stage starts
        with self._lock:
            self._conn.execute(
                f"UPDATE ingestion_jobs SET {col} = ?, status = 'running', updated_at = ? "
                "WHERE job_id = ?",
                (stage_status, now, job_id),
            )
            self._conn.commit()

    def job_complete(self, job_id: str, result_json: str) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._lock:
            self._conn.execute(
                "UPDATE ingestion_jobs SET status = 'completed', result_json = ?, updated_at = ? "
                "WHERE job_id = ?",
                (result_json, now, job_id),
            )
            self._conn.commit()

    def job_fail(self, job_id: str, error: str) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._lock:
            self._conn.execute(
                "UPDATE ingestion_jobs SET status = 'failed', error = ?, updated_at = ? "
                "WHERE job_id = ?",
                (error, now, job_id),
            )
            self._conn.commit()

    def job_cleanup_stale(self) -> int:
        """Mark orphaned running/pending jobs as failed. Returns count of cleaned jobs."""
        cutoff = (datetime.now(timezone.utc) - timedelta(seconds=self._STALE_JOB_SECONDS)).isoformat()
        now = datetime.now(timezone.utc).isoformat()
        with self._lock:
            cur = self._conn.execute(
                "UPDATE ingestion_jobs SET status = 'failed', error = 'Worker crashed or restarted', updated_at = ? "
                "WHERE status IN ('pending', 'running') AND updated_at < ?",
                (now, cutoff),
            )
            self._conn.commit()
        return cur.rowcount
