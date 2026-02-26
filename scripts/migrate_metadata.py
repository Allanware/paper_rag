"""One-time migration: unify paper metadata into layered catalog.

Merges scripts/skala_papers.json + scripts/backbone_papers.json -> data/core_papers.json
Migrates data/projects.json -> data/projects/{name}/config.json + papers.json
"""
from __future__ import annotations

import json
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

SCRIPTS_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPTS_DIR.parent


def migrate():
    import backend.config

    data_dir = backend.config.settings.data_dir
    data_dir.mkdir(parents=True, exist_ok=True)

    # --- Phase 1: Merge paper catalogs ---
    core_papers_path = backend.config.settings.core_papers_path

    skala_path = SCRIPTS_DIR / "skala_papers.json"
    backbone_path = SCRIPTS_DIR / "backbone_papers.json"

    all_papers: list[dict] = []
    seen_dois: set[str] = set()

    for source_path, label in [(skala_path, "skala"), (backbone_path, "backbone")]:
        if not source_path.exists():
            logger.info("Skipping %s (not found)", source_path)
            continue
        with open(source_path) as f:
            papers = json.load(f)
        added = 0
        for p in papers:
            doi = (p.get("doi") or "").lower().strip()
            if doi and doi not in seen_dois:
                seen_dois.add(doi)
                all_papers.append(p)
                added += 1
        logger.info("Loaded %d papers from %s (%d new)", len(papers), label, added)

    core_papers_path.parent.mkdir(parents=True, exist_ok=True)
    with open(core_papers_path, "w") as f:
        json.dump(all_papers, f, indent=2, ensure_ascii=False)
    logger.info("Wrote %d papers to %s", len(all_papers), core_papers_path)

    # --- Phase 2: Migrate projects ---
    old_projects_path = data_dir / "projects.json"
    projects_dir = backend.config.settings.projects_dir

    if old_projects_path.exists():
        with open(old_projects_path) as f:
            old_projects = json.load(f)
        for proj in old_projects:
            name = proj["name"]
            proj_dir = projects_dir / name
            proj_dir.mkdir(parents=True, exist_ok=True)
            (proj_dir / "config.json").write_text(json.dumps(proj, indent=2))
            papers_file = proj_dir / "papers.json"
            if not papers_file.exists():
                papers_file.write_text("[]")
            logger.info("Migrated project: %s", name)
        logger.info("Migrated %d projects", len(old_projects))
    else:
        logger.info("No projects.json found, skipping project migration")

    logger.info("Migration complete!")


if __name__ == "__main__":
    migrate()
