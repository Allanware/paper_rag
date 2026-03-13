"""One-time migration: JSON metadata files -> SQLite metadata.db.

Reads existing core_papers.json, ingestion_log.json, and project papers.json
files, inserts them into the new SQLite-backed MetadataDB, and prints a summary.

Old JSON files are left in place as inert backups.

Usage:
    uv run python scripts/migrate_to_sqlite.py
"""
from __future__ import annotations

import json
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)


def main() -> None:
    import backend.config
    from backend.metadata_db import MetadataDB
    from backend.models import IngestionRecord

    settings = backend.config.settings
    db = MetadataDB(settings.metadata_db_path)

    # 1. Migrate core_papers.json -> catalog_papers
    core_path = settings.core_papers_path
    catalog_count = 0
    if core_path.exists():
        try:
            papers = json.loads(core_path.read_text())
        except (json.JSONDecodeError, OSError) as e:
            logger.warning("Failed to read %s: %s", core_path, e)
            papers = []
        catalog_count = db.catalog_merge(papers)
        logger.info("Catalog: migrated %d / %d papers from %s", catalog_count, len(papers), core_path)
    else:
        logger.info("Catalog: no core_papers.json found, skipping")

    # 2. Migrate ingestion_log.json -> ingestion_records
    log_path = settings.ingestion_log_path
    log_count = 0
    if log_path.exists():
        try:
            records = json.loads(log_path.read_text())
        except (json.JSONDecodeError, OSError) as e:
            logger.warning("Failed to read %s: %s", log_path, e)
            records = {}
        for key, entry in records.items():
            rec = IngestionRecord(
                doi=entry.get("doi", ""),
                paper_id=entry.get("paper_id", ""),
                status=entry.get("status", "unknown"),
                chunk_count=entry.get("chunk_count", 0),
                title=entry.get("title", ""),
                filename=entry.get("filename", ""),
                timestamp=entry.get("timestamp", ""),
                warnings=entry.get("warnings", []),
                error=entry.get("error"),
            )
            db.log_record(rec)
            log_count += 1
        logger.info("Ingestion log: migrated %d records from %s", log_count, log_path)
    else:
        logger.info("Ingestion log: no ingestion_log.json found, skipping")

    # 3. Migrate projects/*/papers.json -> project_papers
    projects_dir = settings.projects_dir
    project_count = 0
    paper_count = 0
    if projects_dir.exists():
        for papers_path in sorted(projects_dir.glob("*/papers.json")):
            project_name = papers_path.parent.name
            try:
                papers = json.loads(papers_path.read_text())
            except (json.JSONDecodeError, OSError):
                continue
            for paper in papers:
                if isinstance(paper, dict) and paper.get("doi"):
                    db.project_add_paper(project_name, paper)
                    paper_count += 1
            project_count += 1
        logger.info(
            "Projects: migrated %d papers across %d projects from %s",
            paper_count, project_count, projects_dir,
        )
    else:
        logger.info("Projects: no projects directory found, skipping")

    logger.info("")
    logger.info("Migration complete!")
    logger.info("  Catalog papers:    %d", catalog_count)
    logger.info("  Ingestion records: %d", log_count)
    logger.info("  Project papers:    %d (across %d projects)", paper_count, project_count)
    logger.info("")
    logger.info("Old JSON files have NOT been deleted (they serve as backups).")
    logger.info("New database: %s", settings.metadata_db_path)


if __name__ == "__main__":
    main()
