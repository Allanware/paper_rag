"""Bulk ingestion pipeline for the Skala lab paper vault.

Orchestrates 4 phases:
  1. Discover core papers (PubMed)
  2. Discover backbone papers (Crossref reference mining)
  3. Download PDFs (multi-source OA fetcher)
  4. Ingest into ChromaDB + BM25

Usage:
    uv run python scripts/bulk_ingest.py [OPTIONS]

Options:
    --skip-discover       Skip Phase 1, use existing core_papers.json
    --skip-backbone       Skip Phase 2
    --skip-download       Skip Phase 3, use existing PDFs
    --fresh               Wipe ChromaDB + BM25 before Phase 4
    --low-memory          GPU OOM mitigations (MPS watermark=0, gc between papers)
    --dry-run             Run discovery phases but don't download/ingest
    --crossref-email      Email for Unpaywall/Crossref (default: skalalab@wisc.edu)
    --max-papers N        Limit papers to process (0 = all)
"""
from __future__ import annotations

import argparse
import asyncio
import gc
import json
import logging
import os
import shutil
import sys
from pathlib import Path

# Add project root to path so we can import backend modules
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger(__name__)

SCRIPTS_DIR = Path(__file__).resolve().parent
PROJECT_NAME = "skala-lab"


# ---------------------------------------------------------------------------
# Shared utilities
# ---------------------------------------------------------------------------

def doi_to_filename(doi: str) -> str:
    """Convert a DOI to a safe filename stem."""
    return doi.replace("/", "_").replace("\\", "_")


def find_pdf(paper: dict, raw_dir: Path) -> Path | None:
    """Find the best valid PDF for a paper by DOI.

    Checks raw_dir first (core papers), then raw/backbone/.
    Falls back to legacy PMC-based filenames.
    """
    from backend.ingestion.pdf_fetcher import is_valid_pdf_file

    doi = paper.get("doi", "")
    if not doi:
        return None

    safe_doi = doi_to_filename(doi)

    # Primary: raw_dir (data/raw/)
    doi_path = raw_dir / f"{safe_doi}.pdf"
    if is_valid_pdf_file(doi_path):
        return doi_path

    # Secondary: backbone dir (data/raw/backbone/)
    backbone_path = raw_dir / "backbone" / f"{safe_doi}.pdf"
    if is_valid_pdf_file(backbone_path):
        return backbone_path

    # Legacy PMC-based filename fallback
    pmid = paper.get("pmid", "")
    if pmid:
        pmc_path = raw_dir / f"pmc_{pmid}.pdf"
        if is_valid_pdf_file(pmc_path):
            return pmc_path

    return None


async def ensure_project(project_name: str) -> None:
    """Ensure the project exists in the vault."""
    from backend.management.projects import ProjectManager
    import backend.config

    pm = ProjectManager(backend.config.settings.projects_path)
    try:
        pm.create(project_name)
        logger.info("Created project: %s", project_name)
    except ValueError:
        logger.info("Project already exists: %s", project_name)


def load_core_papers() -> list[dict]:
    """Load the master paper list from data/core_papers.json."""
    import backend.config
    path = backend.config.settings.core_papers_path
    if not path.exists():
        # Fallback: try legacy skala_papers.json
        legacy = SCRIPTS_DIR / "skala_papers.json"
        if legacy.exists():
            with open(legacy) as f:
                return json.load(f)
        return []
    with open(path) as f:
        return json.load(f)


def save_core_papers(papers: list[dict]) -> None:
    """Save the master paper list to data/core_papers.json."""
    import backend.config
    path = backend.config.settings.core_papers_path
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as f:
        json.dump(papers, f, indent=2, ensure_ascii=False)
    logger.info("Saved %d papers to %s", len(papers), path)


def _merge_papers(existing: list[dict], new_papers: list[dict]) -> list[dict]:
    """Merge new papers into existing list, deduplicating by DOI."""
    existing_dois = {p["doi"].lower().strip() for p in existing if p.get("doi")}
    added = 0
    for p in new_papers:
        doi = p.get("doi", "").lower().strip()
        if doi and doi not in existing_dois:
            existing.append(p)
            existing_dois.add(doi)
            added += 1
    logger.info("Merged %d new papers (%d already existed)", added, len(new_papers) - added)
    return existing


def _clear_gpu_memory() -> None:
    """Force garbage collection and clear MPS cache."""
    gc.collect()
    try:
        import torch
        if torch.backends.mps.is_available():
            torch.mps.empty_cache()
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Phase 1: Discover core papers
# ---------------------------------------------------------------------------

async def phase_discover(papers: list[dict]) -> list[dict]:
    """Phase 1: Discover core Skala lab papers from PubMed."""
    from scripts.discover_core import discover_core_papers

    logger.info("\n" + "=" * 60)
    logger.info("=== PHASE 1: Discover core papers ===")
    logger.info("=" * 60)

    core_papers = await discover_core_papers()

    # Print summary
    for i, p in enumerate(core_papers, 1):
        authors_str = "; ".join(p["authors"][:3])
        if len(p["authors"]) > 3:
            authors_str += " et al."
        logger.info(
            "  %3d. [%s] (%d) %s - %s | DOI: %s",
            i, p["author_position"].upper(), p["year"],
            authors_str, p["title"][:60], p["doi"],
        )

    papers = _merge_papers(papers, core_papers)
    save_core_papers(papers)
    return papers


