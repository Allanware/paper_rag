"""Mark 7 newly downloaded backbone papers and ingest them.

Usage:
    PYTORCH_MPS_HIGH_WATERMARK_RATIO=0.0 .venv/bin/python scripts/ingest_new7.py
"""
from __future__ import annotations

import asyncio
import json
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

NEWLY_DOWNLOADED_DOIS = [
    "10.1146/annurev-bioeng-071811-150108",
    "10.1364/opex.12.002404",
    "10.1016/s0021-9258(17)30079-0",
    "10.1016/s0021-9258(19)70779-0",
    "10.1016/j.cell.2017.11.010",
    "10.22237/jmasm/1257035100",
    "10.1562/0031-8655(2001)0730636amofct2.0.co2",
]

PROJECT_NAME = "skala-lab"
MIN_PDF_SIZE = 100_000


def _is_valid_pdf(path: Path) -> bool:
    if not path.exists() or path.stat().st_size < MIN_PDF_SIZE:
        return False
    with open(path, "rb") as f:
        return f.read(5) == b"%PDF-"


async def main():
    import backend.config
    from backend.ingestion.router import _ingest_pdf
    from backend.management.projects import ProjectManager

    raw_dir = backend.config.settings.raw_dir
    backbone_dir = raw_dir / "backbone"

    # Step 1: Update skala_papers.json
    papers_path = Path("scripts/skala_papers.json")
    with open(papers_path) as f:
        papers = json.load(f)

    for p in papers:
        if p.get("doi") in NEWLY_DOWNLOADED_DOIS:
            p["pdf_downloaded"] = True
            logger.info("Marked pdf_downloaded=True: %s", p["doi"])

    with open(papers_path, "w") as f:
        json.dump(papers, f, indent=2)
    logger.info("Updated skala_papers.json")

    # Step 2: Ensure project exists
    pm = ProjectManager(backend.config.settings.projects_path)
    try:
        pm.create(PROJECT_NAME)
    except ValueError:
        pass

    # Step 3: Ingest each paper
    results = {"ingested": [], "failed": []}

    for doi in NEWLY_DOWNLOADED_DOIS:
        safe = doi.replace("/", "_").replace("\\", "_")
        pdf_path = backbone_dir / f"{safe}.pdf"
        if not pdf_path.exists():
            # Try lowercase variations
            for f in backbone_dir.iterdir():
                if f.name.lower() == f"{safe}.pdf".lower():
                    pdf_path = f
                    break

        if not pdf_path.exists() or not _is_valid_pdf(pdf_path):
            logger.warning("No valid PDF for %s at %s", doi, pdf_path)
            results["failed"].append({"doi": doi, "error": "no valid PDF"})
            continue

        logger.info("Ingesting %s from %s", doi, pdf_path)
        try:
            result = await _ingest_pdf(pdf_path, project=PROJECT_NAME, doi=doi)
            if result and result.get("chunks", 0) > 0:
                logger.info("  OK: %d chunks - %s", result["chunks"], result.get("title", "")[:60])
                results["ingested"].append({
                    "doi": doi,
                    "title": result.get("title", ""),
                    "chunks": result["chunks"],
                })
            else:
                logger.warning("  FAILED: 0 chunks")
                results["failed"].append({"doi": doi, "error": str(result)})
        except Exception as e:
            logger.error("  ERROR: %s", e)
            results["failed"].append({"doi": doi, "error": str(e)})

    # Summary
    logger.info("\n" + "=" * 60)
    logger.info("=== INGESTION SUMMARY ===")
    logger.info("  Ingested: %d papers", len(results["ingested"]))
    logger.info("  Failed:   %d papers", len(results["failed"]))
    total_chunks = sum(r["chunks"] for r in results["ingested"])
    logger.info("  Total new chunks: %d", total_chunks)
    logger.info("=" * 60)

    for f in results["failed"]:
        logger.warning("  FAILED: %s - %s", f["doi"], f["error"])


if __name__ == "__main__":
    asyncio.run(main())
