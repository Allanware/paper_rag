"""Ingest backbone papers into the existing ChromaDB + BM25 index.

Does NOT clear the existing data — only adds backbone papers that have
downloaded PDFs and haven't been ingested yet.

Uses the same pipeline as reingest_all.py:
  PDF -> Docling parse -> sentence-aware chunking -> BGE-m3 embedding
  -> ChromaDB + BM25 index
Metadata (authors, year, journal) resolved via Crossref API from DOI.

Usage:
    uv run python scripts/ingest_backbone.py
"""
from __future__ import annotations

import asyncio
import json
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger(__name__)

PROJECT_NAME = "skala-lab"
MIN_PDF_SIZE = 100_000  # 100 KB, same as reingest_all.py


def _is_valid_pdf(path: Path) -> bool:
    if not path.exists() or path.stat().st_size < MIN_PDF_SIZE:
        return False
    with open(path, "rb") as f:
        return f.read(5) == b"%PDF-"


def find_pdf(paper: dict, raw_dir: Path) -> Path | None:
    """Find PDF for a backbone paper. Checks backbone/ first, then raw/."""
    doi = paper.get("doi", "")
    if not doi:
        return None

    safe_doi = doi.replace("/", "_").replace("\\", "_")

    # Primary: backbone dir (data/raw/backbone/)
    backbone_dir = raw_dir / "backbone"
    backbone_path = backbone_dir / f"{safe_doi}.pdf"
    if _is_valid_pdf(backbone_path):
        return backbone_path

    # Fallback: raw dir (data/raw/) in case it was placed there
    raw_path = raw_dir / f"{safe_doi}.pdf"
    if _is_valid_pdf(raw_path):
        return raw_path

    return None


async def main():
    import backend.config
    from backend.ingestion.router import _ingest_pdf
    from backend.management.projects import ProjectManager

    # Load papers
    papers_path = Path("scripts/skala_papers.json")
    with open(papers_path) as f:
        all_papers = json.load(f)

    backbone = [p for p in all_papers if p.get("source") == "backbone" and p.get("pdf_downloaded")]
    logger.info("Found %d backbone papers with PDFs to ingest", len(backbone))

    raw_dir = backend.config.settings.raw_dir

    # Ensure project exists
    pm = ProjectManager(backend.config.settings.projects_path)
    try:
        pm.create(PROJECT_NAME)
        logger.info("Created project: %s", PROJECT_NAME)
    except ValueError:
        logger.info("Project already exists: %s", PROJECT_NAME)

    results = {"ingested": [], "no_pdf": [], "failed": []}

    for i, paper in enumerate(backbone, 1):
        doi = paper.get("doi", "")
        pmid = paper.get("pmid", "")
        title = paper.get("title", "?")[:60]

        logger.info("\n--- [%d/%d] %s ---", i, len(backbone), title)

        pdf_path = find_pdf(paper, raw_dir)
        if not pdf_path:
            logger.warning("  No PDF found for DOI %s", doi)
            results["no_pdf"].append({
                "pmid": pmid, "doi": doi, "title": paper.get("title", ""),
            })
            continue

        try:
            result = await _ingest_pdf(pdf_path, project=PROJECT_NAME, doi=doi or None)
            if result and result.get("chunks", 0) > 0:
                logger.info("  OK: %d chunks", result["chunks"])
                results["ingested"].append({
                    "pmid": pmid, "doi": doi,
                    "title": paper.get("title", ""),
                    "chunks": result["chunks"],
                })
            else:
                logger.warning("  FAILED: 0 chunks")
                results["failed"].append({
                    "pmid": pmid, "doi": doi,
                    "title": paper.get("title", ""),
                    "error": str(result),
                })
        except Exception as e:
            logger.error("  ERROR: %s", e)
            results["failed"].append({
                "pmid": pmid, "doi": doi,
                "title": paper.get("title", ""),
                "error": str(e),
            })

    # Summary
    logger.info("\n" + "=" * 60)
    logger.info("=== BACKBONE INGESTION SUMMARY ===")
    logger.info("  Ingested:  %d papers", len(results["ingested"]))
    logger.info("  No PDF:    %d papers", len(results["no_pdf"]))
    logger.info("  Failed:    %d papers", len(results["failed"]))
    logger.info("=" * 60)

    total_chunks = sum(r["chunks"] for r in results["ingested"])
    logger.info("  Total new chunks: %d", total_chunks)

    # Save results
    output_path = Path("scripts/backbone_ingestion_results.json")
    with open(output_path, "w") as f:
        json.dump(results, f, indent=2)
    logger.info("Saved results to %s", output_path)


if __name__ == "__main__":
    asyncio.run(main())