# ---------------------------------------------------------------------------
# Phase 2: Discover backbone papers
# ---------------------------------------------------------------------------

async def phase_backbone(papers: list[dict]) -> list[dict]:
    """Phase 2: Discover backbone papers via Crossref reference mining."""
    from scripts.discover_backbone import discover_backbone_papers

    logger.info("\n" + "=" * 60)
    logger.info("=== PHASE 2: Discover backbone papers ===")
    logger.info("=" * 60)

    core_papers = [p for p in papers if p.get("source") != "backbone"]
    backbone_papers = await discover_backbone_papers(core_papers)

    # Save raw backbone results (for reference)
    import backend.config
    backbone_path = backend.config.settings.data_dir / "backbone_papers.json"
    with open(backbone_path, "w") as f:
        json.dump(backbone_papers, f, indent=2, default=str)
    logger.info("Saved %d backbone papers to %s", len(backbone_papers), backbone_path)

    # Print top results
    for i, r in enumerate(backbone_papers[:20], 1):
        authors_str = ", ".join(r["authors"][:3])
        if len(r["authors"]) > 3:
            authors_str += " et al."
        logger.info(
            "  %2d. [%dx] %s - %s (%s)",
            i, r["times_cited_by_skala_papers"],
            authors_str, r["title"][:60], r["year"],
        )

    papers = _merge_papers(papers, backbone_papers)
    save_core_papers(papers)
    return papers


# ---------------------------------------------------------------------------
# Phase 3: Download PDFs
# ---------------------------------------------------------------------------

async def phase_download(papers: list[dict]) -> list[dict]:
    """Phase 3: Download PDFs for all papers that don't have one yet."""
    from backend.ingestion.pdf_fetcher import fetch_pdf_for_doi

    import backend.config

    logger.info("\n" + "=" * 60)
    logger.info("=== PHASE 3: Download PDFs ===")
    logger.info("=" * 60)

    raw_dir = backend.config.settings.raw_dir
    raw_dir.mkdir(parents=True, exist_ok=True)
    backbone_dir = raw_dir / "backbone"
    backbone_dir.mkdir(parents=True, exist_ok=True)

    downloaded = 0
    already_have = 0
    failed = 0

    for i, paper in enumerate(papers, 1):
        doi = paper.get("doi", "")
        if not doi:
            continue

        # Check if we already have a valid PDF
        if find_pdf(paper, raw_dir):
            already_have += 1
            continue

        logger.info(
            "[%d/%d] Downloading: %s | DOI: %s",
            i, len(papers), paper["title"][:60], doi,
        )

        # Choose dest dir based on source
        dest_dir = backbone_dir if paper.get("source") == "backbone" else raw_dir

        pdf_path = await fetch_pdf_for_doi(
            doi,
            dest_dir=dest_dir,
            pmid=paper.get("pmid") or None,
        )

        if pdf_path:
            downloaded += 1
            paper["pdf_downloaded"] = True
            logger.info("  -> %s", pdf_path.name)
        else:
            failed += 1
            paper["pdf_downloaded"] = False
            logger.warning("  -> No PDF available")

        await asyncio.sleep(0.3)

    logger.info(
        "Download summary: %d downloaded, %d already had, %d failed",
        downloaded, already_have, failed,
    )

    save_core_papers(papers)
    return papers


# ---------------------------------------------------------------------------
# Phase 4: Ingest
# ---------------------------------------------------------------------------

