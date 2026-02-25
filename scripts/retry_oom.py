"""Retry ingestion of 4 backbone papers that failed due to MPS OOM.

Run with:
    PYTORCH_MPS_HIGH_WATERMARK_RATIO=0.0 .venv/bin/python scripts/retry_oom.py
"""
from __future__ import annotations

import asyncio
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

FAILED_DOIS = [
    "10.1109/tac.1974.1100705",
    "10.1038/sj.neo.7900077",
    "10.7554/elife.66080",
    "10.1158/1078-0432.ccr-07-0701",
]


async def main():
    import backend.config
    from backend.ingestion.router import _ingest_pdf

    backbone_dir = Path("data/raw/backbone")
    raw_dir = backend.config.settings.raw_dir

    for doi in FAILED_DOIS:
        safe = doi.replace("/", "_").replace("\\", "_")
        pdf = backbone_dir / f"{safe}.pdf"
        if not pdf.exists():
            pdf = raw_dir / f"{safe}.pdf"
        if not pdf.exists():
            logger.warning("No PDF for %s", doi)
            continue
        logger.info("Ingesting %s from %s", doi, pdf)
        try:
            result = await _ingest_pdf(pdf, project="skala-lab", doi=doi)
            logger.info("Result: %s", result)
        except Exception as e:
            logger.error("Failed %s: %s", doi, e)


if __name__ == "__main__":
    asyncio.run(main())
