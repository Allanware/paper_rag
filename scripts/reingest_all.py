"""Re-ingest all papers from skala_papers.json into a clean ChromaDB.

Clears existing ChromaDB collection and BM25 index, then re-ingests
all papers from the curated JSON list using existing PDFs.

Usage:
    uv run python scripts/reingest_all.py
"""
from __future__ import annotations

import asyncio
import json
import logging
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger(__name__)

PROJECT_NAME = "skala-lab"


MIN_PDF_SIZE = 100_000  # 100 KB


def _is_valid_pdf(path: Path) -> bool:
    if not path.exists() or path.stat().st_size < MIN_PDF_SIZE:
        return False
    with open(path, "rb") as f:
        return f.read(5) == b"%PDF-"


def find_pdf(paper: dict, raw_dir: Path) -> Path | None:
    """Find the best valid PDF for a paper.

    Checks raw_dir first (Skala lab papers), then raw/backbone/ (backbone
    papers), then falls back to legacy PMC-based filenames.
    """
    doi = paper.get("doi", "")
    pmid = paper.get("pmid", "")

    if doi:
        safe_doi = doi.replace("/", "_").replace("\\", "_")
        # Primary: raw_dir (data/raw/)
        doi_path = raw_dir / f"{safe_doi}.pdf"
        if _is_valid_pdf(doi_path):
            return doi_path
        # Secondary: backbone dir (data/raw/backbone/)
        backbone_dir = raw_dir / "backbone"
        backbone_path = backbone_dir / f"{safe_doi}.pdf"
        if _is_valid_pdf(backbone_path):
            return backbone_path

    # Legacy PMC-based filename (from old runs)
    if pmid:
        pmc_path = raw_dir / f"pmc_{pmid}.pdf"
        if _is_valid_pdf(pmc_path):
            return pmc_path

    return None


async def main():
    import backend.config
    from backend.ingestion.router import _ingest_pdf
    from backend.management.projects import ProjectManager

    # Load paper list
    papers_path = Path("scripts/skala_papers.json")
    with open(papers_path) as f:
        papers = json.load(f)
    logger.info("Loaded %d papers from %s", len(papers), papers_path)

    raw_dir = backend.config.settings.raw_dir
    chroma_dir = backend.config.settings.chroma_dir
    bm25_path = backend.config.settings.bm25_index_path

    # Step 1: Clear ChromaDB
    logger.info("=== Step 1: Clearing ChromaDB at %s ===", chroma_dir)
    if chroma_dir.exists():
        shutil.rmtree(chroma_dir)
        logger.info("  Deleted ChromaDB directory")
    chroma_dir.mkdir(parents=True, exist_ok=True)

    # Step 2: Clear BM25 index
    logger.info("=== Step 2: Clearing BM25 index at %s ===", bm25_path)
    if bm25_path.exists():
        bm25_path.unlink()
        logger.info("  Deleted BM25 index file")

    # Step 3: Reset singletons so fresh instances are created
    from backend.ingestion import dependencies
    dependencies.reset()

    # Step 4: Ensure project exists
    logger.info("=== Step 3: Ensuring project '%s' exists ===", PROJECT_NAME)
    pm = ProjectManager(backend.config.settings.projects_path)
    try:
        pm.create(PROJECT_NAME)
        logger.info("  Created project: %s", PROJECT_NAME)
    except ValueError:
        logger.info("  Project already exists: %s", PROJECT_NAME)

    # Step 5: Re-ingest all papers
    logger.info("=== Step 4: Re-ingesting %d papers ===", len(papers))
    results = {"ingested": [], "no_pdf": [], "failed": []}

    for i, paper in enumerate(papers, 1):
        title = paper.get("title", "?")[:60]
        doi = paper.get("doi", "")
        pmid = paper.get("pmid", "")

        logger.info("\n--- [%d/%d] %s ---", i, len(papers), title)

        pdf_path = find_pdf(paper, raw_dir)
        if not pdf_path:
            logger.warning("  No PDF found for PMID %s (DOI: %s)", pmid, doi)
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
    logger.info("=== RE-INGESTION SUMMARY ===")
    logger.info("  Ingested:  %d papers", len(results["ingested"]))
    logger.info("  No PDF:    %d papers", len(results["no_pdf"]))
    logger.info("  Failed:    %d papers", len(results["failed"]))
    logger.info("=" * 60)

    total_chunks = sum(r["chunks"] for r in results["ingested"])
    logger.info("  Total chunks: %d", total_chunks)

    # Save results
    output_path = Path("scripts/reingest_results.json")
    with open(output_path, "w") as f:
        json.dump(results, f, indent=2)
    logger.info("Saved results to %s", output_path)


if __name__ == "__main__":
    asyncio.run(main())