async def phase_ingest(
    papers: list[dict],
    fresh: bool = False,
    low_memory: bool = False,
    max_papers: int = 0,
) -> dict:
    """Phase 4: Ingest papers into ChromaDB + BM25."""
    import backend.config
    from backend.ingestion.router import _ingest_pdf
    from backend.ingestion import dependencies

    logger.info("\n" + "=" * 60)
    logger.info("=== PHASE 4: Ingest papers ===")
    logger.info("=" * 60)

    raw_dir = backend.config.settings.raw_dir

    if fresh:
        chroma_dir = backend.config.settings.chroma_dir
        bm25_path = backend.config.settings.bm25_index_path

        logger.info("Clearing ChromaDB at %s", chroma_dir)
        if chroma_dir.exists():
            shutil.rmtree(chroma_dir)
        chroma_dir.mkdir(parents=True, exist_ok=True)

        logger.info("Clearing BM25 index at %s", bm25_path)
        if bm25_path.exists():
            bm25_path.unlink()

        dependencies.reset()

    await ensure_project(PROJECT_NAME)

    results: dict[str, list] = {"ingested": [], "failed": [], "no_pdf": []}

    papers_to_process = papers
    if max_papers > 0:
        papers_to_process = papers[:max_papers]

    for i, paper in enumerate(papers_to_process, 1):
        doi = paper.get("doi", "")
        title = paper.get("title", "?")[:60]

        logger.info(
            "\n--- [%d/%d] %s (DOI: %s) ---",
            i, len(papers_to_process), title, doi or "N/A",
        )

        if not doi:
            logger.warning("  Skipping paper without DOI")
            results["no_pdf"].append({
                "doi": "", "title": paper.get("title", ""), "error": "No DOI",
            })
            continue

        if low_memory:
            _clear_gpu_memory()
            dependencies.reset()

        pdf_path = find_pdf(paper, raw_dir)
        if not pdf_path:
            logger.warning("  No PDF found for DOI: %s", doi)
            results["no_pdf"].append({
                "doi": doi, "title": paper.get("title", ""),
            })
            continue

        try:
            result = await _ingest_pdf(
                pdf_path, project=PROJECT_NAME, doi=doi, force=fresh,
            )
            if result and result.get("chunks", 0) > 0:
                logger.info("  OK: %d chunks", result["chunks"])
                results["ingested"].append({
                    "doi": doi,
                    "title": paper.get("title", ""),
                    "chunks": result["chunks"],
                })
            else:
                logger.warning("  FAILED: 0 chunks")
                results["failed"].append({
                    "doi": doi,
                    "title": paper.get("title", ""),
                    "error": str(result),
                })
        except Exception as e:
            logger.error("  ERROR: %s", e)
            results["failed"].append({
                "doi": doi,
                "title": paper.get("title", ""),
                "error": str(e),
            })

    # Summary
    logger.info("\n" + "=" * 60)
    logger.info("=== INGESTION SUMMARY ===")
    logger.info("  Ingested:  %d papers", len(results["ingested"]))
    logger.info("  No PDF:    %d papers", len(results["no_pdf"]))
    logger.info("  Failed:    %d papers", len(results["failed"]))
    total_chunks = sum(r["chunks"] for r in results["ingested"])
    logger.info("  Total chunks: %d", total_chunks)
    logger.info("=" * 60)

    # Save results
    output_path = SCRIPTS_DIR / "ingestion_results.json"
    with open(output_path, "w") as f:
        json.dump(results, f, indent=2)
    logger.info("Saved results to %s", output_path)

    return results


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

async def main() -> None:
    parser = argparse.ArgumentParser(
        description="Bulk ingestion pipeline for the Skala lab paper vault",
    )
    parser.add_argument(
        "--skip-discover", action="store_true",
        help="Skip Phase 1, use existing core_papers.json",
    )
    parser.add_argument(
        "--skip-backbone", action="store_true",
        help="Skip Phase 2",
    )
    parser.add_argument(
        "--skip-download", action="store_true",
        help="Skip Phase 3, use existing PDFs",
    )
    parser.add_argument(
        "--fresh", action="store_true",
        help="Wipe ChromaDB + BM25 before Phase 4",
    )
    parser.add_argument(
        "--low-memory", action="store_true",
        help="GPU OOM mitigations (MPS watermark=0, gc between papers)",
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Run discovery phases but don't download/ingest",
    )
    parser.add_argument(
        "--crossref-email", default="skalalab@wisc.edu",
        help="Email for Unpaywall/Crossref (default: skalalab@wisc.edu)",
    )
    parser.add_argument(
        "--max-papers", type=int, default=0,
        help="Limit papers to process (0 = all)",
    )
    args = parser.parse_args()

    # Apply low-memory settings early (before torch import)
    if args.low_memory:
        os.environ["PYTORCH_MPS_HIGH_WATERMARK_RATIO"] = "0.0"

    # Configure backend settings
    import backend.config
    if args.crossref_email:
        backend.config.settings.crossref_email = args.crossref_email

    # Load existing paper list
    papers = load_core_papers()
    logger.info("Loaded %d existing papers from core_papers.json", len(papers))

    # Phase 1: Discover core papers
    if not args.skip_discover:
        papers = await phase_discover(papers)
    else:
        logger.info("Skipping Phase 1 (discover core papers)")

    # Phase 2: Discover backbone papers
    if not args.skip_backbone:
        papers = await phase_backbone(papers)
    else:
        logger.info("Skipping Phase 2 (discover backbone papers)")

    if args.dry_run:
        logger.info("\n=== DRY RUN: Stopping before download/ingest ===")
        logger.info("Total papers: %d", len(papers))
        for i, p in enumerate(papers, 1):
            pdf_status = "has PDF" if find_pdf(p, backend.config.settings.raw_dir) else "no PDF"
            logger.info(
                "  %3d. [%s] %s (%d) - %s | %s",
                i, p.get("source", "skala"), p["doi"][:40],
                p.get("year", 0), p["title"][:50], pdf_status,
            )
        return

    # Phase 3: Download PDFs
    if not args.skip_download:
        papers = await phase_download(papers)
    else:
        logger.info("Skipping Phase 3 (download PDFs)")

    # Phase 4: Ingest
    await phase_ingest(
        papers,
        fresh=args.fresh,
        low_memory=args.low_memory,
        max_papers=args.max_papers,
    )


if __name__ == "__main__":
    asyncio.run(main())
