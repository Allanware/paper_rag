"""Re-ingest only the failed papers from reingest_results.json.

Sets PYTORCH_MPS_HIGH_WATERMARK_RATIO=0.0 to avoid GPU OOM, and
forces garbage collection + MPS cache clearing between papers.

Usage:
    uv run python scripts/reingest_failed.py
"""
from __future__ import annotations

import asyncio
import gc
import json
import logging
import os
import sys
from pathlib import Path

# Disable MPS memory limit before importing torch
os.environ["PYTORCH_MPS_HIGH_WATERMARK_RATIO"] = "0.0"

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
    """Find the best valid PDF for a paper.  Prefers DOI-based, falls back to PMC."""
    doi = paper.get("doi", "")
    pmid = paper.get("pmid", "")

    if doi:
        safe_doi = doi.replace("/", "_").replace("\\", "_")
        doi_path = raw_dir / f"{safe_doi}.pdf"
        if _is_valid_pdf(doi_path):
            return doi_path

    if pmid:
        pmc_path = raw_dir / f"pmc_{pmid}.pdf"
        if _is_valid_pdf(pmc_path):
            return pmc_path

    return None


def clear_gpu_memory():
    """Force garbage collection and clear MPS cache."""
    gc.collect()
    try:
        import torch
        if torch.backends.mps.is_available():
            torch.mps.empty_cache()
    except Exception:
        pass


async def main():
    import backend.config
    from backend.ingestion.router import _ingest_pdf

    # Load failed papers from previous run
    results_path = Path("scripts/reingest_results.json")
    with open(results_path) as f:
        prev_results = json.load(f)

    failed_papers = prev_results["failed"]
    logger.info("Found %d failed papers to retry", len(failed_papers))

    # Load full paper list to get all metadata
    papers_path = Path("scripts/skala_papers.json")
    with open(papers_path) as f:
        all_papers = json.load(f)

    # Build PMID lookup
    paper_by_pmid = {p["pmid"]: p for p in all_papers}

    raw_dir = backend.config.settings.raw_dir

    results = {"ingested": [], "failed": []}

    for i, failed in enumerate(failed_papers, 1):
        pmid = failed["pmid"]
        doi = failed["doi"]
        title = failed["title"][:60]

        logger.info("\n--- [%d/%d] %s ---", i, len(failed_papers), title)

        # Clear GPU memory before each paper
        clear_gpu_memory()

        # Reset the document converter singleton to free memory
        from backend.ingestion import dependencies
        dependencies.reset()

        paper_info = paper_by_pmid.get(pmid, failed)
        pdf_path = find_pdf(paper_info, raw_dir)
        if not pdf_path:
            logger.warning("  No PDF found for PMID %s", pmid)
            results["failed"].append({
                "pmid": pmid, "doi": doi, "title": failed["title"],
                "error": "No PDF found",
            })
            continue

        try:
            result = await _ingest_pdf(pdf_path, project=PROJECT_NAME, doi=doi or None)
            if result and result.get("chunks", 0) > 0:
                logger.info("  OK: %d chunks", result["chunks"])
                results["ingested"].append({
                    "pmid": pmid, "doi": doi,
                    "title": failed["title"],
                    "chunks": result["chunks"],
                })
            else:
                logger.warning("  FAILED: 0 chunks")
                results["failed"].append({
                    "pmid": pmid, "doi": doi,
                    "title": failed["title"],
                    "error": str(result),
                })
        except Exception as e:
            logger.error("  ERROR: %s", e)
            results["failed"].append({
                "pmid": pmid, "doi": doi,
                "title": failed["title"],
                "error": str(e),
            })

    # Summary
    logger.info("\n" + "=" * 60)
    logger.info("=== RETRY SUMMARY ===")
    logger.info("  Ingested:  %d papers", len(results["ingested"]))
    logger.info("  Failed:    %d papers", len(results["failed"]))
    logger.info("=" * 60)

    total_chunks = sum(r["chunks"] for r in results["ingested"])
    logger.info("  Total new chunks: %d", total_chunks)

    # Save results
    output_path = Path("scripts/reingest_retry_results.json")
    with open(output_path, "w") as f:
        json.dump(results, f, indent=2)
    logger.info("Saved results to %s", output_path)


if __name__ == "__main__":
    asyncio.run(main())
