"""One-time migration: fix ChromaDB projects metadata for core papers.

Bulk ingestion previously stored all papers with projects='["skala-lab"]'.
Core papers should have projects='[]' so the core_only scope filter matches them.

This updates ChromaDB metadata in-place — no re-parsing, re-chunking, or re-embedding.

Usage:
    uv run python scripts/migrate_core_metadata.py
    uv run python scripts/migrate_core_metadata.py --dry-run
"""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)


def migrate(dry_run: bool = False):
    from backend.ingestion.dependencies import get_store

    store = get_store()
    collection = store._collection

    all_data = collection.get(include=["metadatas"])
    ids = all_data["ids"]
    metadatas = all_data["metadatas"]

    to_update_ids = []
    to_update_metas = []

    for chunk_id, meta in zip(ids, metadatas):
        projects = meta.get("projects", "[]")
        if projects != "[]":
            new_meta = dict(meta)
            new_meta["projects"] = "[]"
            to_update_ids.append(chunk_id)
            to_update_metas.append(new_meta)

    logger.info(
        "Found %d / %d chunks with non-core projects metadata",
        len(to_update_ids), len(ids),
    )

    if dry_run:
        logger.info("Dry run — no changes made")
        return

    if not to_update_ids:
        logger.info("Nothing to update")
        return

    # ChromaDB update in batches to avoid memory issues
    BATCH_SIZE = 500
    for i in range(0, len(to_update_ids), BATCH_SIZE):
        batch_ids = to_update_ids[i : i + BATCH_SIZE]
        batch_metas = to_update_metas[i : i + BATCH_SIZE]
        collection.update(ids=batch_ids, metadatas=batch_metas)
        logger.info("  Updated batch %d–%d", i, i + len(batch_ids))

    logger.info("Done — updated %d chunks to projects='[]'", len(to_update_ids))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Fix ChromaDB projects metadata for core papers")
    parser.add_argument("--dry-run", action="store_true", help="Show what would change without updating")
    args = parser.parse_args()
    migrate(dry_run=args.dry_run)
